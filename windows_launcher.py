"""Entry point for the standalone Windows dashboard."""

import logging
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path

import mars_lcd


def main():
    log_dir = Path(os.environ["LOCALAPPDATA"]) / "MarsLCD"
    log_dir.mkdir(parents=True, exist_ok=True)
    handler = RotatingFileHandler(log_dir / "mars-lcd.log", maxBytes=1_000_000, backupCount=2, encoding="utf-8")
    logging.basicConfig(
        handlers=[handler], level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
    )
    try:
        return mars_lcd.main(["dashboard", "--warmup-seconds", "12"])
    except Exception:
        logging.exception("The Mars LCD dashboard stopped unexpectedly")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
