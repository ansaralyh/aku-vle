"""Log important actions to the terminal and to logs/automation.log."""

from __future__ import annotations

import logging
from logging.handlers import RotatingFileHandler

from config import load_config


def setup_logging() -> logging.Logger:
    cfg = load_config()
    cfg.log_dir.mkdir(parents=True, exist_ok=True)
    logger = logging.getLogger("aku")
    logger.setLevel(logging.INFO)
    logger.propagate = False
    if logger.handlers:
        return logger

    formatter = logging.Formatter(
        "%(asctime)s  %(levelname)s  %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    file_handler = RotatingFileHandler(
        cfg.log_dir / "automation.log",
        maxBytes=2_000_000,
        backupCount=3,
        encoding="utf-8",
    )
    file_handler.setFormatter(formatter)
    stream = logging.StreamHandler()
    stream.setFormatter(formatter)
    logger.addHandler(file_handler)
    logger.addHandler(stream)
    return logger
