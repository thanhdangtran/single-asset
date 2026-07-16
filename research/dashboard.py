"""
Dashboard — Chart generation for Telegram.
Renders charts via matplotlib, returns bytes for Telegram send_photo.
"""

import io
import logging
from datetime import datetime, timezone, timedelta

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import matplotlib.dates as mdates

from core.database import get_session
from core.models import Trade, EquitySnapshot, Event

logger = logging.getLogger(__name__)

# Global style
plt.style.use("dark_background")
COLORS = {
    "profit": "#00C853",
    "loss": "#FF1744",
    "line": "#2196F3",
    "fill": "#1565C0",
    "grid": "#424242",
    "text": "#ECEFF1",
}


def _save_fig(fig) -> bytes:
    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=120, bbox_inches="tight", facecolor="#1E1E1E")
    buf.seek(0)
    plt.close(fig)
    return buf.read()


def equity_curve(experiment: str = "default") -> bytes:
    """Generate equity curve chart."""
    with get_session() as session:
        snaps = session.query(EquitySnapshot).filter(
            EquitySnapshot.experiment == experiment,
        ).order_by(EquitySnapshot.timestamp).all()

    if len(snaps) < 2:
        raise ValueError("Not enough data")

    times = [s.timestamp for s in snaps]
    equities = [s.total for s in snaps]

    fig, ax = plt.subplots(figsize=(10, 5))
    ax.plot(times, equities, color=COLORS["line"], lw=2)
    ax.fill_between(times, equities, alpha=0.15, color=COLORS["fill"])
    ax.axhline(y=50.0, color="gray", ls="--", alpha=0.5, label="Initial $50")
    ax.set_title("Equity Curve", color=COLORS["text"], fontsize=14)
    ax.set_ylabel("USDT", color=COLORS["text"])
    ax.grid(True, alpha=0.2, color=COLORS["grid"])
    ax.legend()
    fig.autofmt_xdate()

    return _save_fig(fig)


def drawdown_chart(experiment: str = "default") -> bytes:
    """Generate drawdown chart."""
    with get_session() as session:
        snaps = session.query(EquitySnapshot).filter(
            EquitySnapshot.experiment == experiment,
        ).order_by(EquitySnapshot.timestamp).all()

    if len(snaps) < 2:
        raise ValueError("Not enough data")

    times = [s.timestamp for s in snaps]
    equities = [s.total for s in snaps]

    peak = equities[0]
    dd = []
    for e in equities:
        peak = max(peak, e)
        dd.append((e - peak) / peak * 100 if peak > 0 else 0)

    fig, ax = plt.subplots(figsize=(10, 5))
    ax.fill_between(times, dd, alpha=0.4, color=COLORS["loss"])
    ax.plot(times, dd, color=COLORS["loss"], lw=1.5)
    ax.axhline(y=0, color="gray", ls="-", alpha=0.3)
    ax.set_title("Drawdown", color=COLORS["text"], fontsize=14)
    ax.set_ylabel("%", color=COLORS["text"])
    ax.grid(True, alpha=0.2, color=COLORS["grid"])
    fig.autofmt_xdate()

    return _save_fig(fig)


def trade_pnl_distribution(experiment: str = "default") -> bytes:
    """P/L distribution histogram."""
    with get_session() as session:
        trades = session.query(Trade).filter(
            Trade.experiment == experiment,
            Trade.status != "OPEN",
            Trade.pnl.isnot(None),
        ).all()

    if not trades:
        raise ValueError("No trades")

    pnls = [t.pnl for t in trades]
    colors = [COLORS["profit"] if p > 0 else COLORS["loss"] for p in pnls]

    fig, ax = plt.subplots(figsize=(10, 5))
    ax.bar(range(len(pnls)), pnls, color=colors, alpha=0.8)
    ax.axhline(y=0, color="white", alpha=0.3)
    ax.set_title("Trade P/L Distribution", color=COLORS["text"], fontsize=14)
    ax.set_ylabel("USDT", color=COLORS["text"])
    ax.set_xlabel("Trade #", color=COLORS["text"])
    ax.grid(True, alpha=0.2, color=COLORS["grid"])

    return _save_fig(fig)


def factor_performance_chart(analytics: dict) -> bytes:
    """Factor performance comparison."""
    groups = list(analytics.keys())
    if not groups:
        raise ValueError("No analytics data")

    win_rates = [analytics[g].get("win_rate", 0) for g in groups]
    profit_factors = [min(analytics[g].get("profit_factor", 0), 5) for g in groups]

    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(12, 5))

    bars1 = ax1.barh(groups, win_rates, color=COLORS["line"], alpha=0.8)
    ax1.axvline(x=50, color="gray", ls="--", alpha=0.5)
    ax1.set_title("Win Rate %", color=COLORS["text"])
    ax1.set_xlim(0, 100)

    bars2 = ax2.barh(groups, profit_factors, color=COLORS["profit"], alpha=0.8)
    ax2.axvline(x=1, color="gray", ls="--", alpha=0.5)
    ax2.set_title("Profit Factor", color=COLORS["text"])

    for ax in (ax1, ax2):
        ax.grid(True, alpha=0.2, color=COLORS["grid"])

    plt.tight_layout()
    return _save_fig(fig)
