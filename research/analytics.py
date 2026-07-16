"""
Factor & Regime Analytics — Cold Path.
Reads events + trades. Writes to research_outputs only.
"""

import logging
from datetime import datetime, timezone

from core.database import get_session
from core.models import Event, Trade, ResearchOutput

logger = logging.getLogger(__name__)


class FactorAnalytics:
    """Compute factor performance from trade history."""

    def compute(self, experiment: str = "default") -> dict:
        """
        Compute analytics per factor group.
        Returns dict: group_name → metrics.
        """
        with get_session() as session:
            closed = session.query(Trade).filter(
                Trade.experiment == experiment,
                Trade.status != "OPEN",
            ).order_by(Trade.timestamp).all()

            if len(closed) < 5:
                logger.info("Not enough trades for analytics")
                return {}

            # Get decision events for these trades
            trade_decisions = {}
            for trade in closed:
                decision_event = session.query(Event).filter(
                    Event.eval_id == trade.eval_id,
                    Event.event_type == "DECISION_MADE",
                ).first()
                if decision_event:
                    trade_decisions[trade.id] = decision_event.get_payload()

        # Compute per-group metrics
        groups = ["trend", "momentum", "positioning", "mean_reversion"]
        results = {}

        for group in groups:
            wins = 0
            losses = 0
            gross_profit = 0.0
            gross_loss = 0.0
            contributions = []

            for trade in closed:
                decision = trade_decisions.get(trade.id, {})
                scores = decision.get("group_scores", {})
                group_score = scores.get(group, 0)
                pnl = trade.pnl or 0

                # Factor agreed with direction → count it
                if trade.direction == "LONG" and group_score > 0.15:
                    agreed = True
                elif trade.direction == "SHORT" and group_score < -0.15:
                    agreed = True
                else:
                    agreed = False

                if agreed:
                    if pnl > 0:
                        wins += 1
                        gross_profit += pnl
                    else:
                        losses += 1
                        gross_loss += abs(pnl)

                    contributions.append(group_score * pnl)

            total = wins + losses
            results[group] = {
                "win_rate": round(wins / total * 100, 1) if total > 0 else 0,
                "expectancy": round(
                    (gross_profit / wins if wins > 0 else 0) * (wins / total if total > 0 else 0)
                    - (gross_loss / losses if losses > 0 else 0) * (losses / total if total > 0 else 0),
                    4,
                ),
                "profit_factor": round(gross_profit / gross_loss, 2) if gross_loss > 0 else 999,
                "contribution": round(sum(contributions), 4) if contributions else 0,
                "frequency": total,
            }

        # Save to research_outputs
        with get_session() as session:
            output = ResearchOutput(
                output_type="factor_analytics",
                experiment=experiment,
            )
            output.set_payload(results)
            session.add(output)

        logger.info(f"Factor analytics computed for {len(closed)} trades")
        return results


class RegimeAnalytics:
    """P/L breakdown by regime."""

    def compute(self, experiment: str = "default") -> dict:
        with get_session() as session:
            trades = session.query(Trade).filter(
                Trade.experiment == experiment,
                Trade.status != "OPEN",
                Trade.regime_at_entry.isnot(None),
            ).all()

            regime_stats = {}
            for t in trades:
                regime = t.regime_at_entry or "UNKNOWN"
                if regime not in regime_stats:
                    regime_stats[regime] = {"count": 0, "pnl": 0, "wins": 0}
                regime_stats[regime]["count"] += 1
                regime_stats[regime]["pnl"] += t.pnl or 0
                if t.pnl and t.pnl > 0:
                    regime_stats[regime]["wins"] += 1

            for regime in regime_stats:
                s = regime_stats[regime]
                s["win_rate"] = round(s["wins"] / s["count"] * 100, 1) if s["count"] > 0 else 0
                s["pnl"] = round(s["pnl"], 2)

            output = ResearchOutput(
                output_type="regime_analytics",
                experiment=experiment,
            )
            output.set_payload(regime_stats)
            session.add(output)

        return regime_stats
