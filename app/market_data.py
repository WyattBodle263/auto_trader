from datetime import datetime, timedelta

import pandas as pd
import requests
from alpaca.data.enums import DataFeed
from alpaca.data.historical import StockHistoricalDataClient
from alpaca.data.requests import StockBarsRequest
from alpaca.data.timeframe import TimeFrame, TimeFrameUnit

ALPHA_VANTAGE_URL = "https://www.alphavantage.co/query"


class MarketDataError(Exception):
    pass


def _bar_timeframe(cfg) -> TimeFrame:
    return TimeFrame(cfg.BAR_TIMEFRAME_MINUTES, TimeFrameUnit.Minute)


def get_bars_alpaca(symbol: str, cfg) -> pd.DataFrame:
    """Returns OHLC bars for `symbol`, oldest -> newest, at cfg.BAR_TIMEFRAME_MINUTES
    granularity, using Alpaca's own market data. Used by auto_trade.py."""
    return get_bars_batch([symbol], cfg)[symbol]


def get_bars_batch(symbols: list[str], cfg, chunk_size: int = 100) -> dict:
    """Same as get_bars_alpaca but for many symbols at once -- a single
    Alpaca request can cover `chunk_size` symbols, which is far cheaper than
    one request per symbol when scanning a large universe. Symbols with no
    data (delisted, bad ticker, etc.) are simply omitted from the result
    rather than raising. Returns {symbol: DataFrame[open, high, low, close]}.
    """
    client = StockHistoricalDataClient(cfg.ALPACA_API_KEY, cfg.ALPACA_SECRET_KEY)
    start = datetime.utcnow() - timedelta(days=cfg.BAR_LOOKBACK_DAYS)
    timeframe = _bar_timeframe(cfg)

    result: dict = {}
    for i in range(0, len(symbols), chunk_size):
        chunk = symbols[i : i + chunk_size]
        request = StockBarsRequest(
            symbol_or_symbols=chunk,
            timeframe=timeframe,
            start=start,
            feed=DataFeed.IEX,
        )
        bars = client.get_stock_bars(request)
        for symbol in chunk:
            rows = bars.data.get(symbol, [])
            if not rows:
                continue
            df = pd.DataFrame(
                {
                    "open": [float(b.open) for b in rows],
                    "high": [float(b.high) for b in rows],
                    "low": [float(b.low) for b in rows],
                    "close": [float(b.close) for b in rows],
                },
                index=[b.timestamp for b in rows],
            )
            result[symbol] = df.sort_index()

    return result


def get_daily_ohlc(symbol: str, api_key: str, outputsize: str = "compact") -> pd.DataFrame:
    """Returns daily OHLC bars for `symbol`, oldest -> newest, via Alpha
    Vantage. Used only by main.py (advisory path).

    outputsize="compact" = last ~100 trading days (enough for SMA50/RSI14/MACD).
    Use "full" if you raise SMA_SLOW above ~80.
    """
    resp = requests.get(
        ALPHA_VANTAGE_URL,
        params={
            "function": "TIME_SERIES_DAILY",
            "symbol": symbol,
            "outputsize": outputsize,
            "apikey": api_key,
        },
        timeout=30,
    )
    resp.raise_for_status()
    data = resp.json()

    series = data.get("Time Series (Daily)")
    if series is None:
        raise MarketDataError(f"No price data for {symbol}: {data}")

    df = pd.DataFrame(
        {
            "open": {d: float(v["1. open"]) for d, v in series.items()},
            "high": {d: float(v["2. high"]) for d, v in series.items()},
            "low": {d: float(v["3. low"]) for d, v in series.items()},
            "close": {d: float(v["4. close"]) for d, v in series.items()},
        }
    ).sort_index()
    df.index = pd.to_datetime(df.index)
    return df
