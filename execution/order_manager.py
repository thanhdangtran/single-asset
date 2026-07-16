"""
Order Manager — Trade lifecycle for real and phantom trades.
"""

import logging
from datetime import datetime, timezone
from typing import Optional

import config
from core.database import get_session
from core.models import Trade, EquitySnapshot, Event
from risk.engine import RiskEngine, TradeSetup, MilestoneUpdate
from execution.binance_client import BinanceExecutor

logger = logging.getLogger(__name__)


class OrderManager:
    """Manages trade lifecycle: open, monitor, close."""

    def __init__(
        self, risk_engine: RiskEngine,
        executor: BinanceExecutor = None,
        is_paper: bool = True,
    ):
        self.risk = risk_engine
        self.executor = executor
        self.is_paper = is_paper
        self._active_trade: Optional[Trade] = None
        self._load_active_trade()

    def _load_active_trade(self):
        with get_session() as session:
            trade = session.query(Trade).filter(
                Trade.status == "OPEN"
            ).order_by(Trade.timestamp.desc()).first()
            if trade:
                session.expunge(trade)
                self._active_trade = trade
                logger.info(f"Loaded active: {trade.trade_type} {trade.direction} @ {trade.entry_price}")

    @property
    def has_active_trade(self) -> bool:
        return self._active_trade is not None

    @property
    def active_trade(self) -> Optional[Trade]:
        return self._active_trade

    def open_trade(
        self, setup: TradeSetup, eval_id: str,
        regime: str = "", confidence: float = 0.0, edge: str = "",
        trade_type: str = "REAL", skip_reason: str = None,
        experiment: str = "default",
    ) -> Trade:
        """Open a new trade."""
        trade = Trade(
            eval_id=eval_id,
            experiment=experiment,
            trade_type=trade_type,
            direction=setup.direction,
            entry_price=setup.entry_price,
            position_size=setup.position_size,
            position_value=setup.position_value,
            initial_sl=setup.sl_price,
            initial_tp=setup.tp_price,
            current_sl=setup.sl_price,
            current_tp=setup.tp_price,
            atr_at_entry=setup.atr,
            equity_at_entry=self.risk.equity,
            regime_at_entry=regime,
            confidence_at_entry=confidence,
            edge_at_entry=edge,
            skip_reason=skip_reason,
        )

        with get_session() as session:
            session.add(trade)
            session.flush()
            session.expunge(trade)

        self._active_trade = trade

        # Place real orders
        if trade_type == "REAL" and not self.is_paper and self.executor:
            # Set leverage dynamically before each trade
            lev = max(1, int(setup.effective_leverage))
            self.executor.set_leverage(lev)
            self.executor.place_market_order(setup.direction, setup.position_size)
            self.executor.place_stop_loss(setup.direction, setup.position_size, setup.sl_price)
            self.executor.place_take_profit(setup.direction, setup.position_size, setup.tp_price)

        emoji = "📝" if trade_type == "PHANTOM" else "🟢"
        logger.info(
            f"{emoji} Trade opened: {trade_type} {setup.direction} @ {setup.entry_price:.2f} | "
            f"Leverage: {setup.effective_leverage:.1f}x | Edge: {setup.edge} | "
            f"SL: {setup.sl_price:.2f} | TP: {setup.tp_price:.2f}"
        )
        return trade

    def check_and_update_milestones(self, current_price: float) -> Optional[MilestoneUpdate]:
        if not self._active_trade:
            return None

        t = self._active_trade
        update = self.risk.check_milestone(
            current_price, t.entry_price, t.direction,
            t.atr_at_entry, t.highest_milestone,
        )

        if update.changed:
            with get_session() as session:
                db_trade = session.query(Trade).get(t.id)
                if db_trade:
                    db_trade.highest_milestone = update.milestone_reached
                    db_trade.current_sl = update.new_sl
                    db_trade.current_tp = update.new_tp

            t.highest_milestone = update.milestone_reached
            t.current_sl = update.new_sl
            t.current_tp = update.new_tp

            if t.trade_type == "REAL" and not self.is_paper and self.executor:
                self.executor.update_sl_tp(
                    t.direction, t.position_size, update.new_sl, update.new_tp,
                )

        return update

    def check_sl_tp_hit(self, current_price: float) -> Optional[str]:
        if not self._active_trade:
            return None

        t = self._active_trade
        hit = self.risk.check_sl_tp_hit(
            current_price, t.current_sl, t.current_tp, t.direction,
        )

        if hit:
            status = f"CLOSED_{hit}"
            self.close_trade(current_price, status)
            return status
        return None

    def close_trade(self, close_price: float, status: str) -> Optional[Trade]:
        if not self._active_trade:
            return None

        trade = self._active_trade
        trade.calculate_pnl(close_price)
        trade.status = status
        trade.close_timestamp = datetime.now(timezone.utc)

        with get_session() as session:
            db_trade = session.query(Trade).get(trade.id)
            if db_trade:
                db_trade.close_price = trade.close_price
                db_trade.close_timestamp = trade.close_timestamp
                db_trade.pnl = trade.pnl
                db_trade.pnl_percent = trade.pnl_percent
                db_trade.holding_seconds = trade.holding_seconds
                db_trade.status = status
                db_trade.highest_milestone = trade.highest_milestone
                db_trade.current_sl = trade.current_sl
                db_trade.current_tp = trade.current_tp

        if trade.trade_type == "REAL" and trade.pnl is not None:
            self.risk.update_equity(trade.pnl)

        if trade.trade_type == "REAL" and not self.is_paper and self.executor:
            if status in ("CLOSED_REVERSAL", "CLOSED_TREND_REVERSAL", "CLOSED_REGIME_DANGER"):
                self.executor.close_position(trade.direction, trade.position_size)

        self._save_equity_snapshot(trade.experiment)

        emoji = "🟢" if (trade.pnl and trade.pnl > 0) else "🔴"
        logger.info(
            f"{emoji} Closed: {status} | {trade.direction} "
            f"Entry: {trade.entry_price:.2f} → {close_price:.2f} | "
            f"P/L: ${trade.pnl:+.2f} ({trade.pnl_percent:+.1f}%) | "
            f"Milestone: {trade.highest_milestone}"
        )

        closed = trade
        self._active_trade = None
        return closed

    def _save_equity_snapshot(self, experiment: str):
        with get_session() as session:
            trades = session.query(Trade).filter(
                Trade.experiment == experiment,
                Trade.status != "OPEN",
                Trade.trade_type == "REAL",
            ).all()

            wins = sum(1 for t in trades if t.pnl and t.pnl > 0)
            losses = sum(1 for t in trades if t.pnl and t.pnl <= 0)

            snap = EquitySnapshot(
                experiment=experiment,
                equity=self.risk.equity,
                unrealized=0.0,
                total=self.risk.equity,
                trade_count=len(trades),
                win_count=wins,
                loss_count=losses,
            )
            session.add(snap)

    def get_trade_stats(self, experiment: str = "default") -> dict:
        with get_session() as session:
            closed = session.query(Trade).filter(
                Trade.experiment == experiment,
                Trade.status != "OPEN",
            ).all()

            def calc(trades):
                if not trades:
                    return {"count": 0, "wins": 0, "losses": 0, "win_rate": 0,
                            "total_pnl": 0, "avg_pnl": 0}
                w = [t for t in trades if t.pnl and t.pnl > 0]
                total_pnl = sum(t.pnl or 0 for t in trades)
                return {
                    "count": len(trades), "wins": len(w),
                    "losses": len(trades) - len(w),
                    "win_rate": round(len(w) / len(trades) * 100, 1),
                    "total_pnl": round(total_pnl, 2),
                    "avg_pnl": round(total_pnl / len(trades), 2),
                }

            real = [t for t in closed if t.trade_type == "REAL"]
            phantom = [t for t in closed if t.trade_type == "PHANTOM"]
            return {
                "real": calc(real),
                "phantom": calc(phantom),
                "equity": self.risk.equity,
            }
