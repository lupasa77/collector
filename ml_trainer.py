from __future__ import annotations

import argparse
import logging
import time

from config import setup_logging
from ml_config import load_ml_config
from ml_pipeline import run_training_cycle

LOGGER = logging.getLogger("ibex-self-learning")


def main() -> None:
    parser = argparse.ArgumentParser(description="IBEX self-learning trainer")
    parser.add_argument(
        "--once",
        action="store_true",
        help="Run one training cycle and exit.",
    )
    args = parser.parse_args()

    config = load_ml_config()
    setup_logging(config.base_config.log_level)

    LOGGER.info(
        "Self-learning trainer started with interval=%ss, table=%s, target=%s",
        config.retrain_interval_seconds,
        config.table_name,
        config.target_field,
    )

    if args.once:
        run_training_cycle(config)
        return

    while True:
        try:
            run_training_cycle(config)
        except Exception:
            LOGGER.exception("Self-learning cycle failed.")
        time.sleep(config.retrain_interval_seconds)


if __name__ == "__main__":
    main()
