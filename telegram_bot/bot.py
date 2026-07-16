"""
Telegram Bot — V2.1
13 commands + signal confirm/skip + decision reasoning.
"""

import asyncio
import io
import logging
from datetime import datetime, timezone
from typing import Callable, Optional

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import Application, CommandHandler, CallbackQueryHandler, ContextTypes

import config
from core.database import get_session
from core.models import Trade, EquitySnapshot, Event
from telegram_bot import formatters

logger = logging.getLogger(__name__)


class TelegramBot:
    """Telegram bot with 12 commands and signal confirmation."""

    def __init__(self):
        self._app: Optional[Application] = None
        self._pending_signal = None
        self._on_confirm: Optional[Callable] = None
        self._on_skip: Optional[Callable] = None
        self._get_stats: Optional[Callable] = None
        self._get_status: Optional[Callable] = None
        self._invalidation_task: Optional[asyncio.Task] = None

    def set_callbacks(self, on_confirm=None, on_skip=None, get_stats=None, get_status=None, on_scan=None, get_price=None, get_journal=None):
        self._on_confirm = on_confirm
        self._on_skip = on_skip
        self._get_stats = get_stats
        self._get_status = get_status
        self._on_scan = on_scan
        self._get_price = get_price
        self._get_journal = get_journal

    async def start(self):
        if not config.TELEGRAM_BOT_TOKEN:
            logger.warning("Telegram disabled — no token")
            return

        self._app = Application.builder().token(config.TELEGRAM_BOT_TOKEN).build()

        commands = [
            ("status", self._cmd_status), ("stats", self._cmd_stats),
            ("phantom", self._cmd_phantom), ("factors", self._cmd_factors),
            ("regime", self._cmd_regime), ("equity", self._cmd_equity),
            ("drawdown", self._cmd_drawdown), ("analytics", self._cmd_analytics),
            ("recommend", self._cmd_recommend), ("weight", self._cmd_weight),
            ("experiments", self._cmd_experiments), ("scan", self._cmd_scan),
            ("price", self._cmd_price), ("journal", self._cmd_journal),
            ("help", self._cmd_help),
        ]
        for name, handler in commands:
            self._app.add_handler(CommandHandler(name, handler))
        self._app.add_handler(CallbackQueryHandler(self._handle_callback))

        await self._app.initialize()
        await self._app.start()
        await self._app.updater.start_polling(drop_pending_updates=True)
        logger.info("Telegram bot started")

    async def stop(self):
        if self._app:
            await self._app.updater.stop()
            await self._app.stop()
            await self._app.shutdown()

    async def send_message(self, text: str, reply_markup=None):
        if not self._app or not config.TELEGRAM_CHAT_ID:
            return
        try:
            await self._app.bot.send_message(
                chat_id=config.TELEGRAM_CHAT_ID, text=text, reply_markup=reply_markup,
            )
        except Exception as e:
            logger.error(f"Telegram send error: {e}")

    async def send_photo(self, photo_bytes: bytes, caption: str = ""):
        if not self._app or not config.TELEGRAM_CHAT_ID:
            return
        try:
            await self._app.bot.send_photo(
                chat_id=config.TELEGRAM_CHAT_ID, photo=photo_bytes, caption=caption,
            )
        except Exception as e:
            logger.error(f"Telegram photo error: {e}")

    async def send_signal_alert(
        self, decision, setup, price_check_callback=None,
    ):
        self._pending_signal = {
            "decision": decision, "setup": setup,
            "signal_price": setup.entry_price,
            "timestamp": datetime.now(timezone.utc),
        }

        text = formatters.format_signal_alert(decision, setup)
        keyboard = InlineKeyboardMarkup([[
            InlineKeyboardButton("Xac nhan", callback_data="confirm"),
            InlineKeyboardButton("Bo qua", callback_data="skip"),
        ]])
        await self.send_message(text, reply_markup=keyboard)

        self._invalidation_task = asyncio.create_task(
            self._signal_timeout(price_check_callback)
        )

    async def _signal_timeout(self, price_check=None):
        elapsed = 0
        while elapsed < config.CONFIRM_TIMEOUT_SECONDS:
            await asyncio.sleep(10)
            elapsed += 10

            if self._pending_signal is None:
                return

            if price_check:
                try:
                    current = price_check()
                    sig = self._pending_signal
                    from risk.engine import RiskEngine
                    rm = RiskEngine()
                    if rm.check_price_invalidation(current, sig["signal_price"], sig["setup"].atr):
                        await self.send_message(
                            f"Gia da thay doi qua nhieu so voi tin hieu"
                        )
                        if self._on_skip:
                            self._on_skip("PRICE_INVALIDATED")
                        self._pending_signal = None
                        return
                except Exception:
                    pass

        if self._pending_signal:
            await self.send_message("Het thoi gian xac nhan, ghi lenh ao")
            if self._on_skip:
                self._on_skip("TIMEOUT")
            self._pending_signal = None

    async def _handle_callback(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        query = update.callback_query
        await query.answer()

        if not self._pending_signal:
            await query.edit_message_text("Khong co tin hieu cho xac nhan")
            return

        if query.data == "confirm":
            await query.edit_message_text("Da xac nhan, dang dat lenh...")
            if self._on_confirm:
                self._on_confirm()
        elif query.data == "skip":
            await query.edit_message_text("Da bo qua, ghi lenh ao")
            if self._on_skip:
                self._on_skip("USER_SKIP")

        self._pending_signal = None
        if self._invalidation_task:
            self._invalidation_task.cancel()

    # ─── Commands ────────────────────────

    async def _cmd_help(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        await update.message.reply_text(
            "[LENH]\n"
            "/scan - Quet tin hieu NGAY\n"
            "/price - Gia BTC hien tai\n"
            "/status - Von, vi the, che do TT\n"
            "/stats - Ty le thang, lai/lo\n"
            "/journal - Nhat ky lenh + diem quyet dinh\n"
            "/factors - Diem nhan to\n"
            "/regime - Lich su che do TT\n"
            "/equity - Bieu do von\n"
            "/drawdown - Bieu do sut giam\n"
            "/phantom - Phan tich lenh ao\n"
            "/analytics - Hieu suat nhan to\n"
            "/recommend - De xuat trong so\n"
            "/weight <nhom> <gia tri>\n"
            "/experiments - So sanh thi nghiem\n"
        )

    async def _cmd_journal(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """Show trade journal: health checks + grades."""
        if self._get_journal:
            try:
                data = self._get_journal()
                await update.message.reply_text(formatters.format_journal(data))
            except Exception as e:
                await update.message.reply_text(f"Loi: {e}")
        else:
            await update.message.reply_text("Chua kha dung")

    async def _cmd_scan(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        await update.message.reply_text("Dang quet tin hieu...")
        if self._on_scan:
            try:
                await self._on_scan()
            except Exception as e:
                await update.message.reply_text(f"Loi quet: {e}")
        else:
            await update.message.reply_text("Chua ket noi chuc nang quet")

    async def _cmd_price(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        if self._get_price:
            try:
                data = self._get_price()
                lines = [
                    f"[BTCUSDT]",
                    f"Gia: ${data['price']:,.2f}",
                    f"Thay doi 24h: {data.get('change_24h', 0):+.2f}%",
                    f"Funding: {data.get('funding', 0):.4%}",
                ]
                if data.get('regime'):
                    lines.append(f"Che do TT: {data['regime']}")
                await update.message.reply_text("\n".join(lines))
            except Exception as e:
                await update.message.reply_text(f"Loi: {e}")
        else:
            await update.message.reply_text("Chua kha dung")

    async def _cmd_status(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        if self._get_status:
            data = self._get_status()
            await update.message.reply_text(formatters.format_status(**data))
        else:
            await update.message.reply_text("Chua kha dung")

    async def _cmd_stats(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        if self._get_stats:
            await update.message.reply_text(formatters.format_stats(self._get_stats()))

    async def _cmd_phantom(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        with get_session() as session:
            phantoms = session.query(Trade).filter(
                Trade.trade_type == "PHANTOM", Trade.status != "OPEN",
            ).all()
            if not phantoms:
                await update.message.reply_text("Chưa có lệnh ảo nào.")
                return
            wins = sum(1 for t in phantoms if t.pnl and t.pnl > 0)
            total_pnl = sum(t.pnl or 0 for t in phantoms)
            await update.message.reply_text(
                f"[LENH AO]\n"
                f"Tong: {len(phantoms)} | Thang: {wins}\n"
                f"Ty le thang: {wins/len(phantoms)*100:.0f}%\n"
                f"Lai/Lo gia dinh: ${total_pnl:+,.2f}\n"
                f"{'Da bo lo loi nhuan!' if total_pnl > 0 else 'Quyet dinh dung!'}"
            )

    async def _cmd_factors(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        with get_session() as session:
            last = session.query(Event).filter(
                Event.event_type == "DECISION_MADE"
            ).order_by(Event.timestamp.desc()).first()
            if not last:
                await update.message.reply_text("Chưa có dữ liệu đánh giá.")
                return
            data = last.get_payload()
            scores = data.get("group_scores", {})
            vn_names = {"trend": "Xu huong", "momentum": "Dong luong",
                       "positioning": "Vi the", "mean_reversion": "Hoi quy TB"}
            lines = ["[NHAN TO]"]
            for name, score in scores.items():
                vn = vn_names.get(name, name)
                lines.append(f"  {vn}: {score:+.3f}")
            dir_vn = {"LONG": "MUA", "SHORT": "BAN", "NO_EDGE": "CHUA CO"}.get(data.get('direction'), '?')
            lines.append(f"\nHuong: {dir_vn} | Tin cay: {data.get('confidence', 0):.0%}")
            await update.message.reply_text("\n".join(lines))

    async def _cmd_regime(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        with get_session() as session:
            events = session.query(Event).filter(
                Event.event_type == "REGIME_DETECTED"
            ).order_by(Event.timestamp.desc()).limit(10).all()
            regimes = []
            for e in reversed(events):
                p = e.get_payload()
                regimes.append({
                    "time": e.timestamp.strftime("%m-%d %H:%M") if e.timestamp else "?",
                    "regime": p.get("regime", "?"),
                    "confidence": p.get("confidence", 0),
                })
            await update.message.reply_text(formatters.format_regime_history(regimes))

    async def _cmd_equity(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        with get_session() as session:
            snaps = session.query(EquitySnapshot).order_by(EquitySnapshot.timestamp).all()
            if len(snaps) < 2:
                await update.message.reply_text("Chưa đủ dữ liệu.")
                return
            times = [s.timestamp for s in snaps]
            equities = [s.total for s in snaps]

        fig, ax = plt.subplots(figsize=(10, 5))
        ax.plot(times, equities, "b-", lw=1.5)
        ax.fill_between(times, equities, alpha=0.1, color="blue")
        ax.set_title("Biểu đồ vốn")
        ax.set_ylabel("USDT")
        ax.axhline(y=config.INITIAL_EQUITY, color="gray", ls="--", alpha=0.5)
        ax.grid(True, alpha=0.3)
        fig.autofmt_xdate()
        plt.tight_layout()

        buf = io.BytesIO()
        fig.savefig(buf, format="png", dpi=100)
        buf.seek(0)
        plt.close(fig)
        await self.send_photo(buf.read(), f"Vốn: ${equities[-1]:,.2f}")

    async def _cmd_drawdown(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        with get_session() as session:
            snaps = session.query(EquitySnapshot).order_by(EquitySnapshot.timestamp).all()
            if len(snaps) < 2:
                await update.message.reply_text("Chưa đủ dữ liệu.")
                return
            equities = [s.total for s in snaps]
            times = [s.timestamp for s in snaps]

        peak = equities[0]
        dd = []
        for e in equities:
            peak = max(peak, e)
            dd.append((e - peak) / peak * 100 if peak > 0 else 0)

        fig, ax = plt.subplots(figsize=(10, 5))
        ax.fill_between(times, dd, alpha=0.3, color="red")
        ax.plot(times, dd, "r-", lw=1)
        ax.set_title("Sụt giảm %")
        ax.set_ylabel("%")
        ax.grid(True, alpha=0.3)
        fig.autofmt_xdate()
        plt.tight_layout()

        buf = io.BytesIO()
        fig.savefig(buf, format="png", dpi=100)
        buf.seek(0)
        plt.close(fig)
        await self.send_photo(buf.read(), f"Sụt giảm tối đa: {min(dd):.1f}%")

    async def _cmd_analytics(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        with get_session() as session:
            from core.models import ResearchOutput
            latest = session.query(ResearchOutput).filter(
                ResearchOutput.output_type == "factor_analytics"
            ).order_by(ResearchOutput.timestamp.desc()).first()
            if not latest:
                await update.message.reply_text("Chưa có phân tích. Cần thêm lệnh.")
                return
            data = latest.get_payload()
            vn_names = {"trend": "Xu huong", "momentum": "Dong luong",
                       "positioning": "Vi the", "mean_reversion": "Hoi quy TB"}
            lines = ["[HIEU SUAT NHAN TO]"]
            for group, metrics in data.items():
                vn = vn_names.get(group, group)
                lines.append(
                    f"\n{vn}:\n"
                    f"  Thang: {metrics.get('win_rate', 0):.0f}% | "
                    f"He so LN: {metrics.get('profit_factor', 0):.2f} | "
                    f"Ky vong: ${metrics.get('expectancy', 0):.2f}"
                )
            await update.message.reply_text("\n".join(lines))

    async def _cmd_recommend(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        with get_session() as session:
            trade_count = session.query(Trade).filter(Trade.status != "OPEN").count()
            if trade_count < config.MIN_TRADES_FOR_RECOMMENDATION:
                await update.message.reply_text(
                    f"Cần {config.MIN_TRADES_FOR_RECOMMENDATION} lệnh. "
                    f"Hiện tại: {trade_count}"
                )
                return
            from core.models import ResearchOutput
            latest = session.query(ResearchOutput).filter(
                ResearchOutput.output_type == "weight_recommendation"
            ).order_by(ResearchOutput.timestamp.desc()).first()
            if not latest:
                await update.message.reply_text("Chưa có đề xuất nào.")
                return
            data = latest.get_payload()
            vn_names = {"trend": "Xu huong", "momentum": "Dong luong",
                       "positioning": "Vi the", "mean_reversion": "Hoi quy TB"}
            lines = ["[DE XUAT TRONG SO]"]
            for group, rec in data.items():
                vn = vn_names.get(group, group)
                lines.append(
                    f"  {vn}: {rec.get('current', 1.0):.1f} -> {rec.get('recommended', 1.0):.1f}"
                )
            lines.append("\nDung /weight <nhom> <gia tri> de ap dung")
            await update.message.reply_text("\n".join(lines))

    async def _cmd_weight(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        args = context.args
        if not args or len(args) < 2:
            weights = config.REGIME_WEIGHTS.get("TRENDING", {})
            await update.message.reply_text(
                f"Cách dùng: /weight <nhóm> <giá trị>\n"
                f"Các nhóm: {', '.join(weights.keys())}"
            )
            return

        group = args[0].lower()
        try:
            val = float(args[1])
        except ValueError:
            await update.message.reply_text("Giá trị không hợp lệ")
            return

        # Update all regimes
        updated = False
        for regime in config.REGIME_WEIGHTS:
            if group in config.REGIME_WEIGHTS[regime]:
                old = config.REGIME_WEIGHTS[regime][group]
                config.REGIME_WEIGHTS[regime][group] = val
                updated = True

        if updated:
            await update.message.reply_text(f"OK. {group} trong so -> {val:.1f} (tat ca che do)")
        else:
            await update.message.reply_text(f"Nhom khong ton tai: {group}")

    async def _cmd_experiments(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        with get_session() as session:
            experiments = session.query(Trade.experiment).distinct().all()
            if not experiments:
                await update.message.reply_text("Chưa có thí nghiệm nào.")
                return

            lines = ["[THI NGHIEM]"]
            for (exp_name,) in experiments:
                trades = session.query(Trade).filter(
                    Trade.experiment == exp_name, Trade.status != "OPEN",
                ).all()
                total_pnl = sum(t.pnl or 0 for t in trades)
                wins = sum(1 for t in trades if t.pnl and t.pnl > 0)
                wr = wins / len(trades) * 100 if trades else 0
                lines.append(
                    f"\n{exp_name}:\n"
                    f"  Lenh: {len(trades)} | Thang: {wr:.0f}% | Lai/Lo: ${total_pnl:+,.2f}"
                )
            await update.message.reply_text("\n".join(lines))
