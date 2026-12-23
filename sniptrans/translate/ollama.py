"""Ollama 本地离线翻译通道：无需联网，需本地已 pull 翻译模型。

requests 仅在 translate() 内延迟导入；模块顶部只依赖标准库。
"""
from __future__ import annotations

import logging

from sniptrans.translate import TranslationError, chunk_text, map_units

logger = logging.getLogger("sniptrans.translate.ollama")

_DEFAULT_HOST = "http://127.0.0.1:11434"
_DEFAULT_MODEL = "qwen2.5:7b"
_DEFAULT_TIMEOUT = 60
_CHUNK_LIMIT = 4000


def SYSTEM_PROMPT(source: str, target: str) -> str:
    """构造系统提示词；source=="auto" 时源语言写“其原始语言”。"""
    src = "其原始语言" if source == "auto" else source
    return (
        f"你是翻译引擎。把用户文本从{src}翻译成{target}，"
        "只输出译文本身，不解释、不加前后缀，保留原有换行与格式。"
    )


def parse_ollama_response(data: dict) -> str:
    """纯函数：取 data["message"]["content"]；缺失或类型不符抛 TranslationError。"""
    content = None
    if isinstance(data, dict):
        message = data.get("message")
        if isinstance(message, dict):
            content = message.get("content")
    if not isinstance(content, str):
        raise TranslationError("Ollama 响应格式异常")
    return content


class OllamaTranslator:
    """Ollama 通道翻译器：POST /api/chat，非流式，temperature=0。"""

    name = "ollama"
    unit_workers = 3  # 本地推理，并发过高反而互相抢占

    def __init__(self, cfg: dict) -> None:
        cfg = cfg or {}
        self._host: str = str(cfg.get("host") or _DEFAULT_HOST).rstrip("/")
        self._model: str = str(cfg.get("model") or _DEFAULT_MODEL)
        try:
            self._timeout: float = float(cfg.get("timeout") or _DEFAULT_TIMEOUT)
        except (TypeError, ValueError):
            self._timeout = float(_DEFAULT_TIMEOUT)

    def translate(self, text: str, source: str = "auto", target: str = "zh-CN") -> str:
        """逐块请求 Ollama /api/chat，各块译文 strip 后以换行连接。"""
        import requests  # 延迟导入：保证未装 requests 的环境也能导入本模块

        url = f"{self._host}/api/chat"
        system_prompt = SYSTEM_PROMPT(source, target)
        results: list[str] = []
        for chunk in chunk_text(text, _CHUNK_LIMIT):
            payload = {
                "model": self._model,
                "stream": False,
                "options": {"temperature": 0},
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": chunk},
                ],
            }
            try:
                resp = requests.post(url, json=payload, timeout=self._timeout)
                resp.raise_for_status()
                data = resp.json()
            except Exception as exc:  # noqa: BLE001 —— 网络/HTTP/JSON 异常统一包装
                # 只记异常类型：requests 的异常消息可能含 URL/请求体，原文不该进日志
                logger.warning("Ollama 通道连接失败（%s）", type(exc).__name__)
                raise TranslationError(
                    f"Ollama 通道连接失败：请确认本地 Ollama 已运行（{self._host}）"
                    f"且已 pull 模型 {self._model}"
                ) from exc
            content = parse_ollama_response(data).strip()
            if content:  # 空块跳过
                results.append(content)
        return "\n".join(results)

    def translate_units(self, units: list[str], source: str = "auto", target: str = "zh-CN") -> list[str]:
        """逐单元并发翻译（用于原文↔译文精确对齐），顺序与 units 一致。"""
        return map_units(self.translate, units, self.unit_workers)
