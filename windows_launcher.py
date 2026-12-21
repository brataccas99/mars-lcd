"""Entry point for the standalone Mars LCD desktop application."""

import argparse
import logging
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path
import sys

def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--background", action="store_true", help="start in the Windows system tray")
    parser.add_argument("--preview-only", action="store_true", help="open controls without connecting a display")
    args = parser.parse_args(argv)
    log_dir = Path(os.environ["LOCALAPPDATA"]) / "MarsLCD"
    log_dir.mkdir(parents=True, exist_ok=True)
    handler = RotatingFileHandler(log_dir / "mars-lcd.log", maxBytes=1_000_000, backupCount=2, encoding="utf-8")
    logging.basicConfig(
        handlers=[handler], level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
    )
    try:
        import desktop
        from windows_startup import StartupShortcut

        startup = StartupShortcut(sys.executable) if getattr(sys, "frozen", False) else None
        return desktop.run(log_dir / "settings.json", background=args.background, preview_only=args.preview_only,
                           startup=startup)
    except Exception:
        logging.exception("The Mars LCD dashboard stopped unexpectedly")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
