"""Explicit local-only ingestion of original, fictional daily observations."""

import hashlib
import json
import os
from datetime import date, timedelta, datetime, timezone

from dataclasses import dataclass, asdict
from decimal import Decimal
from typing import Protocol
from uuid import uuid4
from psycopg.types.json import Jsonb

from app.database import connect

# Synthetic weekdays only, without exchange holidays. Keep the original final two closes.
DAYS = sorted(
    d for n in range(150) if (d := date(2026, 1, 6) - timedelta(days=n)).weekday() < 5
)[-90:]


def series(base, trend, phase, last):
    history = tuple(
        (
            base + trend * n + ((n * 37 + phase) % 17 - 8) * 23,
            850 + (n * 41 + phase) % 900,
        )
        for n in range(88)
    )
    return history + last


FIXTURE = (
    ("DEMOA", "Sample Alder", series(9100, 10, 1, ((10000, 1200), (10525, 1500)))),
    ("DEMOB", "Sample Birch", series(8700, -8, 7, ((8000, 900), (7800, 0)))),
    ("DEMOC", "Sample Cedar", ()),
)


@dataclass(frozen=True)
class Bar:
    symbol: str
    timestamp: datetime
    opening: int
    high: int
    low: int
    close: int
    volume: int
    currency: str = "USD"
    basis: str = "raw"

    def payload(self):
        return {**asdict(self), "timestamp": self.timestamp.isoformat()}


class DailyProvider(Protocol):
    def fetch(self) -> list[Bar]: ...


def at(day):
    return datetime.combine(day, datetime.min.time(), timezone.utc).replace(hour=21)


class FixtureProvider:
    def fetch(self):
        result = []
        for symbol, _, series in FIXTURE:
            for n, (close, volume) in enumerate(series):
                opening = series[n - 1][0] if n else close
                result.append(
                    Bar(
                        symbol,
                        at(DAYS[n]),
                        opening,
                        max(close, opening) + 100,
                        min(close, opening) - 100,
                        close,
                        volume,
                    )
                )
        return result


