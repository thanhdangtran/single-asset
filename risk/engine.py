"""
Risk Engine — V2.1 Layer ⑦
Position sizing, SL/TP, dynamic milestones, vol scaling.
Can REJECT a trade if exposure/min-trade checks fail.
"""

import logging
from dataclasses import dataclass
from typing import Optional

import config
from strategy.decision import Decision

logger = logging.getLogger(__name__)


@dataclass
class TradeSetup:
    """Calculated trade parameters ready for execution."""
    direction: str
    entry_price: float
    position_size: float      # BTC
    position_value: float     # USDT
    sl_price: float
    tp_price: float
    atr: float
    risk_amount: float        # Actual $ at risk
    size_scale: float         # Vol scaling applied
    effective_leverage: float = 1.0  # Adaptive leverage used
    edge: str = ""                   # Edge quality
    regime: str = ""                 # Market regime
    rejected: bool = False
    reject_reason: str = ""


@dataclass
class MilestoneUpdate:
    """Result of milestone check."""
    milestone_reached: int
    new_sl: float
    new_tp: float
    locked_profit_atr: float
    changed: bool


class RiskEngine:
    """
    Position sizing with volatility scaling and trade validation.
    """

    def __init__(self, equity: float = None):
        self._equity = equity or config.INITIAL_EQUITY

    @property
    def equity(self) -> float:
        return self._equity

    @equity.setter
    def equity(self, value: float):
        self._equity = value

    def evaluate(self, decision: Decision, entry_price: float, atr: float) -> TradeSetup:
        """
        Calculate trade setup with adaptive leverage from decision.

        Leverage = LEVERAGE_BY_EDGE[edge] × REGIME_LEVERAGE_MULTIPLIER[regime]
        Risk = equity × RISK_PER_TRADE × RISK_SCALE_BY_EDGE[edge] × vol_scale

        Args:
            decision: Decision engine output (contains edge, regime, vol_context)
            entry_price: Current price
            atr: ATR from features

        Returns:
            TradeSetup (may have rejected=True)
        """
        if decision.direction == "NO_EDGE":
            return TradeSetup(
                direction="NO_EDGE", entry_price=entry_price,
                position_size=0, position_value=0,
                sl_price=0, tp_price=0, atr=atr, risk_amount=0,
                size_scale=0, rejected=True, reject_reason="NO_EDGE",
            )

        direction = decision.direction
        edge = decision.edge
        regime = decision.regime
        size_scale = decision.vol_context.size_scale

        # ── Adaptive Leverage ──
        base_leverage = config.LEVERAGE_BY_EDGE.get(edge, 1)
        regime_mult = config.REGIME_LEVERAGE_MULTIPLIER.get(regime, 0.8)
        effective_leverage = base_leverage * regime_mult
        effective_leverage = min(effective_leverage, config.MAX_LEVERAGE)
        effective_leverage = max(effective_leverage, 1.0)  # Floor at 1x

        # ── Adaptive Risk ──
        risk_scale = config.RISK_SCALE_BY_EDGE.get(edge, 1.0)
        base_risk = self._equity * config.RISK_PER_TRADE * risk_scale
        adjusted_risk = base_risk * size_scale

        # ── Position Sizing ──
        position_size = adjusted_risk / atr if atr > 0 else 0
        position_value = position_size * entry_price

        # ── Exposure Control (cap by effective leverage) ──
        max_value = self._equity * effective_leverage
        if position_value > max_value:
            position_size = max_value / entry_price
            position_value = max_value
            adjusted_risk = position_size * atr

        # Min trade value check
        if position_value < config.MIN_TRADE_VALUE:
            return TradeSetup(
                direction=direction, entry_price=entry_price,
                position_size=position_size, position_value=position_value,
                sl_price=0, tp_price=0, atr=atr, risk_amount=adjusted_risk,
                size_scale=size_scale, effective_leverage=effective_leverage,
                edge=edge, regime=regime,
                rejected=True,
                reject_reason=f"Value ${position_value:.2f} < min ${config.MIN_TRADE_VALUE}",
            )

        # ── SL/TP ──
        sl_distance = atr * config.SL_ATR_MULTIPLIER
        tp_distance = atr * config.TP_ATR_MULTIPLIER

        if direction == "LONG":
            sl_price = entry_price - sl_distance
            tp_price = entry_price + tp_distance
        else:
            sl_price = entry_price + sl_distance
            tp_price = entry_price - tp_distance

        setup = TradeSetup(
            direction=direction,
            entry_price=round(entry_price, 2),
            position_size=round(position_size, 6),
            position_value=round(position_value, 2),
            sl_price=round(sl_price, 2),
            tp_price=round(tp_price, 2),
            atr=round(atr, 2),
            risk_amount=round(adjusted_risk, 2),
            size_scale=round(size_scale, 2),
            effective_leverage=round(effective_leverage, 1),
            edge=edge,
            regime=regime,
        )

        logger.info(
            f"Trade setup: {direction} | Edge: {edge} | Regime: {regime} | "
            f"Leverage: {effective_leverage:.1f}x "
            f"(base={base_leverage} × regime={regime_mult}) | "
            f"Entry: {entry_price:.2f} | "
            f"Size: {position_size:.6f} BTC (${position_value:.2f}) | "
            f"SL: {sl_price:.2f} | TP: {tp_price:.2f} | "
            f"Risk: ${adjusted_risk:.2f} (scale: {size_scale}, risk_mult: {risk_scale})"
        )

        return setup

    def check_milestone(
        self, current_price: float, entry_price: float,
        direction: str, atr: float, current_milestone: int,
    ) -> MilestoneUpdate:
        """Check if price has reached a new ATR milestone."""
        if direction == "LONG":
            profit_distance = current_price - entry_price
        else:
            profit_distance = entry_price - current_price

        profit_atrs = profit_distance / atr if atr > 0 else 0
        new_milestone = max(0, int(profit_atrs / config.MILESTONE_ATR_STEP))

        if new_milestone <= current_milestone:
            return MilestoneUpdate(
                milestone_reached=current_milestone,
                new_sl=self._calc_sl(entry_price, direction, atr, current_milestone),
                new_tp=self._calc_tp(entry_price, direction, atr, current_milestone),
                locked_profit_atr=max(current_milestone - 1, 0) * config.MILESTONE_ATR_STEP,
                changed=False,
            )

        new_sl = self._calc_sl(entry_price, direction, atr, new_milestone)
        new_tp = self._calc_tp(entry_price, direction, atr, new_milestone)
        locked = max(new_milestone - 1, 0) * config.MILESTONE_ATR_STEP

        logger.info(
            f"🔼 Milestone {new_milestone} | "
            f"SL: {new_sl:.2f} | TP: {new_tp:.2f} | Locked: {locked:.1f} ATR"
        )

        return MilestoneUpdate(
            milestone_reached=new_milestone,
            new_sl=round(new_sl, 2),
            new_tp=round(new_tp, 2),
            locked_profit_atr=locked,
            changed=True,
        )

    def _calc_sl(self, entry, direction, atr, milestone):
        if milestone == 0:
            offset = -config.SL_ATR_MULTIPLIER * atr
        else:
            offset = (milestone - 1) * config.MILESTONE_ATR_STEP * atr
        return entry + offset if direction == "LONG" else entry - offset

    def _calc_tp(self, entry, direction, atr, milestone):
        offset = (milestone + config.TP_ATR_MULTIPLIER) * atr
        return entry + offset if direction == "LONG" else entry - offset

    def check_sl_tp_hit(
        self, price: float, sl: float, tp: float, direction: str,
    ) -> Optional[str]:
        """Returns 'SL', 'TP', or None."""
        if direction == "LONG":
            if price <= sl:
                return "SL"
            if price >= tp:
                return "TP"
        else:
            if price >= sl:
                return "SL"
            if price <= tp:
                return "TP"
        return None

    def check_price_invalidation(
        self, current_price: float, signal_price: float, atr: float,
    ) -> bool:
        """True if price moved > 0.5 ATR from signal."""
        return abs(current_price - signal_price) > atr * config.PRICE_INVALIDATION_ATR

    def update_equity(self, pnl: float):
        self._equity += pnl
        logger.info(f"Equity: ${self._equity:.2f} (P/L: {pnl:+.2f})")
