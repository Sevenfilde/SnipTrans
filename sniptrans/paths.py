"""运行时文件位置：日志目录、PID 文件（主程序与启动器共用）。"""
from __future__ import annotations

from sniptrans.config import PROJECT_ROOT

LOG_DIR = PROJECT_ROOT / "logs"
PID_FILE = LOG_DIR / "sniptrans.pid"
APP_LOG_FILE = LOG_DIR / "sniptrans.log"
CONFIG_FILE = PROJECT_ROOT / "config.json"
