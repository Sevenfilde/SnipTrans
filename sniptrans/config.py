"""配置：默认值、加载与保存（config.json，首次运行自动生成）。"""
from __future__ import annotations

import copy
import json
import logging
import sys
from pathlib import Path
from typing import Any

logger = logging.getLogger("sniptrans.config")

# 项目根 = sniptrans/ 包的上一层（OCR/）；打包成 exe 后 = exe 所在目录（exe 放在项目根）
if getattr(sys, "frozen", False):
    PROJECT_ROOT = Path(sys.executable).resolve().parent
else:
    PROJECT_ROOT = Path(__file__).resolve().parent.parent

DEFAULT_CONFIG: dict[str, Any] = {
    "hotkey": {
        "enabled": True,
        "translate_clipboard": "ctrl+alt+t",
    },
    "ocr": {
        "engine": "rapidocr",
        "min_score": 0.5,
        "det_max_side": 1920,
        "warmup": True,
    },
    "translate": {
        "provider": "auto",
        "source_lang": "auto",
        "target_lang": "zh-CN",
        "auto_chain": ["google_free", "baidu", "ollama"],
        "google_free": {
            "endpoint": "https://translate.googleapis.com/translate_a/single",
            "timeout": 10,
        },
        "baidu": {
            "appid": "",
            "secret": "",
            "endpoint": "https://fanyi.baidu.com/api/trans/vip/translate",
            "timeout": 10,
        },
        "ollama": {
            "host": "http://127.0.0.1:11434",
            "model": "qwen2.5:7b",
            "timeout": 60,
        },
    },
    "result": {
        "auto_copy_translation": False,
    },
    "log": {
        "level": "INFO",
        "dir": "logs",
        "max_bytes": 1048576,
        "backups": 3,
    },
}


def deep_merge(base: dict, override: dict) -> dict:
    """递归合并，override 优先；返回新 dict，不改动入参。"""
    merged = copy.deepcopy(base)
    for key, value in (override or {}).items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = deep_merge(merged[key], value)
        else:
            merged[key] = copy.deepcopy(value)
    return merged


class Config:
    """配置对象：cfg["translate"] 取段；cfg.get("translate.target_lang") 点路径取值。"""

    def __init__(self, data: dict, path: Path) -> None:
        self.data = data
        self.path = path

    @classmethod
    def load(cls, path: str | Path | None = None) -> "Config":
        cfg_path = Path(path) if path else PROJECT_ROOT / "config.json"
        data = copy.deepcopy(DEFAULT_CONFIG)
        if cfg_path.exists():
            try:
                user_data = json.loads(cfg_path.read_text(encoding="utf-8"))
                if isinstance(user_data, dict):
                    data = deep_merge(data, user_data)
            except (OSError, ValueError) as exc:
                logger.warning("配置文件解析失败，使用默认配置：%s", exc)
                # 自愈：备份坏文件为 config.json.broken，重写一份合法默认配置，
                # 避免用户手改出错后永久卡在"静默回退"里（改配置请保持 JSON 格式）
                try:
                    broken = cfg_path.with_suffix(".json.broken")
                    broken.write_text(cfg_path.read_text(encoding="utf-8"), encoding="utf-8")
                    cfg_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
                    logger.warning("原配置已备份为 %s，已重新生成合法配置", broken.name)
                except OSError:
                    pass
        else:
            # 首次运行生成默认配置，方便用户直接改文件（零 UI 的"设置"）
            try:
                cfg_path.parent.mkdir(parents=True, exist_ok=True)
                cfg_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
                logger.info("已生成默认配置：%s", cfg_path)
            except OSError as exc:
                logger.warning("默认配置写入失败：%s", exc)
        return cls(data, cfg_path)

    def save(self) -> None:
        self.path.write_text(json.dumps(self.data, ensure_ascii=False, indent=2), encoding="utf-8")

    def get(self, dotted: str, default: Any = None) -> Any:
        node: Any = self.data
        for part in dotted.split("."):
            if not isinstance(node, dict) or part not in node:
                return default
            node = node[part]
        return node

    def __getitem__(self, key: str) -> Any:
        return self.data[key]
