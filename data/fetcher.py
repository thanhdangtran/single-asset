"""
Binance API data fetcher.
Handles klines, funding rate, open interest.
Drops last incomplete candle to prevent look-ahead bias.
"""

import logging

import pandas as pd
from binance.client import Client
from binance.exceptions import BinanceAPIException

import config

logger = logging.getLogger(__name__)


class BinanceFetcher:
    """Fetches raw market data from Binance Futures API."""

    def __init__(self):
        self.client = Client(
            api_key=config.BINANCE_API_KEY,
            api_secret=config.BINANCE_API_SECRET,
        )
        self.symbol = config.SYMBOL

    def get_klines(self, interval: str, limit: int = None) -> pd.DataFrame:
        """
        Fetch klines and drop last incomplete candle.
        Returns DataFrame with: timestamp, open, high, low, close, volume
        """
        limit = limit or config.KLINE_LIMIT
        try:
            raw = self.client.futures_klines(
                symbol=self.symbol, interval=interval, limit=limit + 1,
            )
        except BinanceAPIException as e:
            logger.error(f"Klines fetch error ({interval}): {e}")
            raise

        df = pd.DataFrame(raw, columns=[
            "timestamp", "open", "high", "low", "close", "volume",
            "close_time", "quote_volume", "trades",
            "taker_buy_base", "taker_buy_quote", "ignore",
        ])

        for col in ["open", "high", "low", "close", "volume", "quote_volume"]:
            df[col] = df[col].astype(float)

        df["timestamp"] = pd.to_datetime(df["timestamp"], unit="ms", utc=True)

        # Drop last incomplete candle — zero look-ahead bias
        df = df.iloc[:-1].reset_index(drop=True)

        logger.debug(f"Fetched {len(df)} {interval} candles | latest: {df['timestamp'].iloc[-1]}")
        return df

    def get_funding_rate(self) -> dict:
        """Get latest funding rate."""
        try:
            data = self.client.futures_funding_rate(
                symbol=self.symbol, limit=1,
            )
            if data:
                rate = float(data[-1]["fundingRate"])
                return {
                    "rate": rate,
                    "timestamp": data[-1]["fundingTime"],
                }
            return {"rate": 0.0, "timestamp": None}
        except BinanceAPIException as e:
            logger.warning(f"Funding rate fetch error: {e}")
            return {"rate": 0.0, "timestamp": None}

    def get_open_interest_history(
        self, period: str = "1h", limit: int = 5,
    ) -> list[dict]:
        """Get OI history."""
        try:
            data = self.client.futures_open_interest_hist(
                symbol=self.symbol, period=period, limit=limit,
            )
            return [
                {
                    "oi": float(d["sumOpenInterest"]),
                    "oi_value": float(d["sumOpenInterestValue"]),
                    "timestamp": d["timestamp"],
                }
                for d in data
            ]
        except BinanceAPIException as e:
            logger.warning(f"OI history fetch error: {e}")
            return []

    def get_current_price(self) -> float:
        """Get current mark price."""
        try:
            ticker = self.client.futures_mark_price(symbol=self.symbol)
            return float(ticker["markPrice"])
        except BinanceAPIException as e:
            logger.error(f"Price fetch error: {e}")
            return 0.0
