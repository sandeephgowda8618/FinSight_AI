"""Preview and atomically append bounded synthetic activity files."""

import csv
from hashlib import sha256
from io import StringIO
from uuid import UUID

from fastapi import Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.database import connect
from app.performance import Entry, calculate, insert, verified_history
from app.platform_api import audit
from app.workspace_access import authorize

HEADER = "reference,day,kind,symbol,quantity,amount".split(",")


class ActivityFile(BaseModel):
    model_config = ConfigDict(extra="forbid")
    csv_text: str = Field(min_length=1, max_length=32768)
    preview: str | None = Field(default=None, pattern="^[0-9a-f]{64}$")


def parse(text):
    reader = csv.reader(StringIO(text.removeprefix("\ufeff")), strict=True)
    try:
        if next(reader, None) != HEADER:
            raise HTTPException(422, "Use the activity template header")
        entries = []
        for row in reader:
            if len(row) != len(HEADER) or len(entries) >= 100:
                raise HTTPException(
                    422, "Expected six columns and up to 100 activities"
                )
            entries.append(
                Entry.model_validate(
                    {k: v for k, v in zip(HEADER, row, strict=True) if v}
                )
            )
    except (csv.Error, ValidationError, HTTPException) as exc:
        raise HTTPException(
            422, f"Invalid activity file at line {reader.line_num}"
        ) from exc
    if not entries or len({e.reference for e in entries}) != len(entries):
        raise HTTPException(422, "Use distinct references for each activity")
    return entries


def import_routes(router, current_user):
    @router.post("/{portfolio_id}/transactions/import")
    def batch(
        portfolio_id: UUID,
        workspace_id: UUID,
        body: ActivityFile,
        request: Request,
        user=Depends(current_user),
    ):
        actor = user["user_id"]
        with connect() as conn:
            authorize(conn, workspace_id, actor, "portfolio-analytics.read")
            events, (sid, prices, times, ids) = verified_history(
                conn, workspace_id, actor, portfolio_id, True
            )
            entries = parse(body.csv_text)
            seen = {e["reference"] for e in events}
            pending = []
            for entry in entries:
                if str(entry.reference) in seen:
                    raise HTTPException(409, "Activity already recorded")
                if entry.day not in prices or entry.day < events[-1]["day"]:
                    raise HTTPException(422, "Append in observation date order")
                if entry.day == events[0]["day"] and entry.kind in ("fee", "dividend"):
                    raise HTTPException(422, "Record income or fees after opening")
                price = prices[entry.day].get(entry.symbol)
                if entry.symbol and price is None:
                    raise HTTPException(422, "Missing price")
                amount = (
                    entry.amount if entry.amount is not None else price * entry.quantity
                )
                pending.append((entry, amount, price))
                events.append({**entry.model_dump(), "amount": amount})
            result = calculate(prices, events, "DEMOA")
            last = result["points"][-1]
            token = sha256(
                f"{portfolio_id}/{sid}/{len(seen)}/{body.csv_text}".encode()
            ).hexdigest()
            if body.preview:
                if token != body.preview:
                    raise HTTPException(409, "Preview expired")
                for entry, amount, price in pending:
                    insert(
                        conn,
                        portfolio_id,
                        actor,
                        sid,
                        times[entry.day],
                        ids.get(entry.symbol),
                        entry,
                        amount,
                        price,
                    )
                audit(
                    conn,
                    request,
                    actor,
                    "portfolio.import",
                    "portfolio",
                    portfolio_id,
                    workspace=workspace_id,
                )
            return dict(
                preview=token,
                committed=bool(body.preview),
                snapshot_id=sid,
                day=last["day"],
                cash=last["cash"],
                equity=last["equity"],
                holdings=result["holdings"],
                rows=[
                    dict(
                        day=e.day,
                        kind=e.kind,
                        symbol=e.symbol,
                        quantity=str(e.quantity) if e.quantity else None,
                        amount=str(a),
                    )
                    for e, a, _ in pending
                ],
            )
