"""
BTCUSDT Single-Asset Quant Trading System — V2.1
Entry point.
"""

import asyncio
import argparse
import logging
import sys

import config


def setup_logging():
    # Force UTF-8 for console on Windows (cp1252 can't handle emoji)
    console_handler = logging.StreamHandler(
        open(sys.stdout.fileno(), mode='w', encoding='utf-8', closefd=False)
    )
    file_handler = logging.FileHandler("trading.log", encoding="utf-8")

    logging.basicConfig(
        level=getattr(logging, config.LOG_LEVEL),
        format=config.LOG_FORMAT,
        handlers=[console_handler, file_handler],
    )


def main():
    parser = argparse.ArgumentParser(
        description="BTCUSDT Quant Trading System V2.1"
    )
    parser.add_argument(
        "--mode", choices=["paper", "live"], default="paper",
        help="Trading mode (default: paper)",
    )
    args = parser.parse_args()

    setup_logging()
    logger = logging.getLogger(__name__)

    logger.info(f"Starting in {args.mode} mode...")

    from core.engine import TradingEngine
    engine = TradingEngine(mode=args.mode)

    try:
        asyncio.run(engine.start())
    except KeyboardInterrupt:
        logger.info("Interrupted by user")
    except Exception as e:
        logger.error(f"Fatal error: {e}", exc_info=True)
        sys.exit(1)


if __name__ == "__main__":
    main()
