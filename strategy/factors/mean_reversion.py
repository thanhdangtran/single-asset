"""
Mean Reversion Factor Group — RSI + VWAP Z-score.
Regime-adaptive: inverts logic in TRENDING regime.
"""

from data.features import FeatureStore
from strategy.factors.base import BaseFactor, FactorResult, FactorRegistry


class RSIFactor(BaseFactor):
    """RSI oversold/overbought with regime adaptation."""

    @property
    def name(self) -> str:
        return "rsi"

    @property
    def group(self) -> str:
        return "mean_reversion"

    def score(self, features: FeatureStore, regime: str) -> FactorResult:
        rsi = features.rsi_1h

        # Base reversion score
        if rsi < 20:
            raw_score = 0.9   # Very oversold → strong buy signal
        elif rsi < 30:
            raw_score = 0.5   # Oversold → buy
        elif rsi > 80:
            raw_score = -0.9  # Very overbought → strong sell
        elif rsi > 70:
            raw_score = -0.5  # Overbought → sell
        elif 45 < rsi < 55:
            raw_score = 0.0   # Neutral
        elif rsi < 45:
            raw_score = 0.2
        else:
            raw_score = -0.2

        # Regime adaptation
        if regime == "TRENDING":
            # In trending market: oversold in downtrend = MORE bearish (continuation)
            score = -raw_score * 0.5
            adaptation = "inverted (trending)"
        elif regime == "RANGING":
            score = raw_score
            adaptation = "classic (ranging)"
        else:
            score = raw_score * 0.5
            adaptation = "dampened"

        return FactorResult(
            score=max(-1.0, min(1.0, score)),
            reason=f"RSI={rsi:.1f} → {adaptation}",
            details={"rsi": round(rsi, 1), "raw_score": raw_score, "regime": regime},
        )


class VWAPZscoreFactor(BaseFactor):
    """Price deviation from VWAP measured as Z-score."""

    @property
    def name(self) -> str:
        return "vwap_zscore"

    @property
    def group(self) -> str:
        return "mean_reversion"

    def score(self, features: FeatureStore, regime: str) -> FactorResult:
        z = features.price_vwap_zscore

        # Base score: deviation → reversion expectation
        if abs(z) < 0.5:
            raw_score = 0.0
            strength = "near VWAP"
        elif z > 2.0:
            raw_score = -0.9   # Very extended above → expect drop
            strength = "extreme high"
        elif z > 1.0:
            raw_score = -0.5
            strength = "above VWAP"
        elif z < -2.0:
            raw_score = 0.9    # Very extended below → expect bounce
            strength = "extreme low"
        elif z < -1.0:
            raw_score = 0.5
            strength = "below VWAP"
        else:
            raw_score = -z * 0.3
            strength = "mild deviation"

        # Regime adaptation
        if regime == "TRENDING":
            score = -raw_score * 0.5
        elif regime == "RANGING":
            score = raw_score
        else:
            score = raw_score * 0.5

        return FactorResult(
            score=max(-1.0, min(1.0, score)),
            reason=f"Z-score={z:.2f} ({strength})",
            details={"zscore": round(z, 3), "raw_score": raw_score},
        )


# Register
FactorRegistry.register(RSIFactor())
FactorRegistry.register(VWAPZscoreFactor())
