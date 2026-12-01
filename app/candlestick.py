from __future__ import annotations

import pandas as pd

# A handful of classic, well-documented candlestick patterns. These are
# shape-only heuristics on OHLC bars -- there is no strong academic consensus
# that any candlestick pattern has a real statistical edge in modern liquid
# markets, especially after costs. They're offered here as an additional,
# transparent signal, not a "proven" predictor.


def _body(row) -> float:
    return abs(row["close"] - row["open"])


def _range(row) -> float:
    return row["high"] - row["low"]


def bullish_engulfing(df: pd.DataFrame) -> bool:
    """Prior candle red, current candle green and its body fully engulfs
    the prior candle's body."""
    if len(df) < 2:
        return False
    prev, cur = df.iloc[-2], df.iloc[-1]
    prev_red = prev["close"] < prev["open"]
    cur_green = cur["close"] > cur["open"]
    engulfs = cur["open"] <= prev["close"] and cur["close"] >= prev["open"]
    return prev_red and cur_green and engulfs


def bearish_engulfing(df: pd.DataFrame) -> bool:
    if len(df) < 2:
        return False
    prev, cur = df.iloc[-2], df.iloc[-1]
    prev_green = prev["close"] > prev["open"]
    cur_red = cur["close"] < cur["open"]
    engulfs = cur["open"] >= prev["close"] and cur["close"] <= prev["open"]
    return prev_green and cur_red and engulfs


def hammer(df: pd.DataFrame) -> bool:
    """Small body near the top of the bar's range, long lower wick (>=2x the
    body), little to no upper wick. A reversal signal after a downtrend --
    this function only checks the candle's shape, not the preceding trend."""
    if len(df) < 1:
        return False
    row = df.iloc[-1]
    rng = _range(row)
    if rng <= 0:
        return False
    body = _body(row)
    lower_wick = min(row["open"], row["close"]) - row["low"]
    upper_wick = row["high"] - max(row["open"], row["close"])
    return (
        body / rng < 0.35
        and lower_wick >= 2 * body
        and upper_wick <= 0.1 * rng
    )


def shooting_star(df: pd.DataFrame) -> bool:
    """Bearish mirror of hammer: small body near the bottom of the range,
    long upper wick, little to no lower wick."""
    if len(df) < 1:
        return False
    row = df.iloc[-1]
    rng = _range(row)
    if rng <= 0:
        return False
    body = _body(row)
    upper_wick = row["high"] - max(row["open"], row["close"])
    lower_wick = min(row["open"], row["close"]) - row["low"]
    return (
        body / rng < 0.35
        and upper_wick >= 2 * body
        and lower_wick <= 0.1 * rng
    )


def morning_star(df: pd.DataFrame) -> bool:
    """Three-bar bullish reversal: a long red candle, a small-bodied
    indecisive candle gapping down, then a green candle closing well into
    the first candle's body."""
    if len(df) < 3:
        return False
    first, middle, last = df.iloc[-3], df.iloc[-2], df.iloc[-1]
    first_red = first["close"] < first["open"]
    first_body = _body(first)
    middle_small = _body(middle) < 0.3 * first_body if first_body > 0 else False
    last_green = last["close"] > last["open"]
    last_recovers = last["close"] > (first["open"] + first["close"]) / 2
    return first_red and middle_small and last_green and last_recovers


def evening_star(df: pd.DataFrame) -> bool:
    """Bearish mirror of morning_star."""
    if len(df) < 3:
        return False
    first, middle, last = df.iloc[-3], df.iloc[-2], df.iloc[-1]
    first_green = first["close"] > first["open"]
    first_body = _body(first)
    middle_small = _body(middle) < 0.3 * first_body if first_body > 0 else False
    last_red = last["close"] < last["open"]
    last_drops = last["close"] < (first["open"] + first["close"]) / 2
    return first_green and middle_small and last_red and last_drops


# (pattern_name, base_conviction) -- a simple, fixed starting point blended
# with RSI headroom in strategy.py. Multi-candle reversal patterns are
# weighted a bit higher than single-candle ones, reflecting that they
# require more corroborating price action, not a claim about actual
# historical win rate.
BULLISH_PATTERNS = [
    ("morning_star", morning_star, 0.65),
    ("bullish_engulfing", bullish_engulfing, 0.55),
    ("hammer", hammer, 0.40),
]

BEARISH_PATTERNS = [
    ("evening_star", evening_star, 0.65),
    ("bearish_engulfing", bearish_engulfing, 0.55),
    ("shooting_star", shooting_star, 0.40),
]


def detect_bullish(df: pd.DataFrame):
    """Returns (pattern_name, base_conviction) for the first matching
    bullish pattern, or None."""
    for name, fn, conviction in BULLISH_PATTERNS:
        if fn(df):
            return name, conviction
    return None


def detect_bearish(df: pd.DataFrame):
    for name, fn, conviction in BEARISH_PATTERNS:
        if fn(df):
            return name, conviction
    return None