def fingerprint(data):
    return hashlib.sha256(
        json.dumps(data, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def validate(rows):
    expected = {(sym, at(day)) for sym, _, data in FIXTURE if data for day in DAYS}
    seen = set()
    for bar in rows:
        if (
            not isinstance(bar, Bar)
            or not isinstance(bar.symbol, str)
            or not isinstance(bar.timestamp, datetime)
        ):
            raise ValueError("invalid_observation")
        key = (bar.symbol, bar.timestamp)
        if key not in expected or bar.timestamp.utcoffset() != timedelta(0):
            raise ValueError("unexpected_symbol_or_time")
        if key in seen:
            raise ValueError("duplicate_observation")
        seen.add(key)
        if (bar.currency, bar.basis) != ("USD", "raw"):
            raise ValueError("incompatible_basis")
        if any(
            type(x) is not int or not 0 < x < 10**14
            for x in (bar.low, bar.high, bar.opening, bar.close)
        ) or not (
            bar.low
            <= min(bar.opening, bar.close)
            <= max(bar.opening, bar.close)
            <= bar.high
        ):
            raise ValueError("invalid_ohlc")
        if type(bar.volume) is not int or not 0 <= bar.volume < 10**20:
            raise ValueError("invalid_volume")
    if expected != seen:
        raise ValueError("missing_observation")
    return sorted(rows, key=lambda r: (r.symbol, r.timestamp))


def snapshot_rows(conn, sid):
    rows = conn.execute(
        """SELECT i.symbol,b.bar_time,b.open_price,b.high_price,b.low_price,b.close_price,b.volume,b.currency_code,b.adjustment_type
        FROM price_bars b JOIN instruments i USING(instrument_id) JOIN exchanges e USING(exchange_id)
        WHERE b.data_snapshot_id=%s AND b.interval_code='1d' AND b.quality_status='valid' AND e.exchange_code='FSDEMO'
        ORDER BY i.symbol,b.bar_time""",
        (sid,),
    ).fetchall()

    def exact(value):
        if value is None or not value.is_finite() or int(value) != value:
            raise ValueError("invalid_precision")
        return int(value)

    return [
        Bar(
            sym,
            t.astimezone(timezone.utc),
            *(exact(v * 100) for v in (o, h, low, c)),
            exact(vol),
            currency,
            basis,
        )
        for sym, t, o, h, low, c, vol, currency, basis in rows
    ]


def reconcile(conn, sid):
    meta = conn.execute(
        """SELECT content_hash,record_count,(SELECT count(*) FROM price_bars WHERE data_snapshot_id=%s)
        FROM data_snapshots WHERE data_snapshot_id=%s""",
        (sid, sid),
    ).fetchone()
    if not meta:
        return False
    try:
        bars = validate(snapshot_rows(conn, sid))
    except ValueError:
        return False
    return (
        len(bars) == meta[1] == meta[2]
        and fingerprint([b.payload() for b in bars]) == meta[0]
    )


def register(conn):
    conn.execute("""INSERT INTO currencies(currency_code,currency_name)
        VALUES ('USD','US Dollar') ON CONFLICT DO NOTHING""")
    conn.execute("""INSERT INTO exchanges(exchange_code,exchange_name,timezone_name,currency_code)
        VALUES ('FSDEMO','Synthetic exchange','UTC','USD') ON CONFLICT DO NOTHING""")
    conn.execute("""INSERT INTO source_registry(source_key,source_type,display_name,licence_status)
        VALUES ('finsight.demo.v1','internal','FinSight synthetic fixture','research_only')
        ON CONFLICT DO NOTHING""")
    source = conn.execute("""SELECT source_registry_id FROM source_registry WHERE source_key='finsight.demo.v1'
        AND enabled AND licence_status='research_only' FOR SHARE""").fetchone()
    if not source:
        raise RuntimeError("Demo source disabled")
    provider = conn.execute(
        """INSERT INTO market_data_providers(source_registry_id,provider_key,display_name,data_delay_type,adapter_name)
        VALUES(%s,'finsight.demo.v1','Synthetic daily replay','demo','FixtureProvider')
        ON CONFLICT(provider_key) DO UPDATE SET last_health_check_at=now()
        WHERE market_data_providers.provider_status<>'disabled' RETURNING market_data_provider_id""",
        (source[0],),
    ).fetchone()
    if not provider:
        raise RuntimeError("Demo provider disabled")
    return source[0], provider[0]


def publish(conn, source, provider, rows, bid):
    raw = [r.payload() for r in rows]
    digest = fingerprint(raw)
    current = conn.execute(
        """SELECT data_snapshot_id FROM data_snapshots WHERE source_registry_id=%s AND
        workspace_id IS NULL AND data_mode='demo' AND dataset_type='daily_bars' AND snapshot_status='current' FOR UPDATE""",
        (source,),
    ).fetchone()
    old = conn.execute(
        """SELECT data_snapshot_id FROM data_snapshots WHERE source_registry_id=%s
        AND content_hash=%s AND workspace_id IS NULL AND data_mode='demo' AND dataset_type='daily_bars'""",
        (source, digest),
    ).fetchone()
    if old:
        sid = old[0]
        if not reconcile(conn, sid):
            raise ValueError("stored_snapshot_mismatch")
    else:
        summary = {
            "sessions": len(DAYS),
            "priced_symbols": 2,
            "missing_symbols": ["DEMOC"],
            "zero_volume": sum(r.volume == 0 for r in rows),
        }
        sid = conn.execute(
            """INSERT INTO data_snapshots(source_registry_id,market_data_provider_id,parent_snapshot_id,dataset_type,data_mode,
        freshness_status,snapshot_status,content_hash,source_version,record_count,as_of_at,coverage_start_at,coverage_end_at,quality_summary)
        VALUES (%s,%s,%s,'daily_bars','demo','demo','building',%s,'3',%s,%s,%s,%s,%s) RETURNING data_snapshot_id""",
            (
                source,
                provider,
                current[0] if current else None,
                digest,
                len(rows),
                at(DAYS[-1]),
                at(DAYS[0]),
                at(DAYS[-1]),
                Jsonb(summary),
            ),
        ).fetchone()[0]
        ids = {}
        for symbol, name, _ in FIXTURE:
            ids[symbol] = conn.execute(
                """INSERT INTO instruments(exchange_id,symbol,instrument_name,instrument_type,currency_code)
                SELECT exchange_id,%s,%s,'equity','USD' FROM exchanges WHERE exchange_code='FSDEMO'
                ON CONFLICT (exchange_id,upper(symbol)) WHERE listing_status='active'
                DO UPDATE SET instrument_name=excluded.instrument_name RETURNING instrument_id""",
                (symbol, name),
            ).fetchone()[0]
        conn.cursor().executemany(
            """INSERT INTO price_bars(data_snapshot_id,instrument_id,bar_time,source_observed_at,
            open_price,high_price,low_price,close_price,volume,currency_code)
            VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,'USD')""",
            [
                (
                    sid,
                    ids[b.symbol],
                    b.timestamp,
                    b.timestamp,
                    *(Decimal(v) / 100 for v in (b.opening, b.high, b.low, b.close)),
                    b.volume,
                )
                for b in rows
            ],
        )
        if not reconcile(conn, sid):
            raise ValueError("stored_snapshot_mismatch")
    conn.cursor().executemany(
        """INSERT INTO raw_data_records(ingestion_batch_id,external_record_key,entity_type,observed_at,payload,payload_hash,validation_status)
      VALUES(%s,%s,'daily_bar',%s,%s,%s,'accepted')""",
        [
            (
                bid,
                b.symbol + "-" + b.timestamp.date().isoformat(),
                b.timestamp,
                Jsonb(item),
                fingerprint(item),
            )
            for b, item in zip(rows, raw, strict=True)
        ],
    )
    if current and current[0] != sid:
        conn.execute(
            "UPDATE data_snapshots SET snapshot_status='superseded' WHERE data_snapshot_id=%s",
            (current[0],),
        )
    conn.execute(
        "UPDATE data_snapshots SET snapshot_status='current' WHERE data_snapshot_id=%s",
        (sid,),
    )
    return sid, bool(old)


def refresh(conn, adapter: DailyProvider, reference):
    if os.getenv("APP_ENV", "").lower() not in {"local", "development", "test"}:
        raise RuntimeError("Synthetic import disabled")
    conn.execute("SELECT pg_advisory_xact_lock(hashtext('finsight.demo.v1'))")
    source, provider = register(conn)
    key = f"demo:{reference}"
    prior = conn.execute(
        """SELECT ingestion_batch_id,data_snapshot_id,error_summary FROM ingestion_batches
        WHERE idempotency_key=%s""",
        (key,),
    ).fetchone()
    if prior:
        return prior
    bid = conn.execute(
        """INSERT INTO ingestion_batches(batch_type,idempotency_key,status,started_at,requested_start_at,requested_end_at)
        VALUES('demo.daily',%s,'running',now(),%s,%s) RETURNING ingestion_batch_id""",
        (key, at(DAYS[0]), at(DAYS[-1])),
    ).fetchone()[0]
    sid = error = None
    received = 0
    replay = False
    try:
        try:
            rows = adapter.fetch()
        except Exception:
            raise ValueError("provider_unavailable") from None
        if not isinstance(rows, list):
            raise ValueError("invalid_response")
        received = len(rows)
        with conn.transaction():
            sid, replay = publish(conn, source, provider, validate(rows), bid)
    except ValueError as exc:
        error = str(exc)
    conn.execute(
        """UPDATE ingestion_batches SET data_snapshot_id=%s,status=%s,rows_received=%s,rows_accepted=%s,rows_rejected=%s,
        request_metadata=%s,finished_at=clock_timestamp(),error_summary=%s WHERE ingestion_batch_id=%s""",
        (
            sid,
            "failed" if error else "completed",
            received,
            0 if error else received,
            received if error else 0,
            Jsonb({"replay": replay}),
            error,
            bid,
        ),
    )
    conn.execute(
        """UPDATE market_data_providers SET provider_status=%s,last_health_check_at=clock_timestamp()
        WHERE market_data_provider_id=%s""",
        ("degraded" if error else "healthy", provider),
    )
    conn.execute(
        """INSERT INTO data_quality_issues(data_snapshot_id,ingestion_batch_id,entity_type,severity,issue_code,issue_detail)
        VALUES(%s,%s,'daily_bar',%s,%s,%s)""",
        (
            sid,
            bid,
            "error" if error else "info",
            error or "expected_missing_series",
            Jsonb({} if error else {"symbol": "DEMOC"}),
        ),
    )
    return bid, sid, error


def ingest(adapter=None):
    if os.getenv("APP_ENV", "").lower() not in {"local", "development", "test"}:
        raise RuntimeError("Synthetic import disabled")
    with connect() as conn:
        _, sid, error = refresh(conn, adapter or FixtureProvider(), uuid4())
    if error:
        raise RuntimeError(error)
    return sid


if __name__ == "__main__":
    print("Synthetic snapshot", ingest())
