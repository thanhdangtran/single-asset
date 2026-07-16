"""
Configuration — V2.1
All constants, thresholds, weights, and feature parameters.
Zero magic numbers in codebase.
"""

import os
from dotenv import load_dotenv

load_dotenv()

# ══════════════════════════════════════════════════
# API Keys
# ══════════════════════════════════════════════════
BINANCE_API_KEY = os.getenv("BINANCE_API_KEY", "")
BINANCE_API_SECRET = os.getenv("BINANCE_API_SECRET", "")
TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "")
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "")

# ══════════════════════════════════════════════════
# Asset & Timeframes
# ══════════════════════════════════════════════════
SYMBOL = "BTCUSDT"
BASE_ASSET = "BTC"
TF_PRIMARY = "1h"
TF_TREND_FILTER = "4h"
KLINE_LIMIT = 150  # Candles to fetch per TF
EVAL_INTERVAL_MINUTES = 15  # Evaluation every 15 min (entry scan)

# ══════════════════════════════════════════════════
# Trading Mode
# ══════════════════════════════════════════════════
TRADING_MODE = os.getenv("TRADING_MODE", "paper")  # "paper" | "live"

# ══════════════════════════════════════════════════
# Indicator Parameters (Feature Store)
# ══════════════════════════════════════════════════
EMA_FAST = 21
EMA_SLOW = 55
ADX_PERIOD = 14
ATR_PERIOD = 14
BB_PERIOD = 20
BB_STD = 2.0
RSI_PERIOD = 14
VWAP_PERIOD = 20
VOLUME_AVG_PERIOD = 20
OBV_LOOKBACK = 14
ATR_PERCENTILE_WINDOW = 100
BB_PERCENTILE_WINDOW = 100

# ══════════════════════════════════════════════════
# Regime Detection
# ══════════════════════════════════════════════════
REGIME_ADX_TRENDING = 25      # ADX > this → TRENDING
REGIME_ADX_RANGING = 20       # ADX < this → RANGING
REGIME_EMA_SPREAD_MIN = 0.003 # 0.3% min EMA spread for TRENDING
REGIME_ATR_HIGH_PCT = 80      # ATR percentile > this → VOLATILE
REGIME_ATR_LOW_PCT = 15       # ATR percentile < this → QUIET
REGIME_BB_LOW_PCT = 15        # BB width percentile < this → QUIET
REGIME_OI_DROP_LIQUIDATION = 0.05  # 5% OI drop → LIQUIDATION flag
REGIME_ATR_SPIKE_LIQUIDATION = 2.0 # ATR > 2× avg → LIQUIDATION flag
REGIME_FUNDING_EXTREME = 0.0003    # |funding| > 0.03% → FUNDING_EXTREME flag
REGIME_CONFIDENCE_FALLBACK = 0.5   # Below this → fallback to RANGING

# ══════════════════════════════════════════════════
# Adaptive Thresholds (per regime)
# ══════════════════════════════════════════════════
THRESHOLD_BY_REGIME = {
    "TRENDING": 0.35,
    "RANGING": 0.55,
    "VOLATILE": 0.60,
    "QUIET": 1.00,  # Effectively skip
}

# ══════════════════════════════════════════════════
# Regime → Factor Weight Matrix
# ══════════════════════════════════════════════════
REGIME_WEIGHTS = {
    "TRENDING":  {"trend": 1.5, "momentum": 1.2, "positioning": 0.8, "mean_reversion": 0.3},
    "RANGING":   {"trend": 0.3, "momentum": 0.8, "positioning": 1.0, "mean_reversion": 1.5},
    "VOLATILE":  {"trend": 0.8, "momentum": 0.5, "positioning": 1.0, "mean_reversion": 0.5},
    "QUIET":     {"trend": 0.0, "momentum": 0.0, "positioning": 0.0, "mean_reversion": 0.0},
}

# Event flag modifiers (multiplicative on top of base weights)
FUNDING_EXTREME_POSITIONING_BOOST = 1.5

# ══════════════════════════════════════════════════
# Edge Classification
# ══════════════════════════════════════════════════
EDGE_HIGH = 0.70
EDGE_MEDIUM = 0.50

# ══════════════════════════════════════════════════
# Risk Management — Adaptive Leverage
# ══════════════════════════════════════════════════
INITIAL_EQUITY = 50.0
RISK_PER_TRADE = 0.02         # 2% equity per trade (before scaling)
MAX_LEVERAGE = 5              # Hard cap — never exceed

# Leverage Matrix: EDGE × REGIME
LEVERAGE_BY_EDGE = {
    "HIGH":   3,    # High confidence → aggressive
    "MEDIUM": 2,    # Medium → moderate
    "LOW":    1,    # Low → conservative
}

REGIME_LEVERAGE_MULTIPLIER = {
    "TRENDING":  1.2,   # Trending → boost (clear momentum)
    "RANGING":   0.8,   # Ranging → reduce (whipsaw risk)
    "VOLATILE":  0.6,   # Volatile → reduce heavily
    "QUIET":     0.0,   # Quiet → skip (regime filter handles)
}

# Risk per trade also scales by edge quality
RISK_SCALE_BY_EDGE = {
    "HIGH":   1.5,   # 2% × 1.5 = 3% risk
    "MEDIUM": 1.0,   # 2% × 1.0 = 2% risk
    "LOW":    0.5,   # 2% × 0.5 = 1% risk
}

SL_ATR_MULTIPLIER = 1.0       # SL = 1 × ATR
TP_ATR_MULTIPLIER = 1.5       # TP = 1.5 × ATR
MILESTONE_ATR_STEP = 1.0      # Dynamic TP step
MIN_TRADE_VALUE = 5.0          # Minimum $5 USDT

# ══════════════════════════════════════════════════
# Structural Filters
# ══════════════════════════════════════════════════
DAILY_LOSS_LIMIT = 0.04       # 4% equity daily loss limit
MAX_CONSECUTIVE_LOSSES = 3
COOLDOWN_HOURS = 4
MAX_TRADES_PER_DAY = 3
MIN_VOLATILITY_PCT = 0.003    # ATR must be > 0.3% of price

# ══════════════════════════════════════════════════
# Signal Confirmation (Live mode)
# ══════════════════════════════════════════════════
CONFIRM_TIMEOUT_SECONDS = 300  # 5 minutes
PRICE_INVALIDATION_ATR = 0.5   # Cancel if price moves > 0.5 ATR
REVERSAL_THRESHOLD = 0.3       # Close if opposing confidence > 0.3

# ══════════════════════════════════════════════════
# Research
# ══════════════════════════════════════════════════
MIN_TRADES_FOR_RECOMMENDATION = 30

# ══════════════════════════════════════════════════
# Database
# ══════════════════════════════════════════════════
DATABASE_URL = os.getenv("DATABASE_URL", "sqlite:///trading_system.db")

# ══════════════════════════════════════════════════
# Logging
# ══════════════════════════════════════════════════
LOG_LEVEL = os.getenv("LOG_LEVEL", "INFO")
LOG_FORMAT = "%(asctime)s | %(name)-20s | %(levelname)-5s | %(message)s"
