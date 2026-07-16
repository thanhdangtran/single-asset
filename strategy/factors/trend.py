"""
Trend Factor Group — EMA Cross + ADX Strength.
Reads from FeatureStore only.
"""

from data.features import FeatureStore
from strategy.factors.base import BaseFactor, FactorResult, FactorRegistry


class EMAFactor(BaseFactor):
    """EMA cross direction and alignment across timeframes."""

    @property
    def name(self) -> str:
        return "ema_cross"

    @property
    def group(self) -> str:
        return "trend"

    def score(self, features: FeatureStore, regime: str) -> FactorResult:
        # 4H direction
        if features.ema_slow_4h == 0:
            return FactorResult(score=0.0, reason="No 4H EMA data")

        spread_4h = (features.ema_fast_4h - features.ema_slow_4h) / features.ema_slow_4h
        direction_4h = 1.0 if spread_4h > 0 else -1.0 if spread_4h < 0 else 0.0

        # Magnitude (capped at 1% spread → max score)
        magnitude = min(abs(spread_4h) / 0.01, 1.0)

        # 1H alignment check
        spread_1h = (features.ema_fast_1h - features.ema_slow_1h) / features.ema_slow_1h \
            if features.ema_slow_1h > 0 else 0.0
        direction_1h = 1.0 if spread_1h > 0 else -1.0

        aligned = direction_4h == direction_1h
        alignment_mult = 1.0 if aligned else 0.5

        score = direction_4h * magnitude * alignment_mult

        return FactorResult(
            score=max(-1.0, min(1.0, score)),
            reason=f"4H {'bull' if direction_4h > 0 else 'bear'} "
                   f"spread={spread_4h:.4f} "
                   f"{'aligned' if aligned else 'misaligned'}",
            details={
                "spread_4h": round(spread_4h, 6),
                "spread_1h": round(spread_1h, 6),
                "aligned": aligned,
            },
        )


class ADXFactor(BaseFactor):
    """ADX trend strength."""

    @property
    def name(self) -> str:
        return "adx_strength"

    @property
    def group(self) -> str:
        return "trend"

    def score(self, features: FeatureStore, regime: str) -> FactorResult:
        adx = features.adx_1h

        # ADX provides strength, not direction
        # Direction comes from EMA — ADX just amplifies
        if adx > 40:
            strength = 1.0
        elif adx > 25:
            strength = (adx - 25) / 15  # 0.0 to 1.0
        elif adx > 20:
            strength = 0.0  # Neutral zone
        else:
            strength = -(20 - adx) / 20 * 0.5  # Weak negative for very low ADX

        # Direction from EMA
        direction = 1.0 if features.ema_fast_1h > features.ema_slow_1h else -1.0
        score = direction * strength

        return FactorResult(
            score=max(-1.0, min(1.0, score)),
            reason=f"ADX={adx:.1f} strength={strength:.2f}",
            details={"adx": round(adx, 1), "strength": round(strength, 3)},
        )


# Register
FactorRegistry.register(EMAFactor())
FactorRegistry.register(ADXFactor())
