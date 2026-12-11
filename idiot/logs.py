"""Logging to the console and to logs/bot.log."""

import logging
from logging.handlers import RotatingFileHandler

from idiot import ROOT

LOG_PATH = ROOT / "logs" / "bot.log"


def setup() -> None:
    LOG_PATH.parent.mkdir(exist_ok=True)
    logging.basicConfig(level=logging.INFO)

    # 10 MB per file, 5 old ones kept, so the log can't eat the disk.
    handler = RotatingFileHandler(LOG_PATH, maxBytes=10_000_000, backupCount=5, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)-8s %(name)s: %(message)s"))
    logging.getLogger().addHandler(handler)

    # Logs a line on every moderation check, which is most of the log.
    logging.getLogger("google_genai").setLevel(logging.WARNING)
