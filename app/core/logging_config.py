from __future__ import annotations

import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path

from app.core.config import LoggingConfig


def setup_logging(cfg: LoggingConfig) -> logging.Logger:
    Path(cfg.file_path).parent.mkdir(parents=True, exist_ok=True)

    formatter = logging.Formatter(
        "%(asctime)s [%(levelname)s] %(name)s: %(message)s", datefmt="%Y-%m-%d %H:%M:%S"
    )

    file_handler = RotatingFileHandler(
        cfg.file_path, maxBytes=cfg.rotate_bytes, backupCount=cfg.backups, encoding="utf-8"
    )
    file_handler.setFormatter(formatter)

    console_handler = logging.StreamHandler()
    console_handler.setFormatter(formatter)
    # Keep verbose details in the log file, but keep console clean unless warning/error.
    console_handler.setLevel(logging.WARNING)

    logger = logging.getLogger("automation")
    logger.setLevel(cfg.level.upper())
    logger.addHandler(file_handler)
    logger.addHandler(console_handler)
    logger.propagate = False

    return logger
