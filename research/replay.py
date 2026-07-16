"""
Replay Engine — Debug any past evaluation.
Reconstructs FeatureStore from logged events and re-runs pipeline.
"""

import logging
from typing import Optional

from core.database import get_session
from core.models import Event
from data.features import FeatureStore
from strategy.regime import RegimeDetector, RegimeResult
from strategy.filters import StructuralFilters, FilterResult
from strategy.decision import DecisionEngine, Decision

logger = logging.getLogger(__name__)


class ReplayEngine:
    """
    Replay a past evaluation for debugging.
    Reconstructs features from events and re-runs decision pipeline.
    """

    def __init__(self):
        self.regime_detector = RegimeDetector()
        self.filters = StructuralFilters()
        self.decision_engine = DecisionEngine()

    def replay(self, eval_id: str) -> dict:
        """
        Replay evaluation by eval_id.

        Returns:
            Dict with original vs replayed results for comparison.
        """
        with get_session() as session:
            events = session.query(Event).filter(
                Event.eval_id == eval_id,
            ).order_by(Event.timestamp).all()

            if not events:
                logger.warning(f"No events found for eval_id: {eval_id}")
                return {"error": f"eval_id {eval_id} not found"}

            event_map = {}
            for e in events:
                event_map[e.event_type] = e.get_payload()

        # Reconstruct FeatureStore from logged features
        features_data = event_map.get("FEATURES_COMPUTED")
        if not features_data:
            return {"error": "No FEATURES_COMPUTED event"}

        features = FeatureStore(**{
            k: v for k, v in features_data.items()
            if k in FeatureStore.__dataclass_fields__
        })

        # Re-run pipeline stages
        replay_regime = self.regime_detector.detect(features)
        replay_filters = self.filters.check_all(features)

        replay_decision = None
        if not replay_regime.skip and replay_filters.passed:
            replay_decision = self.decision_engine.decide(
                features, replay_regime, replay_filters,
            )

        # Build comparison
        original_regime = event_map.get("REGIME_DETECTED", {})
        original_decision = event_map.get("DECISION_MADE", {})

        result = {
            "eval_id": eval_id,
            "regime": {
                "original": original_regime.get("regime"),
                "replayed": replay_regime.regime,
                "match": original_regime.get("regime") == replay_regime.regime,
            },
            "decision": {
                "original_direction": original_decision.get("direction"),
                "replayed_direction": replay_decision.direction if replay_decision else "SKIPPED",
                "original_confidence": original_decision.get("confidence"),
                "replayed_confidence": replay_decision.confidence if replay_decision else None,
                "match": (
                    original_decision.get("direction") ==
                    (replay_decision.direction if replay_decision else "SKIPPED")
                ),
            },
        }

        match_status = "✅ MATCH" if result["regime"]["match"] and result["decision"]["match"] else "❌ MISMATCH"
        logger.info(f"Replay [{eval_id}]: {match_status}")

        return result

    def list_recent_evals(self, limit: int = 20) -> list:
        """List recent eval_ids for replay."""
        with get_session() as session:
            events = session.query(Event.eval_id, Event.timestamp).filter(
                Event.event_type == "FEATURES_COMPUTED",
            ).order_by(Event.timestamp.desc()).limit(limit).all()

            return [
                {"eval_id": e.eval_id, "timestamp": str(e.timestamp)}
                for e in events
            ]
