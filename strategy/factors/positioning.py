"""
Positioning Factor Group — Funding Rate + Open Interest.
Market microstructure signals from crowd behavior.
"""

from data.features import FeatureStore
from strategy.factors.base import BaseFactor, FactorResult, FactorRegistry


class FundingFactor(BaseFactor):
    """Contrarian funding rate signal."""

    @property
    def name(self) -> str:
        return "funding_rate"

    @property
    def group(self) -> str:
        return "positioning"

    def score(self, features: FeatureStore, regime: str) -> FactorResult:
        rate = features.funding_rate

        if abs(rate) < 0.0001:  # 0.01% — normal range
            return FactorResult(
                score=0.0,
                reason=f"Funding neutral ({rate:.4%})",
                details={"funding_rate": rate},
            )

        # Contrarian: positive funding → crowd over-leveraged long → bearish signal
        if rate > 0.0005:    # > 0.05%
            score = -0.8
        elif rate > 0.0003:  # > 0.03%
            score = -0.5
        elif rate > 0.0001:  # > 0.01%
            score = -0.2
        elif rate < -0.0005:
            score = 0.8
        elif rate < -0.0003:
            score = 0.5
        elif rate < -0.0001:
            score = 0.2
        else:
            score = 0.0

        direction = "bearish (contrarian)" if rate > 0 else "bullish (contrarian)"
        return FactorResult(
            score=score,
            reason=f"Funding {rate:.4%} → {direction}",
            details={"funding_rate": rate},
        )


class OpenInterestFactor(BaseFactor):
    """OI + price combination analysis."""

    @property
    def name(self) -> str:
        return "open_interest"

    @property
    def group(self) -> str:
        return "positioning"

    def score(self, features: FeatureStore, regime: str) -> FactorResult:
        oi_change = features.oi_change_pct
        price_change = features.price_change_pct

        if abs(oi_change) < 0.005:  # < 0.5% change — not significant
            return FactorResult(
                score=0.0,
                reason=f"OI change insignificant ({oi_change:.2%})",
                details={"oi_change_pct": oi_change, "price_change_pct": price_change},
            )

        oi_magnitude = min(abs(oi_change) / 0.05, 1.0)  # Normalize to [0, 1]

        if oi_change > 0 and price_change > 0:
            # New money entering + price up = bullish
            score = oi_magnitude * 0.8
            reason = "OI↑ + Price↑ = new money bullish"
        elif oi_change > 0 and price_change < 0:
            # New money entering + price down = bearish
            score = -oi_magnitude * 0.8
            reason = "OI↑ + Price↓ = new money bearish"
        elif oi_change < 0 and price_change < 0:
            # Closing + price down = capitulation (may bounce)
            score = oi_magnitude * 0.3
            reason = "OI↓ + Price↓ = capitulation unwinding"
        elif oi_change < 0 and price_change > 0:
            # Closing + price up = short squeeze or profit taking
            score = -oi_magnitude * 0.2
            reason = "OI↓ + Price↑ = profit taking"
        else:
            score = 0.0
            reason = "OI mixed signal"

        return FactorResult(
            score=max(-1.0, min(1.0, score)),
            reason=reason,
            details={"oi_change_pct": round(oi_change, 4), "price_change_pct": round(price_change, 4)},
        )


# Register
FactorRegistry.register(FundingFactor())
FactorRegistry.register(OpenInterestFactor())
