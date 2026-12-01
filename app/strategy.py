from __future__ import annotations

from dataclasses import dataclass

import pandas as pd

from . import candlestick, indicators


@dataclass
class Signal:
    symbol: str
    action: str  # "BUY", "SELL", or "HOLD"
    reason: str
    # 0-1 "how strong does this particular BUY signal look", meaningful only
    # when action == "BUY" -- used to scale position size (see risk.py).
    # This is a transparent heuristic blend, not a model prediction and not
    # a claim about expected return.
    conviction: float = 0.0


def _macd_crossed(row, prev_row) -> str | None:
    if prev_row["macd"] <= prev_row["macd_signal"] and row["macd"] > row["macd_signal"]:
        return "bullish"
    if prev_row["macd"] >= prev_row["macd_signal"] and row["macd"] < row["macd_signal"]:
        return "bearish"
    return None


def _clamp01(x: float) -> float:
    return min(max(x, 0.0), 1.0)


def _buy_conviction(row, cfg) -> float:
    """Blends three signals already computed for the trend+MACD BUY decision
    into a single 0-1 score: how far the trend has separated, how strong the
    MACD histogram is relative to price, and how much RSI headroom is left
    before overbought. Each component is capped at a somewhat arbitrary
    "full score" threshold -- this is a simple, auditable heuristic, not a
    fitted model.
    """
    trend_gap = (row["sma_fast"] - row["sma_slow"]) / row["sma_slow"]
    trend_score = _clamp01(trend_gap / 0.05)  # >=5% SMA separation = full score

    macd_strength = row["macd_hist"] / row["close"]
    macd_score = _clamp01(macd_strength / 0.02)  # >=2% of price = full score

    rsi_headroom = (cfg.RSI_OVERBOUGHT - row["rsi"]) / cfg.RSI_OVERBOUGHT
    rsi_score = _clamp01(rsi_headroom)

    return (trend_score + macd_score + rsi_score) / 3


def _pattern_conviction(base_conviction: float, row, cfg) -> float:
    """For a candlestick-pattern-triggered signal: blend the pattern's fixed
    base conviction with RSI headroom, same spirit as _buy_conviction."""
    rsi_headroom = _clamp01((cfg.RSI_OVERBOUGHT - row["rsi"]) / cfg.RSI_OVERBOUGHT)
    return _clamp01((base_conviction + rsi_headroom) / 2)


def evaluate(symbol: str, ohlc: pd.DataFrame, cfg) -> Signal:
    """Two independent ways a BUY/SELL can fire (alternative triggers, not
    both required):
    1. Trend (SMA fast/slow) confirmed by momentum (MACD crossover).
    2. A recognized candlestick pattern (see candlestick.py) -- these are
       classic, well-documented shapes, not a claim of proven edge.

    Either path still requires RSI to not already be overbought/oversold --
    a guard rail against chasing an already-extended move, kept on both
    paths since it protects regardless of which signal triggered it.
    """
    closes = ohlc["close"]
    df = indicators.compute_all(closes, cfg)
    if len(df) < 2 or df.iloc[-1].isna().any():
        return Signal(symbol, "HOLD", "not enough price history yet")

    row, prev_row = df.iloc[-1], df.iloc[-2]
    trend_bullish = row["sma_fast"] > row["sma_slow"]
    trend_bearish = row["sma_fast"] < row["sma_slow"]
    macd_cross = _macd_crossed(row, prev_row)

    trend_macd_buy = trend_bullish and macd_cross == "bullish"
    trend_macd_sell = trend_bearish and macd_cross == "bearish"
    bullish_pattern = candlestick.detect_bullish(ohlc)
    bearish_pattern = candlestick.detect_bearish(ohlc)

    if (trend_macd_buy or bullish_pattern) and row["rsi"] < cfg.RSI_OVERBOUGHT:
        if trend_macd_buy:
            conviction = _buy_conviction(row, cfg)
            reason = (
                f"uptrend (SMA{cfg.SMA_FAST} > SMA{cfg.SMA_SLOW}) + fresh bullish MACD "
                f"crossover, RSI {row['rsi']:.0f} (not overbought), conviction {conviction:.2f}"
            )
        else:
            pattern_name, base_conviction = bullish_pattern
            conviction = _pattern_conviction(base_conviction, row, cfg)
            reason = (
                f"candlestick pattern '{pattern_name}' (alternative trigger), "
                f"RSI {row['rsi']:.0f} (not overbought), conviction {conviction:.2f}"
            )
        return Signal(symbol, "BUY", reason, conviction=conviction)

    if (trend_macd_sell or bearish_pattern) and row["rsi"] > cfg.RSI_OVERSOLD:
        if trend_macd_sell:
            reason = (
                f"downtrend (SMA{cfg.SMA_FAST} < SMA{cfg.SMA_SLOW}) + fresh bearish MACD "
                f"crossover, RSI {row['rsi']:.0f} (not oversold)"
            )
        else:
            pattern_name, _ = bearish_pattern
            reason = (
                f"candlestick pattern '{pattern_name}' (alternative trigger), "
                f"RSI {row['rsi']:.0f} (not oversold)"
            )
        return Signal(symbol, "SELL", reason)

    return Signal(symbol, "HOLD", f"no confirmed signal (RSI {row['rsi']:.0f})")
