"""
Position Monitor — Realtime price tracking for active positions.
Websocket (live) or polling (paper).
"""

import asyncio
import logging
from typing import Callable, Optional

import config

logger = logging.getLogger(__name__)


class PositionMonitor:
    """Websocket monitor for live mode."""

    def __init__(self, on_price_update: Callable[[float], None] = None):
        self.on_price_update = on_price_update
        self._running = False
        self._task: Optional[asyncio.Task] = None

    @property
    def is_running(self) -> bool:
        return self._running

    async def start(self):
        if self._running:
            return
        self._running = True
        self._task = asyncio.create_task(self._run())
        logger.info("🔌 Websocket monitor started")

    async def stop(self):
        self._running = False
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None
        logger.info("🔌 Websocket monitor stopped")

    async def _run(self):
        try:
            from binance import AsyncClient, BinanceSocketManager
            client = await AsyncClient.create(
                api_key=config.BINANCE_API_KEY,
                api_secret=config.BINANCE_API_SECRET,
            )
            bsm = BinanceSocketManager(client)
            stream = bsm.symbol_mark_price_socket(config.SYMBOL, fast=False)

            async with stream as ws:
                while self._running:
                    try:
                        msg = await asyncio.wait_for(ws.recv(), timeout=10.0)
                        if msg.get("e") == "error":
                            continue
                        price = float(msg.get("p", 0))
                        if price > 0 and self.on_price_update:
                            self.on_price_update(price)
                    except asyncio.TimeoutError:
                        continue
                    except asyncio.CancelledError:
                        break
                    except Exception as e:
                        logger.error(f"WS error: {e}")
                        await asyncio.sleep(1)
        except asyncio.CancelledError:
            pass
        except Exception as e:
            logger.error(f"WS connection error: {e}")
            self._running = False


class PaperPositionMonitor:
    """Polling monitor for paper mode."""

    def __init__(
        self, fetcher, on_price_update: Callable[[float], None] = None,
        poll_interval: int = 30,
    ):
        self.fetcher = fetcher
        self.on_price_update = on_price_update
        self.poll_interval = poll_interval
        self._running = False
        self._task: Optional[asyncio.Task] = None

    @property
    def is_running(self) -> bool:
        return self._running

    async def start(self):
        if self._running:
            return
        self._running = True
        self._task = asyncio.create_task(self._run())
        logger.info("📋 Paper monitor started")

    async def stop(self):
        self._running = False
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None
        logger.info("📋 Paper monitor stopped")

    async def _run(self):
        try:
            while self._running:
                try:
                    price = self.fetcher.get_current_price()
                    if price > 0 and self.on_price_update:
                        self.on_price_update(price)
                except Exception as e:
                    logger.error(f"Poll error: {e}")
                await asyncio.sleep(self.poll_interval)
        except asyncio.CancelledError:
            pass
