"""
Binance Futures API client wrapper.
Order placement, modification, cancellation.
"""

import logging
from typing import Optional

from binance.client import Client
from binance.exceptions import BinanceAPIException

import config

logger = logging.getLogger(__name__)


class BinanceExecutor:
    """Wrapper for Binance Futures order operations."""

    def __init__(self):
        self.client = Client(
            api_key=config.BINANCE_API_KEY,
            api_secret=config.BINANCE_API_SECRET,
        )
        self.symbol = config.SYMBOL

    def set_leverage(self, leverage: int) -> bool:
        """Set leverage dynamically before each trade."""
        leverage = max(1, min(leverage, config.MAX_LEVERAGE))
        try:
            self.client.futures_change_leverage(
                symbol=self.symbol, leverage=leverage,
            )
            logger.info(f"Leverage set to {leverage}x")
            return True
        except BinanceAPIException as e:
            logger.warning(f"Leverage setup failed: {e}")
            return False

    def place_market_order(self, direction: str, quantity: float) -> Optional[dict]:
        side = "BUY" if direction == "LONG" else "SELL"
        try:
            order = self.client.futures_create_order(
                symbol=self.symbol, side=side, type="MARKET",
                quantity=round(quantity, 3),
            )
            logger.info(f"Market {side} {quantity:.3f} | ID: {order['orderId']}")
            return order
        except BinanceAPIException as e:
            logger.error(f"Market order failed: {e}")
            return None

    def place_stop_loss(self, direction: str, quantity: float, stop_price: float) -> Optional[dict]:
        side = "SELL" if direction == "LONG" else "BUY"
        try:
            order = self.client.futures_create_order(
                symbol=self.symbol, side=side, type="STOP_MARKET",
                stopPrice=round(stop_price, 2), quantity=round(quantity, 3),
                closePosition=True,
            )
            logger.info(f"SL {side} @ {stop_price:.2f} | ID: {order['orderId']}")
            return order
        except BinanceAPIException as e:
            logger.error(f"SL order failed: {e}")
            return None

    def place_take_profit(self, direction: str, quantity: float, tp_price: float) -> Optional[dict]:
        side = "SELL" if direction == "LONG" else "BUY"
        try:
            order = self.client.futures_create_order(
                symbol=self.symbol, side=side, type="TAKE_PROFIT_MARKET",
                stopPrice=round(tp_price, 2), quantity=round(quantity, 3),
                closePosition=True,
            )
            logger.info(f"TP {side} @ {tp_price:.2f} | ID: {order['orderId']}")
            return order
        except BinanceAPIException as e:
            logger.error(f"TP order failed: {e}")
            return None

    def cancel_all_orders(self) -> bool:
        try:
            self.client.futures_cancel_all_open_orders(symbol=self.symbol)
            logger.info(f"All orders cancelled")
            return True
        except BinanceAPIException as e:
            logger.error(f"Cancel failed: {e}")
            return False

    def close_position(self, direction: str, quantity: float) -> Optional[dict]:
        side = "SELL" if direction == "LONG" else "BUY"
        try:
            self.cancel_all_orders()
            order = self.client.futures_create_order(
                symbol=self.symbol, side=side, type="MARKET",
                quantity=round(quantity, 3),
            )
            logger.info(f"Position closed: {side} {quantity:.3f}")
            return order
        except BinanceAPIException as e:
            logger.error(f"Close failed: {e}")
            return None

    def update_sl_tp(self, direction: str, quantity: float, new_sl: float, new_tp: float) -> bool:
        try:
            self.cancel_all_orders()
            sl = self.place_stop_loss(direction, quantity, new_sl)
            tp = self.place_take_profit(direction, quantity, new_tp)
            return bool(sl and tp)
        except Exception as e:
            logger.error(f"SL/TP update failed: {e}")
            return False
