"""
Market Regime Detection — V2.1 Layer ③
4 base regimes + 2 event flags.
"""

import logging
from dataclasses import dataclass, field

import config
from data.features import FeatureStore

logger = logging.getLogger(__name__)


@dataclass
class RegimeResult:
    """Output of regime detection."""
    regime: str                    # TRENDING | RANGING | VOLATILE | QUIET
    confidence: float              # 0.0 to 1.0
    flags: list[str] = field(default_factory=list)  # LIQUIDATION | FUNDING_EXTREME
    skip: bool = False             # True if regime says no trading
    details: dict = field(default_factory=dict)

    def has_flag(self, flag: str) -> bool:
        return flag in self.flags


class RegimeDetector:
    """
    Classifies current market state from features.
    Detection order: QUIET → VOLATILE → TRENDING → RANGING (fallback).
    Event flags overlay independently.
    """

    def detect(self, features: FeatureStore) -> RegimeResult:
        """
        Detect current market regime.

        Args:
            features: Immutable feature snapshot

        Returns:
            RegimeResult with regime, confidence, and event flags
        """
        details = {
            "adx": features.adx_1h,
            "atr_percentile": features.atr_percentile,
            "bb_width_percentile": features.bb_width_percentile,
            "oi_change_pct": features.oi_change_pct,
            "funding_rate": features.funding_rate,
        }

        # ── Event Flags (independent of base regime) ──
        flags = []

        # LIQUIDATION: OI crash + ATR spike
        if (features.oi_change_pct < -config.REGIME_OI_DROP_LIQUIDATION
                and features.atr_percentile > config.REGIME_ATR_HIGH_PCT):
            flags.append("LIQUIDATION")

        # FUNDING_EXTREME
        if abs(features.funding_rate) > config.REGIME_FUNDING_EXTREME:
            flags.append("FUNDING_EXTREME")

        # ── Base Regime Detection (priority order) ──

        # QUIET: dead market
        if (features.atr_percentile < config.REGIME_ATR_LOW_PCT
                and features.bb_width_percentile < config.REGIME_BB_LOW_PCT):
            regime = "QUIET"
            confidence = 1.0 - (features.atr_percentile / config.REGIME_ATR_LOW_PCT)
            skip = True

        # VOLATILE: extreme swings
        elif features.atr_percentile > config.REGIME_ATR_HIGH_PCT:
            regime = "VOLATILE"
            confidence = min(1.0, (features.atr_percentile - config.REGIME_ATR_HIGH_PCT) / 20)
            skip = False

        # TRENDING: directional movement
        elif features.adx_1h > config.REGIME_ADX_TRENDING:
            ema_spread = abs(features.ema_fast_4h - features.ema_slow_4h) / features.ema_slow_4h \
                if features.ema_slow_4h > 0 else 0.0
            if ema_spread > config.REGIME_EMA_SPREAD_MIN:
                regime = "TRENDING"
                # Confidence from ADX strength + EMA spread
                adx_score = min(1.0, (features.adx_1h - config.REGIME_ADX_TRENDING) / 25)
                spread_score = min(1.0, ema_spread / 0.01)
                confidence = 0.5 * adx_score + 0.5 * spread_score
                skip = False
            else:
                regime = "RANGING"
                confidence = 0.5
                skip = False

        # RANGING: fallback
        else:
            regime = "RANGING"
            confidence = 1.0 - (features.adx_1h / config.REGIME_ADX_TRENDING) \
                if features.adx_1h < config.REGIME_ADX_TRENDING else 0.3
            skip = False

        # Fallback if confidence too low
        if confidence < config.REGIME_CONFIDENCE_FALLBACK and regime != "QUIET":
            regime = "RANGING"
            skip = False

        # LIQUIDATION flag → force skip
        if "LIQUIDATION" in flags:
            skip = True

        result = RegimeResult(
            regime=regime,
            confidence=round(confidence, 3),
            flags=flags,
            skip=skip,
            details=details,
        )

        flag_str = f" | flags: {flags}" if flags else ""
        logger.info(
            f"Regime: {regime} (conf: {confidence:.0%}){flag_str}"
            + (" | SKIP" if skip else "")
        )

        return result
