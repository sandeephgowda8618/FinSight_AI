"""Period analysis of already authorized, snapshot-pinned USD histories."""

import csv
from collections import defaultdict
from decimal import Decimal as D
from io import StringIO
from statistics import mean

from fastapi import HTTPException


def tail_loss(returns):
    """One-day empirical loss quantile and mean over exactly 5% of the sample."""
    if len(returns) < 20:
        return {"var_pct": None, "es_pct": None}
    losses = sorted((-r * 100 for r in returns), reverse=True)
    whole, remainder = divmod(len(losses), 20)
    expected = (sum(losses[:whole]) * 20 + losses[whole] * remainder) / len(losses)
    return {"var_pct": float(losses[whole]), "es_pct": float(expected)}


def pair_stats(prices, days, a, b):
    pairs = []
    for prior, current in zip(days, days[1:]):
        left, right = prices[prior], prices[current]
        if all(k in left and k in right for k in (a, b)):
            pairs.append((right[a] / left[a] - 1, right[b] / left[b] - 1))
    n = len(pairs)
    if n < 2:
        return {"n": n, "value": None}
    x, y = map(mean, zip(*pairs))
    denom = (
        sum((u - x) ** 2 for u, v in pairs) * sum((v - y) ** 2 for u, v in pairs)
    ).sqrt()
    value = sum((u - x) * (v - y) for u, v in pairs) / denom if denom else None
    return {"n": n, "value": None if value is None else float(value)}


def analyze(prices, events, points, benchmark, start=None, end=None):
    start = start if start is not None else points[0]["day"]
    end = end if end is not None else points[-1]["day"]
    dates = {p["day"] for p in points}
    if start not in dates or end not in dates or start > end:
        raise HTTPException(422, "Choose an ordered pair of available closing dates")
    rows = [p for p in points if start <= p["day"] <= end]
    units = defaultdict(D)
    gains = defaultdict(D)
    income = fees = flows = D(0)
    by_day = defaultdict(list)
    for e in events:
        by_day[e["day"]].append(e)
    previous = None
    returns = []
    series = []
    growth = benchmark_growth = peak = D(1)
    for p in points:
        day = p["day"]
        if day > end:
            break
        if day > start:
            for symbol, q in units.items():
                if q:
                    gains[symbol] += q * (
                        prices[day][symbol] - prices[previous["day"]][symbol]
                    )
            old = D(previous["equity"])
            flow = D(p["flow"])
            flows += flow
            r = (D(p["equity"]) - old - flow) / old
            returns.append(r)
            growth *= 1 + r
            peak = max(peak, growth)
            benchmark_growth = prices[day][benchmark] / prices[start][benchmark]
        for e in by_day[day]:
            if e["kind"] in ("buy", "sell"):
                units[e["symbol"]] += e["quantity"] * (1 if e["kind"] == "buy" else -1)
            elif day > start and e["kind"] == "dividend":
                income += e["amount"]
            elif day > start and e["kind"] == "fee":
                fees += e["amount"]
        if day >= start:
            series.append(
                dict(
                    day=day,
                    equity=p["equity"],
                    cash=p["cash"],
                    flow=p["flow"] if day > start else None,
                    daily_pct=p["daily_pct"] if day > start else None,
                    total_pct=float((growth - 1) * 100),
                    benchmark_pct=float((benchmark_growth - 1) * 100),
                    drawdown_pct=float((growth / peak - 1) * 100),
                )
            )
        previous = p
    equity = D(rows[-1]["equity"])
    holdings = {k: q * prices[end][k] for k, q in units.items() if q}
    cash = D(rows[-1]["cash"])
    allocation = [
        dict(symbol=k, value=str(v), weight_pct=float(100 * v / equity))
        for k, v in sorted(holdings.items())
    ]
    allocation.append(
        dict(symbol="Cash", value=str(cash), weight_pct=float(100 * cash / equity))
    )
    symbols = sorted(set(holdings) | set(gains) | {benchmark})
    days = [p["day"] for p in rows]
    matrix = {a: {b: pair_stats(prices, days, a, b) for b in symbols} for a in symbols}
    net = equity - D(rows[0]["equity"]) - flows
    if (
        net != sum(gains.values()) + income - fees
        or sum(holdings.values()) + cash != equity
    ):
        raise HTTPException(409, "History does not reconcile with closing prices")
    return dict(
        start=start,
        end=end,
        benchmark=benchmark,
        observations=len(returns),
        allocation=allocation,
        equities=str(equity - cash),
        cash=str(cash),
        equity=str(equity),
        contributions=[
            dict(symbol=k, pnl=str(v))
            for k, v in sorted(gains.items(), key=lambda item: (-item[1], item[0]))
        ],
        dividends=str(income),
        fees=str(fees),
        net=str(net),
        external_flow=str(flows),
        matrix=matrix,
        series=series,
        **tail_loss(returns),
    )


def export_csv(report):
    output = StringIO(newline="")
    writer = csv.writer(output)
    writer.writerow(
        [
            "snapshot",
            "mode",
            "currency",
            "start_utc",
            "end_utc",
            "benchmark",
            "section",
            "key",
            "metric",
            "value",
            "observations",
        ]
    )
    prefix = [
        report["snapshot_id"],
        "demo",
        "USD",
        report["start"],
        report["end"],
        report["benchmark"],
    ]

    def write(section, key, metric, value, n=None):
        writer.writerow([*prefix, section, key, metric, value, n])

    for row in report["series"]:
        for metric, value in row.items():
            if metric != "day":
                write("daily", row["day"], metric, value)
    for row in report["allocation"]:
        for metric in ("value", "weight_pct"):
            write("allocation", row["symbol"], metric, row[metric])
    for row in report["contributions"]:
        write("contribution", row["symbol"], "pnl", row["pnl"])
    for metric in (
        "dividends",
        "fees",
        "net",
        "external_flow",
        "equities",
        "cash",
        "equity",
    ):
        write("summary", "portfolio", metric, report[metric])
    for metric in ("var_pct", "es_pct"):
        write(
            "historical_1d_95",
            "portfolio",
            metric,
            report[metric],
            report["observations"],
        )
    for a, row in report["matrix"].items():
        for b, cell in row.items():
            write("correlation", a, b, cell["value"], cell["n"])
    return output.getvalue()
