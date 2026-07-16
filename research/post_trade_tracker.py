"""
Post-Trade Tracker — Track price after close to grade decisions.
Monitors for configurable hours, computes MFE/MAE, assigns grades.
"""

import logging
from datetime import datetime, timezone, timedelta
from dataclasses import dataclass, field
from typing import Optional

from core.database import get_session
from core.models import Trade, TradeJournal

logger = logging.getLogger(__name__)


# ── Config ──
POST_TRADE_TRACKING_HOURS = 6
POST_TRADE_LOG_INTERVAL_SECONDS = 300   # Log to DB every 5 min (not every tick)


@dataclass
class TrackedTrade:
    """State for a trade being tracked post-close."""
    trade_id: int
    direction: str
    entry_price: float
    close_price: float
    atr: float
    close_time: datetime
    tracking_end: datetime
    max_favorable: float = 0.0     # Best price after close (in our favor)
    max_adverse: float = 0.0       # Worst price after close (against us)
    last_log_time: datetime = field(default_factory=lambda: datetime.min.replace(tzinfo=timezone.utc))
    price_history: list = field(default_factory=list)


class PostTradeTracker:
    """
    Track price movement after trade closes.
    Called from position monitor or evaluation cycle.
    Grades entry/exit quality after tracking period ends.
    """

    def __init__(self):
        self._tracked: list[TrackedTrade] = []

    @property
    def has_tracked_trades(self) -> bool:
        return len(self._tracked) > 0

    def start_tracking(self, trade: Trade):
        """Start tracking a freshly closed trade."""
        close_time = trade.close_timestamp or datetime.now(timezone.utc)
        tracked = TrackedTrade(
            trade_id=trade.id,
            direction=trade.direction,
            entry_price=trade.entry_price,
            close_price=trade.close_price or trade.entry_price,
            atr=trade.atr_at_entry,
            close_time=close_time,
            tracking_end=close_time + timedelta(hours=POST_TRADE_TRACKING_HOURS),
        )
        self._tracked.append(tracked)
        logger.info(
            f"📋 Post-trade tracking started: trade #{trade.id} "
            f"{trade.direction} | Close: ${trade.close_price:.2f} | "
            f"Track until: {tracked.tracking_end.strftime('%H:%M UTC')}"
        )

    def on_price_update(self, price: float):
        """Called on each price update. Update MFE/MAE and periodically log."""
        now = datetime.now(timezone.utc)
        completed = []

        for tracked in self._tracked:
            # Check if tracking period ended
            if now >= tracked.tracking_end:
                self._finalize(tracked, price)
                completed.append(tracked)
                continue

            # Update MFE/MAE
            if tracked.direction == "LONG":
                favorable = price - tracked.close_price
                adverse = tracked.close_price - price
            else:
                favorable = tracked.close_price - price
                adverse = price - tracked.close_price

            tracked.max_favorable = max(tracked.max_favorable, favorable)
            tracked.max_adverse = max(tracked.max_adverse, adverse)
            tracked.price_history.append((now, price))

            # Periodic DB logging (every 5 min, not every tick)
            elapsed = (now - tracked.last_log_time).total_seconds()
            if elapsed >= POST_TRADE_LOG_INTERVAL_SECONDS:
                self._log_checkpoint(tracked, price, now)
                tracked.last_log_time = now

        # Remove completed
        for t in completed:
            self._tracked.remove(t)

    def _log_checkpoint(self, tracked: TrackedTrade, price: float, now: datetime):
        """Log a post-trade checkpoint to DB."""
        if tracked.direction == "LONG":
            distance_pct = (price - tracked.entry_price) / tracked.entry_price * 100
        else:
            distance_pct = (tracked.entry_price - price) / tracked.entry_price * 100

        with get_session() as session:
            entry = TradeJournal(
                trade_id=tracked.trade_id,
                timestamp=now,
                journal_type="POST_TRADE",
                price=price,
                distance_from_entry_pct=round(distance_pct, 4),
                max_favorable=round(tracked.max_favorable, 2),
                max_adverse=round(tracked.max_adverse, 2),
            )
            session.add(entry)

    def _finalize(self, tracked: TrackedTrade, final_price: float):
        """Tracking period ended. Grade the trade."""
        entry_grade = self._grade_entry(tracked)
        exit_grade = self._grade_exit(tracked, final_price)
        decision_grade = self._combined_grade(entry_grade, exit_grade)

        # Save final grading entry
        now = datetime.now(timezone.utc)
        if tracked.direction == "LONG":
            distance_pct = (final_price - tracked.entry_price) / tracked.entry_price * 100
        else:
            distance_pct = (tracked.entry_price - final_price) / tracked.entry_price * 100

        with get_session() as session:
            entry = TradeJournal(
                trade_id=tracked.trade_id,
                timestamp=now,
                journal_type="POST_TRADE",
                price=final_price,
                distance_from_entry_pct=round(distance_pct, 4),
                max_favorable=round(tracked.max_favorable, 2),
                max_adverse=round(tracked.max_adverse, 2),
                entry_grade=entry_grade,
                exit_grade=exit_grade,
                decision_grade=decision_grade,
            )
            session.add(entry)

        logger.info(
            f"📋 Post-trade GRADED: trade #{tracked.trade_id} | "
            f"Entry: {entry_grade} | Exit: {exit_grade} | "
            f"Decision: {decision_grade} | "
            f"MFE: ${tracked.max_favorable:.2f} | MAE: ${tracked.max_adverse:.2f}"
        )

    def _grade_entry(self, tracked: TrackedTrade) -> str:
        """
        Grade entry quality by how much price moved in our direction
        after entry (measured from close_price vs max_favorable from entry).

        Uses ATR as benchmark:
          A: > 2 ATR favorable from entry
          B: > 1 ATR
          C: > 0.5 ATR
          D: > 0 (barely moved)
          F: immediate reversal (max_adverse > max_favorable from entry)
        """
        atr = tracked.atr if tracked.atr > 0 else 1

        # Compute total favorable move from ENTRY (not close)
        if tracked.direction == "LONG":
            # For long: how high did price go after entry?
            # max favorable from entry = close_price - entry + max_favorable_after_close
            total_favorable = (tracked.close_price - tracked.entry_price) + tracked.max_favorable
        else:
            total_favorable = (tracked.entry_price - tracked.close_price) + tracked.max_favorable

        favorable_atrs = total_favorable / atr

        if favorable_atrs >= 2.0:
            return "A"
        elif favorable_atrs >= 1.0:
            return "B"
        elif favorable_atrs >= 0.5:
            return "C"
        elif favorable_atrs >= 0:
            return "D"
        else:
            return "F"

    def _grade_exit(self, tracked: TrackedTrade, final_price: float) -> str:
        """
        Grade exit quality by whether we captured the move well.

        A: Price reversed after we closed (good exit — we got out near the top/bottom)
        B: Price continued slightly but mostly done
        C: Price continued moderately
        D: Price continued significantly in our direction (left money on table)
        F: Price continued > 2 ATR in our direction (very premature exit)
        """
        atr = tracked.atr if tracked.atr > 0 else 1

        # How much did price continue in our direction AFTER close?
        continuation_atrs = tracked.max_favorable / atr

        if continuation_atrs <= 0.3:
            return "A"   # Price didn't go much further — great exit
        elif continuation_atrs <= 0.7:
            return "B"
        elif continuation_atrs <= 1.0:
            return "C"
        elif continuation_atrs <= 2.0:
            return "D"
        else:
            return "F"   # Left a lot of money on the table

    def _combined_grade(self, entry: str, exit: str) -> str:
        """Combine entry + exit grades into overall decision grade."""
        grade_map = {"A": 4, "B": 3, "C": 2, "D": 1, "F": 0}
        avg = (grade_map.get(entry, 0) + grade_map.get(exit, 0)) / 2

        if avg >= 3.5:
            return "EXCELLENT"
        elif avg >= 2.5:
            return "GOOD"
        elif avg >= 1.5:
            return "AVERAGE"
        else:
            return "POOR"

    def get_recent_grades(self, limit: int = 10) -> list[dict]:
        """Get recent post-trade grades for reporting."""
        with get_session() as session:
            finals = session.query(TradeJournal).filter(
                TradeJournal.journal_type == "POST_TRADE",
                TradeJournal.decision_grade.isnot(None),
            ).order_by(TradeJournal.timestamp.desc()).limit(limit).all()

            results = []
            for j in finals:
                trade = session.query(Trade).get(j.trade_id)
                results.append({
                    "trade_id": j.trade_id,
                    "direction": trade.direction if trade else "?",
                    "entry_price": trade.entry_price if trade else 0,
                    "close_price": trade.close_price if trade else 0,
                    "pnl": trade.pnl if trade else 0,
                    "entry_grade": j.entry_grade,
                    "exit_grade": j.exit_grade,
                    "decision_grade": j.decision_grade,
                    "max_favorable": j.max_favorable,
                    "max_adverse": j.max_adverse,
                    "timestamp": j.timestamp,
                })
            return results
