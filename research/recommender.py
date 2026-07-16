"""
Weight Recommender — Statistical, no ML.
Reads factor analytics. Writes recommendations to research_outputs.
"""

import logging

import config
from core.database import get_session
from core.models import Trade, ResearchOutput

logger = logging.getLogger(__name__)


class WeightRecommender:
    """
    Recommends factor weight adjustments based on accumulated statistics.
    No ML. Pure descriptive statistics.
    """

    def recommend(self, experiment: str = "default") -> dict:
        """
        Generate weight recommendations.
        Requires MIN_TRADES_FOR_RECOMMENDATION closed trades.
        """
        with get_session() as session:
            trade_count = session.query(Trade).filter(
                Trade.experiment == experiment,
                Trade.status != "OPEN",
            ).count()

            if trade_count < config.MIN_TRADES_FOR_RECOMMENDATION:
                logger.info(
                    f"Not enough trades for recommendation: {trade_count} "
                    f"/ {config.MIN_TRADES_FOR_RECOMMENDATION}"
                )
                return {}

            # Get latest analytics
            analytics_output = session.query(ResearchOutput).filter(
                ResearchOutput.output_type == "factor_analytics",
                ResearchOutput.experiment == experiment,
            ).order_by(ResearchOutput.timestamp.desc()).first()

            if not analytics_output:
                logger.info("No analytics data — run analytics first")
                return {}

            analytics = analytics_output.get_payload()

        # Compute recommendations
        recommendations = {}
        current_weights = config.REGIME_WEIGHTS.get("TRENDING", {})

        # Normalize metrics across groups for ranking
        groups = list(analytics.keys())
        if not groups:
            return {}

        metrics = {g: analytics[g] for g in groups}

        # Rank score per group
        for group in groups:
            m = metrics[group]
            wr = m.get("win_rate", 50) / 100
            exp = m.get("expectancy", 0)
            pf = min(m.get("profit_factor", 1), 5)  # Cap at 5

            # Composite rank: weighted average of normalized metrics
            rank_score = 0.4 * wr + 0.3 * min(max(pf / 3, 0), 1) + 0.3 * min(max((exp + 1) / 2, 0), 1)

            current = current_weights.get(group, 1.0)
            recommended = current * (0.7 + 0.6 * rank_score)
            recommended = max(0.2, min(2.5, recommended))

            recommendations[group] = {
                "current": round(current, 2),
                "recommended": round(recommended, 2),
                "rank_score": round(rank_score, 3),
                "win_rate": m.get("win_rate", 0),
                "profit_factor": m.get("profit_factor", 0),
                "expectancy": m.get("expectancy", 0),
            }

        # Save to research_outputs
        with get_session() as session:
            output = ResearchOutput(
                output_type="weight_recommendation",
                experiment=experiment,
            )
            output.set_payload(recommendations)
            session.add(output)

        logger.info(f"Weight recommendations generated from {trade_count} trades")
        return recommendations
