"""
Decision Engine — V2.1 Layer ⑥
Aggregates factor scores → direction + confidence + reasoning.
"""

import logging
from dataclasses import dataclass, field
from typing import Optional

import config
from data.features import FeatureStore
from strategy.regime import RegimeResult
from strategy.filters import FilterResult
from strategy.factors.base import FactorRegistry

logger = logging.getLogger(__name__)


@dataclass
class VolatilityContext:
    """Non-directional volatility assessment."""
    tradeable: bool = True
    vol_regime: str = "normal"       # low | normal | high
    confidence_modifier: float = 1.0 # 0.7 to 1.0
    size_scale: float = 1.0          # 0.5 to 1.0


@dataclass
class Decision:
    """Full decision output with explainability."""
    direction: str          # "LONG" | "SHORT" | "NO_EDGE"
    confidence: float       # 0.0 to 1.0
    edge: str               # "HIGH" | "MEDIUM" | "LOW" | "NONE"
    threshold: float        # Adaptive threshold used
    agreement: list = field(default_factory=list)   # Groups aligned
    conflict: list = field(default_factory=list)     # Groups opposing
    regime: str = ""
    regime_confidence: float = 0.0
    reasoning: str = ""
    group_scores: dict = field(default_factory=dict) # group → score
    group_details: dict = field(default_factory=dict) # group → sub-factor details
    raw_score: float = 0.0
    vol_context: VolatilityContext = field(default_factory=VolatilityContext)

    def to_dict(self) -> dict:
        """Serialize for event logging."""
        return {
            "direction": self.direction,
            "confidence": round(self.confidence, 4),
            "edge": self.edge,
            "threshold": self.threshold,
            "agreement": self.agreement,
            "conflict": self.conflict,
            "regime": self.regime,
            "regime_confidence": self.regime_confidence,
            "reasoning": self.reasoning,
            "group_scores": {k: round(v, 4) for k, v in self.group_scores.items()},
            "raw_score": round(self.raw_score, 4),
        }


