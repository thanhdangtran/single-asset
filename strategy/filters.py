"""
Structural Filters — V2.1 Layer ④
Binary pass/fail gates. All must pass before factor scoring.
"""

import logging
from dataclasses import dataclass, field
from datetime import datetime, timezone, timedelta

import config
from core.database import get_session
from core.models import Trade
from data.features import FeatureStore

logger = logging.getLogger(__name__)


@dataclass
class FilterResult:
    """Result of all structural filter checks."""
    passed: bool
    failed_filter: str = ""        # Name of filter that failed
    failed_reason: str = ""        # Why it failed
    details: dict = field(default_factory=dict)  # All filter results
    trend_alignment: str = ""      # "bullish" | "bearish" | "neutral"
    trend_dampen: float = 1.0      # 0.5 if neutral, 1.0 otherwise


class StructuralFilters:
    """
    Pre-condition gates. Checked before factor scoring.
    Any failure → skip evaluation (still logged).
    """

    def check_all(
        self,
        features: FeatureStore,
        experiment: str = "default",
    ) -> FilterResult:
        """Run all filters. Return first failure or all-pass."""
        details = {}

        # ── Filter 1: Minimum Volatility ──
        min_vol = features.close_1h * config.MIN_VOLATILITY_PCT
        vol_pass = features.atr_1h > min_vol
        details["min_volatility"] = {
            "passed": vol_pass,
            "atr": features.atr_1h,
            "threshold": min_vol,
        }
        if not vol_pass:
            return FilterResult(
                passed=False,
                failed_filter="min_volatility",
                failed_reason=f"ATR {features.atr_1h:.2f} < min {min_vol:.2f}",
                details=details,
            )

        # ── Filter 2: 4H Trend Alignment ──
        trend_alignment, trend_dampen = self._check_trend_alignment(features)
        details["trend_alignment"] = {
            "passed": True,  # Always passes, but may dampen
            "direction": trend_alignment,
            "dampen": trend_dampen,
        }

        # ── Filter 3: Daily Loss Limit ──
        daily_loss_pass, daily_info = self._check_daily_loss(experiment)
        details["daily_loss"] = daily_info
        if not daily_loss_pass:
            return FilterResult(
                passed=False,
                failed_filter="daily_loss_limit",
                failed_reason=f"Daily loss {daily_info.get('loss_pct', 0):.1%} exceeds {config.DAILY_LOSS_LIMIT:.0%}",
                details=details,
            )

        # ── Filter 4: Cooldown ──
        cooldown_pass, cooldown_info = self._check_cooldown(experiment)
        details["cooldown"] = cooldown_info
        if not cooldown_pass:
            return FilterResult(
                passed=False,
                failed_filter="cooldown",
                failed_reason=f"Cooldown active: {cooldown_info.get('consecutive_losses', 0)} consecutive losses",
                details=details,
            )

        # ── Filter 5: Trade Frequency ──
        freq_pass, freq_info = self._check_frequency(experiment)
        details["frequency"] = freq_info
        if not freq_pass:
            return FilterResult(
                passed=False,
                failed_filter="trade_frequency",
                failed_reason=f"Max {config.MAX_TRADES_PER_DAY} trades/day reached",
                details=details,
            )

        return FilterResult(
            passed=True,
            details=details,
            trend_alignment=trend_alignment,
            trend_dampen=trend_dampen,
        )

    def _check_trend_alignment(self, features: FeatureStore) -> tuple[str, float]:
        """Check 4H trend alignment. Returns (direction, dampen factor)."""
        ema_spread = features.ema_fast_4h - features.ema_slow_4h

        if features.ema_slow_4h == 0:
            return "neutral", 0.5

        spread_pct = abs(ema_spread) / features.ema_slow_4h
        if spread_pct < 0.001:  # 0.1% spread → neutral
            return "neutral", 0.5
        elif ema_spread > 0:
            return "bullish", 1.0
        else:
            return "bearish", 1.0

    def _check_daily_loss(self, experiment: str) -> tuple[bool, dict]:
        """Check if daily realized loss exceeds limit."""
        today_start = datetime.now(timezone.utc).replace(
            hour=0, minute=0, second=0, microsecond=0
        )

        with get_session() as session:
            today_trades = session.query(Trade).filter(
                Trade.experiment == experiment,
                Trade.trade_type == "REAL",
                Trade.status != "OPEN",
                Trade.close_timestamp >= today_start,
            ).all()

            total_loss = sum(t.pnl for t in today_trades if t.pnl and t.pnl < 0)
            equity = config.INITIAL_EQUITY + sum(t.pnl or 0 for t in session.query(Trade).filter(
                Trade.experiment == experiment,
                Trade.trade_type == "REAL",
                Trade.status != "OPEN",
            ).all())
            equity = max(equity, 1.0)
            loss_pct = abs(total_loss) / equity

            info = {
                "passed": loss_pct < config.DAILY_LOSS_LIMIT,
                "total_loss": total_loss,
                "loss_pct": loss_pct,
                "limit": config.DAILY_LOSS_LIMIT,
            }
            return info["passed"], info

    def _check_cooldown(self, experiment: str) -> tuple[bool, dict]:
        """Check if in cooldown after consecutive losses."""
        with get_session() as session:
            recent = session.query(Trade).filter(
                Trade.experiment == experiment,
                Trade.trade_type == "REAL",
                Trade.status != "OPEN",
            ).order_by(Trade.close_timestamp.desc()).limit(
                config.MAX_CONSECUTIVE_LOSSES + 1
            ).all()

            if len(recent) < config.MAX_CONSECUTIVE_LOSSES:
                return True, {"passed": True, "consecutive_losses": 0}

            # Count consecutive losses from most recent
            consecutive = 0
            for t in recent:
                if t.pnl is not None and t.pnl <= 0:
                    consecutive += 1
                else:
                    break

            if consecutive >= config.MAX_CONSECUTIVE_LOSSES:
                # Check if cooldown period has passed
                last_loss_time = recent[0].close_timestamp
                if last_loss_time:
                    cooldown_end = last_loss_time + timedelta(hours=config.COOLDOWN_HOURS)
                    now = datetime.now(timezone.utc)
                    if now < cooldown_end:
                        return False, {
                            "passed": False,
                            "consecutive_losses": consecutive,
                            "cooldown_until": cooldown_end.isoformat(),
                        }

            return True, {"passed": True, "consecutive_losses": consecutive}

    def _check_frequency(self, experiment: str) -> tuple[bool, dict]:
        """Check trade frequency limit."""
        cutoff = datetime.now(timezone.utc) - timedelta(hours=24)

        with get_session() as session:
            count = session.query(Trade).filter(
                Trade.experiment == experiment,
                Trade.trade_type == "REAL",
                Trade.timestamp >= cutoff,
            ).count()

            info = {
                "passed": count < config.MAX_TRADES_PER_DAY,
                "trades_24h": count,
                "limit": config.MAX_TRADES_PER_DAY,
            }
            return info["passed"], info
