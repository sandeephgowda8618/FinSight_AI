"""Trailing calculations on ordered daily observations. No future interpolation."""

from decimal import Decimal as D


def ema(values, period):
    result = [None] * len(values)
    if len(values) >= period:
        current = sum(values[:period]) / period
        result[period - 1] = current
        for index in range(period, len(values)):
            current += (values[index] - current) * 2 / (period + 1)
            result[index] = current
    return result


def annotate(rows, period):
    prices = [D(r["close_price"]) for r in rows]
    means = ema(prices, period)
    fast, slow = ema(prices, 12), ema(prices, 26)
    macd = [a - b for a, b in zip(fast, slow) if b is not None]
    signals = ema(macd, 9)
    gain = loss = D(0)
    for i, row in enumerate(rows):
        numbers = {
            "ema": means[i],
            "sma": None,
            "upper": None,
            "lower": None,
            "rsi": None,
            "macd": None,
            "signal": None,
            "volume_sma": None,
        }
        if i >= period - 1:
            window = prices[i - period + 1 : i + 1]
            volumes = [r["volume"] for r in rows[i - period + 1 : i + 1]]
            mean = sum(window) / period
            width = 2 * (sum((p - mean) ** 2 for p in window) / period).sqrt()
            numbers.update(sma=mean, upper=mean + width, lower=mean - width)
            if None not in volumes:
                numbers["volume_sma"] = sum(map(D, volumes)) / period
        if i:
            delta = prices[i] - prices[i - 1]
            up, down = max(delta, 0), max(-delta, 0)
            if i <= period:
                gain += up
                loss += down
                if i == period:
                    gain /= period
                    loss /= period
            else:
                gain = (gain * (period - 1) + up) / period
                loss = (loss * (period - 1) + down) / period
            if i >= period and gain + loss:
                numbers["rsi"] = 100 * gain / (gain + loss)
        if i >= 25:
            numbers.update(macd=macd[i - 25], signal=signals[i - 25])
        row["indicators"] = {
            key: format(value, ".6f") if value is not None else None
            for key, value in numbers.items()
        }
    return rows
