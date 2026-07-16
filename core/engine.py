"""
Trading Engine — V2.1
Main 24/7 orchestrator. Runs pipeline on scheduler + manages positions.
Includes realtime trade journal and post-trade outcome tracking.
"""

import asyncio
import logging
import signal
from datetime import datetime, timezone

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger

import config
from core.database import init_db, get_session
from core.models import Trade, Event, TradeJournal
from core.pipeline import Pipeline, PipelineResult
from data.fetcher import BinanceFetcher
from data.features import FeatureComputer
from risk.engine import RiskEngine
from execution.order_manager import OrderManager
from execution.binance_client import BinanceExecutor
from execution.position_monitor import PaperPositionMonitor, PositionMonitor
from telegram_bot.bot import TelegramBot
from telegram_bot import formatters
from research.analytics import FactorAnalytics, RegimeAnalytics
from research.recommender import WeightRecommender
from research.post_trade_tracker import PostTradeTracker

logger = logging.getLogger(__name__)

# Throttle health check DB writes (seconds)
HEALTH_CHECK_LOG_INTERVAL = 60


class TradingEngine:
    """
    Main orchestrator. Runs the Decision Pipeline every 1H,
    manages positions, handles Telegram, and coordinates research.
    """

    def __init__(self, mode: str = "paper"):
        self.mode = mode
        self.is_paper = mode == "paper"

        # Data layer
        self.fetcher = BinanceFetcher()
        self.feature_computer = FeatureComputer(self.fetcher)

        # Initialize DB before any queries
        init_db()

        # Risk & execution
        self._init_risk_engine()
        self.executor = BinanceExecutor() if not self.is_paper else None
        self.order_mgr = OrderManager(
            self.risk_engine, self.executor, self.is_paper,
        )

        # Pipeline
        self.pipeline = Pipeline(self.feature_computer, self.risk_engine)

        # Telegram
        self.bot = TelegramBot()
        self.bot.set_callbacks(
            on_confirm=self._on_signal_confirm,
            on_skip=self._on_signal_skip,
            get_stats=lambda: self.order_mgr.get_trade_stats(),
            get_status=self._get_status,
            on_scan=self._manual_scan,
            get_price=self._get_price_data,
            get_journal=self._get_journal_data,
        )

        # Position monitor
        if self.is_paper:
            self.monitor = PaperPositionMonitor(
                self.fetcher, on_price_update=self._on_price_update,
            )
        else:
            self.monitor = PositionMonitor(on_price_update=self._on_price_update)

        # Research (cold path)
        self.factor_analytics = FactorAnalytics()
        self.regime_analytics = RegimeAnalytics()
        self.weight_recommender = WeightRecommender()

        # Trade journal & post-trade tracker
        self.post_trade_tracker = PostTradeTracker()
        self._last_decision = None          # Cache latest pipeline decision
        self._last_health_log = datetime.min.replace(tzinfo=timezone.utc)

        # State
        self._pending_result: PipelineResult = None
        self._last_regime: str = ""
        self._last_direction: str = ""  # Dedup: skip if same direction
        self._scheduler: AsyncIOScheduler = None

    def _init_risk_engine(self):
        """Initialize risk engine with current equity from DB."""
        with get_session() as session:
            trades = session.query(Trade).filter(
                Trade.trade_type == "REAL", Trade.status != "OPEN",
            ).all()
            equity = config.INITIAL_EQUITY + sum(t.pnl or 0 for t in trades)
        self.risk_engine = RiskEngine(equity=equity)

    async def start(self):
        """Start the engine."""
        logger.info(f"\n{'='*55}")
        logger.info(f"Trading Engine V2.1 -- {self.mode.upper()} mode")
        logger.info(f"Equity: ${self.risk_engine.equity:.2f}")
        logger.info(f"Symbol: {config.SYMBOL}")
        logger.info(f"{'='*55}\n")

        # Start Telegram (both paper and live)
        await self.bot.start()

        # Send startup demo message
        await self._send_startup_demo()

        # Start scheduler — eval every N minutes
        from apscheduler.triggers.interval import IntervalTrigger
        self._scheduler = AsyncIOScheduler()
        self._scheduler.add_job(
            self._evaluation_cycle,
            IntervalTrigger(minutes=config.EVAL_INTERVAL_MINUTES),
            id="evaluation",
            max_instances=1,
        )

        # Research analytics — every 6 hours
        self._scheduler.add_job(
            self._research_cycle,
            CronTrigger(hour="*/6", minute=30),
            id="research",
            max_instances=1,
        )

        self._scheduler.start()
        logger.info(
            f"Scheduler started -- eval every {config.EVAL_INTERVAL_MINUTES}min, research every 6H"
        )

        # Run first evaluation immediately
        await self._evaluation_cycle()

        # Keep alive
        try:
            while True:
                await asyncio.sleep(1)
        except (KeyboardInterrupt, asyncio.CancelledError):
            await self.stop()

    async def stop(self):
        """Graceful shutdown."""
        logger.info("Shutting down...")
        if self._scheduler:
            self._scheduler.shutdown(wait=False)
        await self.monitor.stop()
        await self.bot.stop()

    async def _send_startup_demo(self):
        """Send startup demo to Telegram with live Binance data."""
        try:
            from datetime import datetime, timezone

            # Fetch real data from Binance
            price = self.fetcher.get_current_price()
            funding = self.fetcher.get_funding_rate()
            oi_data = self.fetcher.get_open_interest_history(limit=2)

            # Get current OI
            oi_str = "N/A"
            if oi_data:
                oi_val = oi_data[-1]["oi"]
                if oi_val > 1_000_000:
                    oi_str = f"{oi_val/1_000_000:,.1f}M"
                else:
                    oi_str = f"{oi_val:,.0f}"

            funding_rate = funding.get("rate", 0)

            now = datetime.now(timezone.utc)
            mode_vn = "Mo phong" if self.mode == "paper" else "That"

            msg = (
                f"[BTCUSDT Bot V2.1]\n"
                f"Trang thai: HOAT DONG\n"
                f"Che do: {mode_vn}\n"
                f"Thoi gian: {now.strftime('%Y-%m-%d %H:%M UTC')}\n"
                f"\n"
                f"Gia BTC: ${price:,.2f}\n"
                f"Funding: {funding_rate:.4%}\n"
                f"Open Interest: {oi_str} BTC\n"
                f"\n"
                f"Von: ${self.risk_engine.equity:.2f}\n"
                f"Cap: {config.SYMBOL}\n"
                f"Quet: moi {config.EVAL_INTERVAL_MINUTES} phut\n"
                f"Nhan to: {len(list(self._list_factors()))} da dang ky\n"
                f"Binance API: OK\n"
                f"Pipeline: 10 buoc V2.1\n"
                f"\n"
                f"Bot san sang. Bat dau quet..."
            )

            await self.bot.send_message(msg)
            logger.info(f"Startup demo sent | BTC=${price:,.2f} | Funding={funding_rate:.4%}")

        except Exception as e:
            logger.error(f"Startup demo failed: {e}", exc_info=True)
            await self.bot.send_message(f"Bot started ({self.mode}) but demo fetch failed: {e}")

    def _list_factors(self):
        """List all registered factors."""
        import strategy.factors.trend
        import strategy.factors.momentum
        import strategy.factors.positioning
        import strategy.factors.mean_reversion
        from strategy.factors.base import FactorRegistry
        for group, factors in FactorRegistry.all_groups().items():
            for f in factors:
                yield f

    async def _manual_scan(self):
        """Manual scan triggered by /scan command."""
        logger.info("Manual scan triggered via Telegram")
        await self._evaluation_cycle(force_send=True)

    def _get_price_data(self) -> dict:
        """Get current price data for /price command."""
        price = self.fetcher.get_current_price()
        funding = self.fetcher.get_funding_rate()

        # 24h change from klines
        try:
            klines = self.fetcher.get_klines("1h", limit=25)
            if len(klines) >= 25:
                close_24h_ago = klines[-25]["close"]
                change_24h = (price - close_24h_ago) / close_24h_ago * 100
            else:
                change_24h = 0
        except Exception:
            change_24h = 0

        return {
            "price": price,
            "funding": funding.get("rate", 0),
            "change_24h": change_24h,
            "regime": self._last_regime or "Chưa xác định",
        }

    async def _evaluation_cycle(self, force_send=False):
        """Run one complete evaluation cycle."""
        try:
            # Run pipeline
            result = self.pipeline.run()

            # Track regime + cache decision for realtime health checks
            if result.regime:
                self._last_regime = result.regime.regime
            if result.decision:
                self._last_decision = result.decision

            # Handle open position — check for reversal
            if self.order_mgr.has_active_trade and result.decision:
                await self._check_reversal(result)

            # Handle new signal
            if not result.skipped and result.trade_setup and not result.trade_setup.rejected:
                current_dir = result.decision.direction if result.decision else "NO_EDGE"
                if self.order_mgr.has_active_trade:
                    logger.info("Signal generated but position already open -- phantom")
                    self.order_mgr.open_trade(
                        result.trade_setup, result.eval_id,
                        regime=result.regime.regime if result.regime else "",
                        confidence=result.decision.confidence if result.decision else 0,
                        edge=result.decision.edge if result.decision else "",
                        trade_type="PHANTOM",
                        skip_reason="POSITION_OPEN",
                    )
                else:
                    self._last_direction = current_dir
                    await self._handle_signal(result)

            # NO_EDGE — only notify when direction changed OR manual scan
            elif result.decision and result.decision.direction == "NO_EDGE":
                if self._last_direction != "NO_EDGE" or force_send:
                    await self.bot.send_message(
                        formatters.format_no_edge(result.decision)
                    )
                self._last_direction = "NO_EDGE"

            # Start monitor if position open
            if self.order_mgr.has_active_trade and not self.monitor.is_running:
                await self.monitor.start()

            # Export data for GitHub Pages dashboard (local only, no push)
            self._export_dashboard_data(push=False)

        except Exception as e:
            logger.error(f"Evaluation cycle error: {e}", exc_info=True)

    async def _handle_signal(self, result: PipelineResult):
        """Handle new signal — semi-auto or phantom."""
        if self.is_paper:
            # Paper mode — auto phantom trade
            self.order_mgr.open_trade(
                result.trade_setup, result.eval_id,
                regime=result.regime.regime if result.regime else "",
                confidence=result.decision.confidence if result.decision else 0,
                edge=result.decision.edge if result.decision else "",
                trade_type="PHANTOM",
            )
        else:
            # Live mode — Telegram confirm
            self._pending_result = result
            await self.bot.send_signal_alert(
                result.decision, result.trade_setup,
                price_check_callback=self.fetcher.get_current_price,
            )

    async def _check_reversal(self, result: PipelineResult):
        """Check if active position should be closed due to reversal."""
        if not result.decision:
            return

        trade = self.order_mgr.active_trade
        decision = result.decision

        close_reason = None

        # Direction reversal with confidence
        if (decision.direction != "NO_EDGE"
                and decision.direction != trade.direction
                and decision.confidence >= config.REVERSAL_THRESHOLD):
            close_reason = "CLOSED_REVERSAL"

        # Regime danger
        if result.regime and "LIQUIDATION" in result.regime.flags:
            close_reason = "CLOSED_REGIME_DANGER"

        if close_reason:
            price = self.fetcher.get_current_price()
            closed = self.order_mgr.close_trade(price, close_reason)
            if closed:
                # Start post-trade tracking
                self.post_trade_tracker.start_tracking(closed)
                await self.monitor.stop()
                if not self.is_paper:
                    await self.bot.send_message(
                        formatters.format_trade_closed(
                            closed.direction, closed.entry_price,
                            price, closed.pnl or 0, closed.pnl_percent or 0,
                            close_reason, closed.trade_type, closed.highest_milestone,
                        )
                    )

    def _on_price_update(self, price: float):
        """Called by position monitor on each price update (realtime)."""
        # ── Post-trade tracking (runs even without active position) ──
        if self.post_trade_tracker.has_tracked_trades:
            self.post_trade_tracker.on_price_update(price)

        if not self.order_mgr.has_active_trade:
            return

        # ── Realtime Health Check (throttled to DB) ──
        self._log_health_check(price)

        # Check SL/TP
        hit = self.order_mgr.check_sl_tp_hit(price)
        if hit:
            trade = self.order_mgr.active_trade  # Already closed at this point
            # Start post-trade tracking
            if trade:
                self.post_trade_tracker.start_tracking(trade)
            asyncio.create_task(self.monitor.stop())
            if not self.is_paper and trade:
                asyncio.create_task(self.bot.send_message(
                    formatters.format_trade_closed(
                        trade.direction, trade.entry_price,
                        price, trade.pnl or 0, trade.pnl_percent or 0,
                        hit, trade.trade_type, trade.highest_milestone,
                    )
                ))
            return

        # Check milestones
        update = self.order_mgr.check_and_update_milestones(price)
        if update and update.changed and not self.is_paper:
            trade = self.order_mgr.active_trade
            if trade:
                asyncio.create_task(self.bot.send_message(
                    formatters.format_milestone(
                        update, trade.direction, trade.entry_price, price,
                    )
                ))

    def _log_health_check(self, price: float):
        """Log realtime health check — throttled to avoid DB spam."""
        now = datetime.now(timezone.utc)
        elapsed = (now - self._last_health_log).total_seconds()
        if elapsed < HEALTH_CHECK_LOG_INTERVAL:
            return

        trade = self.order_mgr.active_trade
        if not trade:
            return

        self._last_health_log = now

        # Calculate unrealized P/L
        if trade.direction == "LONG":
            unrealized = (price - trade.entry_price) * trade.position_size
        else:
            unrealized = (trade.entry_price - price) * trade.position_size

        unrealized_pct = 0
        if trade.entry_price > 0 and trade.position_size > 0:
            unrealized_pct = unrealized / (trade.entry_price * trade.position_size) * 100

        # Use cached decision for signal health
        decision = self._last_decision
        signal_dir = "NO_EDGE"
        confidence = 0
        group_scores = {}
        factors_supporting = 0
        factors_opposing = 0
        signal_agrees = False
        regime = self._last_regime

        if decision:
            signal_dir = decision.direction
            confidence = decision.confidence
            group_scores = decision.group_scores
            regime = decision.regime

            # Does current signal agree with position direction?
            signal_agrees = (
                signal_dir == trade.direction
                or signal_dir == "NO_EDGE"  # NO_EDGE = neutral, not opposing
            )

            # Count factor groups for/against
            for group, score in group_scores.items():
                if abs(score) <= 0.15:
                    continue  # Neutral
                if trade.direction == "LONG":
                    if score > 0:
                        factors_supporting += 1
                    else:
                        factors_opposing += 1
                else:  # SHORT
                    if score < 0:
                        factors_supporting += 1
                    else:
                        factors_opposing += 1

        # Write to DB
        with get_session() as session:
            entry = TradeJournal(
                trade_id=trade.id,
                timestamp=now,
                journal_type="HEALTH_CHECK",
                price=price,
                unrealized_pnl=round(unrealized, 4),
                unrealized_pnl_pct=round(unrealized_pct, 4),
                regime=regime,
                direction_signal=signal_dir,
                confidence=confidence,
                signal_agrees=signal_agrees,
                factors_supporting=factors_supporting,
                factors_opposing=factors_opposing,
            )
            entry.set_group_scores(group_scores)
            session.add(entry)

        # Log with appropriate emoji
        agree_icon = "✅" if signal_agrees else "⚠️"
        logger.info(
            f"📊 Health: {trade.direction} @ ${trade.entry_price:.2f} | "
            f"Price: ${price:.2f} | P/L: ${unrealized:+.4f} ({unrealized_pct:+.2f}%) | "
            f"Signal: {signal_dir} {agree_icon} | "
            f"Factors: {factors_supporting}↑ {factors_opposing}↓ | "
            f"Conf: {confidence:.0%}"
        )

    def _on_signal_confirm(self):
        """User confirmed signal via Telegram."""
        if self._pending_result and self._pending_result.trade_setup:
            r = self._pending_result
            self.order_mgr.open_trade(
                r.trade_setup, r.eval_id,
                regime=r.regime.regime if r.regime else "",
                confidence=r.decision.confidence if r.decision else 0,
                edge=r.decision.edge if r.decision else "",
                trade_type="REAL",
            )
            asyncio.create_task(self.bot.send_message(
                formatters.format_trade_opened(r.trade_setup, "REAL")
            ))
            self._pending_result = None

    def _on_signal_skip(self, reason: str):
        """User skipped signal via Telegram."""
        if self._pending_result and self._pending_result.trade_setup:
            r = self._pending_result
            self.order_mgr.open_trade(
                r.trade_setup, r.eval_id,
                regime=r.regime.regime if r.regime else "",
                confidence=r.decision.confidence if r.decision else 0,
                edge=r.decision.edge if r.decision else "",
                trade_type="PHANTOM",
                skip_reason=reason,
            )
            self._pending_result = None

    def _get_status(self) -> dict:
        """Status info for Telegram /status command."""
        active = None
        if self.order_mgr.has_active_trade:
            t = self.order_mgr.active_trade
            active = {
                "direction": t.direction,
                "entry": t.entry_price,
                "sl": t.current_sl,
                "tp": t.current_tp,
                "milestone": t.highest_milestone,
            }
        return {
            "equity": self.risk_engine.equity,
            "active_trade": active,
            "last_eval": None,
            "mode": self.mode,
            "regime": self._last_regime,
        }

    def _get_journal_data(self) -> dict:
        """Journal data for Telegram /journal command."""
        result = {"health_checks": [], "grades": [], "active_trade": None}

        # Active trade health checks
        if self.order_mgr.has_active_trade:
            trade = self.order_mgr.active_trade
            result["active_trade"] = {
                "direction": trade.direction,
                "entry": trade.entry_price,
            }
            with get_session() as session:
                checks = session.query(TradeJournal).filter(
                    TradeJournal.trade_id == trade.id,
                    TradeJournal.journal_type == "HEALTH_CHECK",
                ).order_by(TradeJournal.timestamp.desc()).limit(5).all()

                for c in reversed(checks):
                    result["health_checks"].append({
                        "time": c.timestamp.strftime("%H:%M") if c.timestamp else "?",
                        "price": c.price,
                        "pnl": c.unrealized_pnl or 0,
                        "pnl_pct": c.unrealized_pnl_pct or 0,
                        "signal": c.direction_signal or "?",
                        "agrees": c.signal_agrees,
                        "supporting": c.factors_supporting or 0,
                        "opposing": c.factors_opposing or 0,
                        "confidence": c.confidence or 0,
                    })

        # Recent post-trade grades
        result["grades"] = self.post_trade_tracker.get_recent_grades(5)
        return result

    async def _research_cycle(self):
        """Run research analytics (cold path)."""
        try:
            logger.info("🔬 Running research analytics...")
            self.factor_analytics.compute()
            self.regime_analytics.compute()
            self.weight_recommender.recommend()
            logger.info("🔬 Research cycle complete")
        except Exception as e:
            logger.error(f"Research cycle error: {e}", exc_info=True)

        # Export data for GitHub Pages PWA + git push
        self._export_dashboard_data(push=True)

    def _export_dashboard_data(self, push=False):
        """Export data.json for GitHub Pages PWA."""
        try:
            from export_data import export, git_push
            export()
            if push:
                git_push()
            logger.info("📊 Dashboard data exported")
        except Exception as e:
            logger.debug(f"Dashboard export skipped: {e}")