class DecisionEngine:
    """
    Aggregates factor group scores with regime-dependent weights.
    Produces direction, confidence, edge classification, and human-readable reasoning.
    """

    def decide(
        self,
        features: FeatureStore,
        regime_result: RegimeResult,
        filter_result: FilterResult,
    ) -> Decision:
        """
        Run factor engine + aggregate into decision.

        Steps:
            1. Compute volatility context
            2. Score all factor groups
            3. Weighted aggregation
            4. Agreement/conflict analysis
            5. Confidence calculation
            6. Threshold check
            7. Edge classification
            8. Generate reasoning
        """
        regime = regime_result.regime

        # Step 1: Volatility context
        vol_ctx = self._compute_vol_context(features)

        # Step 2: Score all factor groups
        weights = self._get_weights(regime, regime_result.flags)
        group_scores = {}
        group_details = {}

        # Import all factor modules to trigger registration
        import strategy.factors.trend
        import strategy.factors.momentum
        import strategy.factors.positioning
        import strategy.factors.mean_reversion

        for group_name in ["trend", "momentum", "positioning", "mean_reversion"]:
            score, details = FactorRegistry.score_group(group_name, features, regime)
            group_scores[group_name] = score
            group_details[group_name] = details

            w = weights.get(group_name, 1.0)
            logger.info(
                f"  {group_name:>16s}: {score:+.3f} (w={w:.1f}) | "
                + ", ".join(f"{k}={v.get('score', v) if isinstance(v, dict) else v}"
                           for k, v in details.items())
            )

        # Step 3: Weighted aggregation
        weighted_sum = sum(weights.get(g, 1.0) * s for g, s in group_scores.items())
        weight_total = sum(weights.get(g, 1.0) for g in group_scores)
        raw_score = weighted_sum / weight_total if weight_total > 0 else 0.0

        # Step 4: Agreement/conflict analysis
        direction_sign = 1 if raw_score > 0 else -1 if raw_score < 0 else 0
        agreement = []
        conflict = []
        for g, s in group_scores.items():
            if abs(s) <= 0.15:
                continue  # Neutral — skip
            if (s > 0 and direction_sign > 0) or (s < 0 and direction_sign < 0):
                agreement.append(g)
            else:
                conflict.append(g)

        # Step 5: Confidence
        confidence = abs(raw_score) * vol_ctx.confidence_modifier
        # Apply 4H trend dampen if neutral
        confidence *= filter_result.trend_dampen
        confidence = max(0.0, min(1.0, confidence))

        # Step 6: Threshold check
        threshold = config.THRESHOLD_BY_REGIME.get(regime, 0.55)
        if confidence < threshold:
            direction = "NO_EDGE"
            edge = "NONE"
        else:
            direction = "LONG" if raw_score > 0 else "SHORT"
            # Apply 4H alignment block
            if filter_result.trend_alignment == "bullish" and direction == "SHORT":
                direction = "NO_EDGE"
                edge = "NONE"
            elif filter_result.trend_alignment == "bearish" and direction == "LONG":
                direction = "NO_EDGE"
                edge = "NONE"
            else:
                # Step 7: Edge classification
                if confidence >= config.EDGE_HIGH:
                    edge = "HIGH"
                elif confidence >= config.EDGE_MEDIUM:
                    edge = "MEDIUM"
                else:
                    edge = "LOW"

        # Step 8: Generate reasoning
        reasoning = self._build_reasoning(
            direction, confidence, threshold, regime,
            group_scores, agreement, conflict, vol_ctx,
            filter_result.trend_alignment,
        )

        decision = Decision(
            direction=direction,
            confidence=round(confidence, 4),
            edge=edge,
            threshold=threshold,
            agreement=agreement,
            conflict=conflict,
            regime=regime,
            regime_confidence=regime_result.confidence,
            reasoning=reasoning,
            group_scores=group_scores,
            group_details=group_details,
            raw_score=round(raw_score, 4),
            vol_context=vol_ctx,
        )

        emoji = {"LONG": "🟢", "SHORT": "🔴", "NO_EDGE": "⚪"}
        logger.info(
            f"{emoji.get(direction, '?')} Decision: {direction} | "
            f"Conf: {confidence:.0%} | Edge: {edge} | "
            f"Raw: {raw_score:+.3f} | Threshold: {threshold}"
        )

        return decision

    def _get_weights(self, regime: str, flags: list) -> dict:
        """Get factor weights adjusted for regime and event flags."""
        weights = dict(config.REGIME_WEIGHTS.get(regime, config.REGIME_WEIGHTS["RANGING"]))

        # Apply event flag modifiers
        if "FUNDING_EXTREME" in flags:
            weights["positioning"] = weights.get("positioning", 1.0) * config.FUNDING_EXTREME_POSITIONING_BOOST

        return weights

    def _compute_vol_context(self, features: FeatureStore) -> VolatilityContext:
        """Compute non-directional volatility context."""
        atr_pct = features.atr_percentile

        if atr_pct < 15:
            return VolatilityContext(
                tradeable=False, vol_regime="low",
                confidence_modifier=0.7, size_scale=1.0,
            )
        elif atr_pct > 85:
            return VolatilityContext(
                tradeable=True, vol_regime="high",
                confidence_modifier=0.8, size_scale=0.6,
            )
        elif atr_pct > 70:
            return VolatilityContext(
                tradeable=True, vol_regime="high",
                confidence_modifier=0.9, size_scale=0.8,
            )
        else:
            return VolatilityContext(
                tradeable=True, vol_regime="normal",
                confidence_modifier=1.0, size_scale=1.0,
            )

    def _build_reasoning(
        self, direction, confidence, threshold, regime,
        scores, agreement, conflict, vol_ctx, trend_alignment,
    ) -> str:
        """Tạo lý do bằng tiếng Việt."""
        vn_names = {
            "trend": "Xu hướng", "momentum": "Động lượng",
            "positioning": "Vị thế", "mean_reversion": "Hồi quy TB",
        }
        vn_regime = {
            "TRENDING": "Xu hướng", "RANGING": "Đi ngang",
            "VOLATILE": "Biến động", "QUIET": "Yên tĩnh",
        }
        vol_vn = {"low": "thấp", "normal": "bình thường", "high": "cao"}

        if direction == "NO_EDGE":
            reasons = []
            if confidence < threshold:
                reasons.append(
                    f"Độ tin cậy {confidence:.0%} dưới ngưỡng {threshold} "
                    f"cho chế độ {vn_regime.get(regime, regime)}"
                )
            if conflict:
                conflict_vn = [vn_names.get(c, c) for c in conflict]
                reasons.append(f"Tín hiệu xung đột: {', '.join(conflict_vn)}")
            if trend_alignment in ("bullish", "bearish"):
                align_vn = "tăng" if trend_alignment == "bullish" else "giảm"
                reasons.append(f"Xu hướng 4H {align_vn} chặn hướng vào lệnh")

            return "Chưa có cạnh. " + ". ".join(reasons) + "."
        else:
            dir_vn = "MUA" if direction == "LONG" else "BÁN"
            agree_vn = ", ".join(vn_names.get(a, a) for a in agreement) if agreement else "không"
            conflict_vn = ", ".join(vn_names.get(c, c) for c in conflict) if conflict else "không"
            top_factor = max(scores.items(), key=lambda x: abs(x[1]))
            top_vn = vn_names.get(top_factor[0], top_factor[0])

            return (
                f"Tín hiệu {dir_vn}. "
                f"Dẫn dắt bởi {top_vn} ({top_factor[1]:+.2f}). "
                f"Đồng thuận: {agree_vn}. Xung đột: {conflict_vn}. "
                f"Chế độ TT: {vn_regime.get(regime, regime)}. "
                f"Biến động: {vol_vn.get(vol_ctx.vol_regime, vol_ctx.vol_regime)}."
            )
