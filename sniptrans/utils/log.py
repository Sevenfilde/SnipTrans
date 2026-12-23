"""日志：控制台 + 滚动文件（logs/sniptrans.log）。"""
from __future__ import annotations

import logging
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path

from sniptrans.config import PROJECT_ROOT


def setup_logging(cfg: dict) -> logging.Logger:
    """按配置初始化 sniptrans 根 logger，返回它。重复调用会重建 handlers。"""
    section = cfg.get("log", {}) or {}
    level_name = str(section.get("level", "INFO")).upper()
    level = getattr(logging, level_name, logging.INFO)
    logger = logging.getLogger("sniptrans")
    logger.setLevel(level)
    logger.handlers.clear()
    fmt = logging.Formatter("%(asctime)s %(levelname)-5s [%(name)s] %(message)s")

    console = logging.StreamHandler(sys.stderr) if sys.stderr is not None else None
    # pythonw（无控制台）下 sys.stderr 为 None：只保留文件日志
    if console is not None:
        console.setFormatter(fmt)
        logger.addHandler(console)

    log_dir = PROJECT_ROOT / str(section.get("dir", "logs"))
    try:
        log_dir.mkdir(parents=True, exist_ok=True)
        file_handler = RotatingFileHandler(
            log_dir / "sniptrans.log",
            maxBytes=int(section.get("max_bytes", 1_048_576)),
            backupCount=int(section.get("backups", 3)),
            encoding="utf-8",
        )
        file_handler.setFormatter(fmt)
        logger.addHandler(file_handler)
    except OSError:
        logger.warning("日志文件不可写，仅输出到控制台")
    return logger
