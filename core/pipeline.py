"""
Decision Pipeline — V2.1
Coordinates the 10-stage pipeline: Data → Feature → Regime → Filter →
Factor → Decision → Risk → Execution → Log → Research.
"""

import logging
import uuid
from datetime import datetime, timezone
from dataclasses import dataclass, field
from typing import Optional

import config
from core.database import get_session
from core.models import Event
from data.features import FeatureStore, FeatureComputer
from strategy.regime import RegimeDetector, RegimeResult
from strategy.filters import StructuralFilters, FilterResult
from strategy.decision import DecisionEngine, Decision
from risk.engine import RiskEngine, TradeSetup

logger = logging.getLogger(__name__)


@dataclass
class PipelineResult:
    """Complete output from one pipeline run."""
    eval_id: str
    timestamp: datetime
    features: Optional[FeatureStore] = None
    regime: Optional[RegimeResult] = None
    filters: Optional[FilterResult] = None
    decision: Optional[Decision] = None
    trade_setup: Optional[TradeSetup] = None
    skipped: bool = False
    skip_reason: str = ""
    experiment: str = "default"


class Pipeline:
    """
    Runs the full decision pipeline and emits events.
    Stateless — each run produces a PipelineResult.
    """

    def __init__(
        self,
        feature_computer: FeatureComputer,
        risk_engine: RiskEngine,
    ):
        self.feature_computer = feature_computer
        self.regime_detector = RegimeDetector()
        self.filters = StructuralFilters()
        self.decision_engine = DecisionEngine()
        self.risk_engine = risk_engine

    def run(self, experiment: str = "default") -> PipelineResult:
        """
        Execute full pipeline.

        Returns:
            PipelineResult with all intermediate results
        """
        eval_id = str(uuid.uuid4())[:8]
        now = datetime.now(timezone.utc)

        logger.info(f"\n{'='*55}")
        logger.info(f"Pipeline [{eval_id}] — {now.strftime('%Y-%m-%d %H:%M UTC')}")
        logger.info(f"{'='*55}")

        result = PipelineResult(eval_id=eval_id, timestamp=now, experiment=experiment)

        # ── Stage ②: Features ──
        try:
            features = self.feature_computer.compute()
            result.features = features
            self._emit(eval_id, "FEATURES_COMPUTED", features.to_dict(), experiment)
        except Exception as e:
            logger.error(f"Feature computation failed: {e}", exc_info=True)
            result.skipped = True
            result.skip_reason = f"FEATURE_ERROR: {e}"
            self._emit(eval_id, "PIPELINE_ERROR", {"stage": "features", "error": str(e)}, experiment)
            return result

        # ── Stage ③: Regime ──
        regime = self.regime_detector.detect(features)
        result.regime = regime
        self._emit(eval_id, "REGIME_DETECTED", {
            "regime": regime.regime,
            "confidence": regime.confidence,
            "flags": regime.flags,
            "skip": regime.skip,
            **regime.details,
        }, experiment)

        if regime.skip:
            result.skipped = True
            result.skip_reason = f"REGIME_SKIP: {regime.regime}"
            logger.info(f"Pipeline skipped: regime {regime.regime}")
            self._emit(eval_id, "PIPELINE_SKIPPED", {"reason": result.skip_reason}, experiment)
            return result

        # ── Stage ④: Filters ──
        filter_result = self.filters.check_all(features, experiment)
        result.filters = filter_result
        self._emit(eval_id, "FILTERS_CHECKED", {
            "passed": filter_result.passed,
            "failed_filter": filter_result.failed_filter,
            "failed_reason": filter_result.failed_reason,
            "trend_alignment": filter_result.trend_alignment,
            "trend_dampen": filter_result.trend_dampen,
        }, experiment)

        if not filter_result.passed:
            result.skipped = True
            result.skip_reason = f"FILTER_FAIL: {filter_result.failed_filter}"
            logger.info(f"Pipeline filtered: {filter_result.failed_reason}")
            self._emit(eval_id, "PIPELINE_SKIPPED", {"reason": result.skip_reason}, experiment)
            return result

        # ── Stages ⑤+⑥: Factor Engine + Decision ──
        decision = self.decision_engine.decide(features, regime, filter_result)
        result.decision = decision
        self._emit(eval_id, "DECISION_MADE", decision.to_dict(), experiment)

        # ── Stage ⑦: Risk ──
        if decision.direction != "NO_EDGE":
            trade_setup = self.risk_engine.evaluate(
                decision, features.close_1h, features.atr_1h,
            )
            result.trade_setup = trade_setup
            self._emit(eval_id, "RISK_EVALUATED", {
                "direction": trade_setup.direction,
                "entry_price": trade_setup.entry_price,
                "position_size": trade_setup.position_size,
                "sl": trade_setup.sl_price,
                "tp": trade_setup.tp_price,
                "risk_amount": trade_setup.risk_amount,
                "size_scale": trade_setup.size_scale,
                "effective_leverage": trade_setup.effective_leverage,
                "edge": trade_setup.edge,
                "regime": trade_setup.regime,
                "rejected": trade_setup.rejected,
                "reject_reason": trade_setup.reject_reason,
            }, experiment)

            if trade_setup.rejected:
                result.skipped = True
                result.skip_reason = f"RISK_REJECT: {trade_setup.reject_reason}"
                logger.info(f"Risk rejected: {trade_setup.reject_reason}")

        return result

    def _emit(self, eval_id: str, event_type: str, payload: dict, experiment: str):
        """Emit event to event store."""
        with get_session() as session:
            event = Event(
                eval_id=eval_id,
                event_type=event_type,
                experiment=experiment,
            )
            event.set_payload(payload)
            session.add(event)
