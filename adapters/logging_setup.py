"""工具自身日志：写入 logs/logsop.log 并按大小轮转。"""

from __future__ import annotations

import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path

_LOGGER_NAME = "logsop"
_LEVELS = {
    "DEBUG": logging.DEBUG,
    "INFO": logging.INFO,
    "WARNING": logging.WARNING,
    "ERROR": logging.ERROR,
}


def setup_logging(
    root: Path,
    *,
    level: str = "INFO",
    max_bytes: int = 1_000_000,
    backups: int = 3,
    verbose: bool = False,
) -> logging.Logger:
    logger = logging.getLogger(_LOGGER_NAME)
    logger.setLevel(logging.DEBUG)
    if logger.handlers:
        return logger

    threshold = _LEVELS.get(str(level).upper(), logging.INFO)
    log_dir = Path(root) / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    formatter = logging.Formatter("%(asctime)s [%(levelname)s] %(message)s")

    file_handler = RotatingFileHandler(
        log_dir / "logsop.log",
        maxBytes=max(1024, max_bytes),
        backupCount=max(1, backups),
        encoding="utf-8",
    )
    file_handler.setLevel(threshold)
    file_handler.setFormatter(formatter)
    logger.addHandler(file_handler)

    if verbose:
        stream_handler = logging.StreamHandler()
        stream_handler.setLevel(threshold)
        stream_handler.setFormatter(formatter)
        logger.addHandler(stream_handler)

    return logger
