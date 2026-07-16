"""
Feature Store — V2.1
Computes ALL indicators once per evaluation cycle.
Factors read from FeatureStore. Never compute indicators themselves.
"""

import logging
from dataclasses import dataclass, field

import numpy as np
import pandas as pd
import ta

import config
from data.fetcher import BinanceFetcher

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class FeatureStore:
    """
    Immutable feature snapshot. Computed once, read by all pipeline stages.
    frozen=True prevents mutation during pipeline run.
    """

    # ── Price ──
    close_1h: float = 0.0
    close_4h: float = 0.0
    high_1h: float = 0.0
    low_1h: float = 0.0

    # ── Trend ──
    ema_fast_1h: float = 0.0     # EMA(21) on 1H
    ema_slow_1h: float = 0.0     # EMA(55) on 1H
    ema_fast_4h: float = 0.0     # EMA(21) on 4H
    ema_slow_4h: float = 0.0     # EMA(55) on 4H
    adx_1h: float = 0.0          # ADX(14) on 1H

    # ── Volatility ──
    atr_1h: float = 0.0          # ATR(14) on 1H
    atr_percentile: float = 50.0 # Percentile over window
    bb_upper: float = 0.0
    bb_lower: float = 0.0
    bb_middle: float = 0.0
    bb_width: float = 0.0        # (upper - lower) / middle
    bb_width_percentile: float = 50.0
    bb_position: float = 0.5     # 0.0=lower, 1.0=upper

    # ── Momentum ──
    volume_1h: float = 0.0
    avg_volume_20: float = 0.0
    volume_ratio: float = 1.0    # current / average
    obv_slope: float = 0.0       # Normalized OBV change over lookback

    # ── Mean Reversion ──
    rsi_1h: float = 50.0         # RSI(14)
    vwap_1h: float = 0.0         # Rolling VWAP approximation
    price_vwap_zscore: float = 0.0

    # ── Positioning ──
    funding_rate: float = 0.0
    oi_current: float = 0.0
    oi_change_pct: float = 0.0   # OI change %
    price_change_pct: float = 0.0  # Price change over OI lookback

    def to_dict(self) -> dict:
        """Serialize for event logging."""
        return {
            k: round(v, 6) if isinstance(v, float) else v
            for k, v in self.__dict__.items()
        }


