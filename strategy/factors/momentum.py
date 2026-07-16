"""
Momentum Factor Group — Volume Spike + OBV Trend.
Reads from FeatureStore only.
"""

from data.features import FeatureStore
from strategy.factors.base import BaseFactor, FactorResult, FactorRegistry


class VolumeSpikeFactor(BaseFactor):
    """Volume spike detection — confirms candle direction."""

    @property
    def name(self) -> str:
        return "volume_spike"

    @property
    def group(self) -> str:
        return "momentum"

    def score(self, features: FeatureStore, regime: str) -> FactorResult:
        ratio = features.volume_ratio

        # Volume must be above average to count
        if ratio < 1.0:
            return FactorResult(
                score=0.0,
                reason=f"Below avg volume (ratio={ratio:.2f})",
                details={"volume_ratio": round(ratio, 2)},
            )

        # Spike strength
        if ratio > 3.0:
            spike_strength = 1.0
        elif ratio > 2.0:
            spike_strength = 0.8
        elif ratio > 1.5:
            spike_strength = 0.5
        else:
            spike_strength = 0.2

        # Direction from candle (close vs open approximated by EMA position)
        candle_direction = 1.0 if features.close_1h > features.ema_fast_1h else -1.0
        score = candle_direction * spike_strength

        return FactorResult(
            score=max(-1.0, min(1.0, score)),
            reason=f"Vol ratio={ratio:.2f} spike={spike_strength:.1f}",
            details={"volume_ratio": round(ratio, 2), "spike_strength": spike_strength},
        )


class OBVFactor(BaseFactor):
    """OBV trend and divergence detection."""

    @property
    def name(self) -> str:
        return "obv_trend"

    @property
    def group(self) -> str:
        return "momentum"

    def score(self, features: FeatureStore, regime: str) -> FactorResult:
        obv_slope = features.obv_slope

        # Normalize slope to [-1, 1]
        if abs(obv_slope) < 0.01:
            score = 0.0
            reason = "OBV flat"
        else:
            # Clamp slope effect
            score = max(-1.0, min(1.0, obv_slope * 10))

            # Divergence check: OBV direction vs price direction
            price_direction = 1.0 if features.close_1h > features.ema_fast_1h else -1.0
            obv_direction = 1.0 if obv_slope > 0 else -1.0

            if price_direction != obv_direction:
                # Divergence — OBV overrides price
                score = obv_direction * 0.6
                reason = f"OBV divergence (OBV {'↑' if obv_slope > 0 else '↓'} vs price {'↑' if price_direction > 0 else '↓'})"
            else:
                reason = f"OBV confirms {'bullish' if obv_slope > 0 else 'bearish'}"

        return FactorResult(
            score=round(score, 4),
            reason=reason,
            details={"obv_slope": round(obv_slope, 6)},
        )


# Register
FactorRegistry.register(VolumeSpikeFactor())
FactorRegistry.register(OBVFactor())
