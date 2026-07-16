"""
ORM Models — V2.1
4 tables: events, trades, equity_snapshots, research_outputs.
Event sourcing pattern for full pipeline traceability.
"""

import json
from datetime import datetime, timezone

from sqlalchemy import (
    Column, Integer, Text, Float, Boolean, DateTime, Index,
)
from sqlalchemy.orm import DeclarativeBase


class Base(DeclarativeBase):
    pass


class Event(Base):
    """
    Append-only event stream.
    Every pipeline stage emits events grouped by eval_id.
    """
    __tablename__ = "events"

    id = Column(Integer, primary_key=True, autoincrement=True)
    eval_id = Column(Text, nullable=False, index=True)
    timestamp = Column(DateTime, nullable=False, default=lambda: datetime.now(timezone.utc))
    event_type = Column(Text, nullable=False, index=True)
    payload = Column(Text, nullable=False, default="{}")
    experiment = Column(Text, nullable=False, default="default", index=True)

    __table_args__ = (
        Index("idx_events_time", "timestamp"),
        Index("idx_events_eval_type", "eval_id", "event_type"),
    )

    def set_payload(self, data: dict):
        self.payload = json.dumps(data, default=str)

    def get_payload(self) -> dict:
        return json.loads(self.payload) if self.payload else {}


class Trade(Base):
    """Trade lifecycle — real and phantom."""
    __tablename__ = "trades"

    id = Column(Integer, primary_key=True, autoincrement=True)
    eval_id = Column(Text, nullable=False)
    experiment = Column(Text, nullable=False, default="default", index=True)
    timestamp = Column(DateTime, nullable=False, default=lambda: datetime.now(timezone.utc))
    trade_type = Column(Text, nullable=False)        # REAL | PHANTOM
    direction = Column(Text, nullable=False)          # LONG | SHORT

    # Entry
    entry_price = Column(Float, nullable=False)
    position_size = Column(Float, nullable=False)     # BTC
    position_value = Column(Float, nullable=False)    # USDT

    # SL/TP
    initial_sl = Column(Float, nullable=False)
    initial_tp = Column(Float, nullable=False)
    current_sl = Column(Float, nullable=False)
    current_tp = Column(Float, nullable=False)
    atr_at_entry = Column(Float, nullable=False)
    highest_milestone = Column(Integer, default=0)

    # Status
    status = Column(Text, nullable=False, default="OPEN", index=True)

    # Result
    close_price = Column(Float)
    close_timestamp = Column(DateTime)
    pnl = Column(Float)
    pnl_percent = Column(Float)
    holding_seconds = Column(Integer)

    # Context at entry
    equity_at_entry = Column(Float, nullable=False)
    regime_at_entry = Column(Text)
    confidence_at_entry = Column(Float)
    edge_at_entry = Column(Text)

    # Phantom
    skip_reason = Column(Text)

    def calculate_pnl(self, close_price: float):
        """Calculate P/L on close."""
        self.close_price = close_price
        if self.direction == "LONG":
            self.pnl = (close_price - self.entry_price) * self.position_size
        else:
            self.pnl = (self.entry_price - close_price) * self.position_size
        if self.entry_price > 0:
            self.pnl_percent = (self.pnl / (self.entry_price * self.position_size)) * 100
        if self.timestamp:
            now = datetime.now(timezone.utc)
            self.holding_seconds = int((now - self.timestamp).total_seconds())


class EquitySnapshot(Base):
    """Periodic equity tracking."""
    __tablename__ = "equity_snapshots"

    id = Column(Integer, primary_key=True, autoincrement=True)
    timestamp = Column(DateTime, nullable=False, default=lambda: datetime.now(timezone.utc), index=True)
    experiment = Column(Text, nullable=False, default="default")
    equity = Column(Float, nullable=False)
    unrealized = Column(Float, default=0.0)
    total = Column(Float, nullable=False)
    trade_count = Column(Integer, default=0)
    win_count = Column(Integer, default=0)
    loss_count = Column(Integer, default=0)


class ResearchOutput(Base):
    """Cold path research results. Never read by hot path."""
    __tablename__ = "research_outputs"

    id = Column(Integer, primary_key=True, autoincrement=True)
    timestamp = Column(DateTime, nullable=False, default=lambda: datetime.now(timezone.utc))
    output_type = Column(Text, nullable=False, index=True)
    experiment = Column(Text, nullable=False, default="default")
    payload = Column(Text, nullable=False, default="{}")
    acknowledged = Column(Boolean, default=False)

    def set_payload(self, data: dict):
        self.payload = json.dumps(data, default=str)

    def get_payload(self) -> dict:
        return json.loads(self.payload) if self.payload else {}


class TradeJournal(Base):
    """
    In-trade health checks (realtime) + post-trade outcome tracking.
    Logs market state continuously to evaluate decision quality.
    """
    __tablename__ = "trade_journal"

    id = Column(Integer, primary_key=True, autoincrement=True)
    trade_id = Column(Integer, nullable=False, index=True)
    timestamp = Column(DateTime, nullable=False, default=lambda: datetime.now(timezone.utc))
    journal_type = Column(Text, nullable=False, index=True)  # HEALTH_CHECK | POST_TRADE

    # Market state at this moment
    price = Column(Float, nullable=False)
    unrealized_pnl = Column(Float)
    unrealized_pnl_pct = Column(Float)

    # Signal state (from last pipeline evaluation)
    regime = Column(Text)
    direction_signal = Column(Text)      # What pipeline says NOW
    confidence = Column(Float)
    group_scores = Column(Text)          # JSON: {trend: 0.3, ...}

    # Health indicators
    signal_agrees = Column(Boolean)       # Current signal agrees with position?
    factors_supporting = Column(Integer)  # How many factor groups support?
    factors_opposing = Column(Integer)    # How many oppose?

    # Post-trade specific
    distance_from_entry_pct = Column(Float)
    max_favorable = Column(Float)         # Max favorable excursion
    max_adverse = Column(Float)           # Max adverse excursion

    # Grading (post-trade final only)
    entry_grade = Column(Text)            # A/B/C/D/F
    exit_grade = Column(Text)
    decision_grade = Column(Text)         # EXCELLENT/GOOD/AVERAGE/POOR

    __table_args__ = (
        Index("idx_journal_trade", "trade_id", "journal_type"),
    )

    def set_group_scores(self, data: dict):
        self.group_scores = json.dumps(data, default=str)

    def get_group_scores(self) -> dict:
        return json.loads(self.group_scores) if self.group_scores else {}