class FeatureComputer:
    """
    Computes FeatureStore from raw market data.
    Called once per evaluation cycle.
    """

    def __init__(self, fetcher: BinanceFetcher):
        self.fetcher = fetcher

    def compute(self) -> FeatureStore:
        """Fetch raw data and compute all features."""
        logger.info("Computing features...")

        # Fetch raw klines
        df_1h = self.fetcher.get_klines(config.TF_PRIMARY)
        df_4h = self.fetcher.get_klines(config.TF_TREND_FILTER)

        # Fetch positioning data
        funding = self.fetcher.get_funding_rate()
        oi_history = self.fetcher.get_open_interest_history(period="1h", limit=5)

        # Compute all indicators
        features = self._build_features(df_1h, df_4h, funding, oi_history)

        logger.info(
            f"Features computed | close={features.close_1h:.2f} "
            f"ATR={features.atr_1h:.2f} ADX={features.adx_1h:.1f} "
            f"RSI={features.rsi_1h:.1f}"
        )

        return features

    def _build_features(
        self, df_1h: pd.DataFrame, df_4h: pd.DataFrame,
        funding: dict, oi_history: list,
    ) -> FeatureStore:
        """Build immutable FeatureStore from raw data."""

        # ── Trend indicators ──
        ema_fast_1h = ta.trend.ema_indicator(df_1h["close"], window=config.EMA_FAST).iloc[-1]
        ema_slow_1h = ta.trend.ema_indicator(df_1h["close"], window=config.EMA_SLOW).iloc[-1]
        ema_fast_4h = ta.trend.ema_indicator(df_4h["close"], window=config.EMA_FAST).iloc[-1]
        ema_slow_4h = ta.trend.ema_indicator(df_4h["close"], window=config.EMA_SLOW).iloc[-1]

        adx_indicator = ta.trend.ADXIndicator(
            df_1h["high"], df_1h["low"], df_1h["close"],
            window=config.ADX_PERIOD,
        )
        adx_1h = adx_indicator.adx().iloc[-1]

        # ── Volatility indicators ──
        atr_series = ta.volatility.average_true_range(
            df_1h["high"], df_1h["low"], df_1h["close"],
            window=config.ATR_PERIOD,
        )
        atr_1h = atr_series.iloc[-1]

        # ATR percentile
        atr_window = atr_series.dropna().tail(config.ATR_PERCENTILE_WINDOW)
        atr_percentile = _percentile_rank(atr_1h, atr_window)

        # Bollinger Bands
        bb = ta.volatility.BollingerBands(
            df_1h["close"], window=config.BB_PERIOD, window_dev=config.BB_STD,
        )
        bb_upper = bb.bollinger_hband().iloc[-1]
        bb_lower = bb.bollinger_lband().iloc[-1]
        bb_middle = bb.bollinger_mavg().iloc[-1]
        bb_width = (bb_upper - bb_lower) / bb_middle if bb_middle > 0 else 0.0

        # BB width percentile
        bb_width_series = (bb.bollinger_hband() - bb.bollinger_lband()) / bb.bollinger_mavg()
        bb_width_series = bb_width_series.dropna().tail(config.BB_PERCENTILE_WINDOW)
        bb_width_percentile = _percentile_rank(bb_width, bb_width_series)

        # BB position (where price sits within bands)
        close_1h = df_1h["close"].iloc[-1]
        bb_range = bb_upper - bb_lower
        bb_position = (close_1h - bb_lower) / bb_range if bb_range > 0 else 0.5

        # ── Momentum indicators ──
        volume_1h = df_1h["volume"].iloc[-1]
        avg_volume_20 = df_1h["volume"].tail(config.VOLUME_AVG_PERIOD).mean()
        volume_ratio = volume_1h / avg_volume_20 if avg_volume_20 > 0 else 1.0

        # OBV slope
        obv = ta.volume.on_balance_volume(df_1h["close"], df_1h["volume"])
        obv_recent = obv.tail(config.OBV_LOOKBACK)
        if len(obv_recent) >= 2 and obv_recent.iloc[0] != 0:
            obv_slope = (obv_recent.iloc[-1] - obv_recent.iloc[0]) / abs(obv_recent.iloc[0])
        else:
            obv_slope = 0.0

        # ── Mean Reversion indicators ──
        rsi_1h = ta.momentum.rsi(df_1h["close"], window=config.RSI_PERIOD).iloc[-1]

        # VWAP approximation (volume-weighted average price over window)
        vwap_window = df_1h.tail(config.VWAP_PERIOD)
        typical_price = (vwap_window["high"] + vwap_window["low"] + vwap_window["close"]) / 3
        vwap_1h = (typical_price * vwap_window["volume"]).sum() / vwap_window["volume"].sum() \
            if vwap_window["volume"].sum() > 0 else close_1h

        # Z-score of price vs VWAP
        price_series = df_1h["close"].tail(config.VWAP_PERIOD)
        price_std = price_series.std()
        price_vwap_zscore = (close_1h - vwap_1h) / price_std if price_std > 0 else 0.0

        # ── Positioning data ──
        funding_rate = funding.get("rate", 0.0)

        oi_current = 0.0
        oi_change_pct = 0.0
        price_change_pct = 0.0

        if oi_history and len(oi_history) >= 2:
            oi_current = oi_history[-1]["oi"]
            oi_oldest = oi_history[0]["oi"]
            oi_change_pct = (oi_current - oi_oldest) / oi_oldest if oi_oldest > 0 else 0.0

            # Price change over same period
            lookback = min(len(oi_history), len(df_1h))
            if lookback >= 2:
                price_change_pct = (close_1h - df_1h["close"].iloc[-lookback]) / df_1h["close"].iloc[-lookback]

        return FeatureStore(
            # Price
            close_1h=close_1h,
            close_4h=df_4h["close"].iloc[-1],
            high_1h=df_1h["high"].iloc[-1],
            low_1h=df_1h["low"].iloc[-1],
            # Trend
            ema_fast_1h=ema_fast_1h,
            ema_slow_1h=ema_slow_1h,
            ema_fast_4h=ema_fast_4h,
            ema_slow_4h=ema_slow_4h,
            adx_1h=adx_1h if not pd.isna(adx_1h) else 0.0,
            # Volatility
            atr_1h=atr_1h if not pd.isna(atr_1h) else 0.0,
            atr_percentile=atr_percentile,
            bb_upper=bb_upper,
            bb_lower=bb_lower,
            bb_middle=bb_middle,
            bb_width=bb_width,
            bb_width_percentile=bb_width_percentile,
            bb_position=max(0.0, min(1.0, bb_position)),
            # Momentum
            volume_1h=volume_1h,
            avg_volume_20=avg_volume_20,
            volume_ratio=volume_ratio,
            obv_slope=obv_slope,
            # Mean Reversion
            rsi_1h=rsi_1h if not pd.isna(rsi_1h) else 50.0,
            vwap_1h=vwap_1h,
            price_vwap_zscore=price_vwap_zscore,
            # Positioning
            funding_rate=funding_rate,
            oi_current=oi_current,
            oi_change_pct=oi_change_pct,
            price_change_pct=price_change_pct,
        )


def _percentile_rank(value: float, series: pd.Series) -> float:
    """Calculate percentile rank of value within series."""
    if len(series) == 0:
        return 50.0
    rank = (series < value).sum() / len(series) * 100
    return round(rank, 1)
