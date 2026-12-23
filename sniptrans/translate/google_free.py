"""Google 免费翻译通道：translate_a/single 接口，无需 API key，默认首选。

requests 仅在 translate() 内延迟导入——未安装 requests 的环境
仍可导入本模块并单测解析纯函数 parse_google_response。
"""
from __future__ import annotations

import logging

from sniptrans.translate import TranslationError, chunk_text, map_units

logger = logging.getLogger("sniptrans.translate.google_free")

_DEFAULT_ENDPOINT = "https://translate.googleapis.com/translate_a/single"
_DEFAULT_TIMEOUT = 10
_CHUNK_LIMIT = 1200
_USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) SnipTrans/0.1"


def parse_google_response(data: list) -> str:
    """纯函数：解析 Google 返回的分句结构，拼出完整译文。

    data[0] 为分句列表，每项形如 [translated, original, None, ...]；
    逐项取非空 str 的 item[0] 直接拼接（句界已由 Google 切好，无需补空格）。
    顶层结构不符抛 TranslationError；data[0] 为空列表时返回空串（由调用方跳过空块）。
    """
    if not isinstance(data, list) or not data or not isinstance(data[0], list):
        raise TranslationError("Google 响应解析失败")
    parts: list[str] = []
    for item in data[0]:
        if isinstance(item, (list, tuple)) and item and isinstance(item[0], str) and item[0]:
            parts.append(item[0])
    return "".join(parts)


class GoogleFreeTranslator:
    """Google 免费通道翻译器。"""

    name = "google_free"
    unit_workers = 4  # 逐单元并发数

    def __init__(self, cfg: dict) -> None:
        cfg = cfg or {}
        self._endpoint: str = str(cfg.get("endpoint") or _DEFAULT_ENDPOINT)
        try:
            self._timeout: float = float(cfg.get("timeout") or _DEFAULT_TIMEOUT)
        except (TypeError, ValueError):
            self._timeout = float(_DEFAULT_TIMEOUT)

    def translate(self, text: str, source: str = "auto", target: str = "zh-CN") -> str:
        """逐块请求 Google 免费接口，各块译文以换行连接。"""
        import requests  # 延迟导入：保证未装 requests 的环境也能导入本模块

        sl = (source or "").strip() or "auto"
        tl = (target or "").strip() or "zh-CN"
        results: list[str] = []
        for chunk in chunk_text(text, _CHUNK_LIMIT):
            try:
                resp = requests.get(
                    self._endpoint,
                    params={"client": "gtx", "sl": sl, "tl": tl, "dt": "t", "q": chunk},
                    headers={"User-Agent": _USER_AGENT},
                    timeout=self._timeout,
                )
                resp.raise_for_status()
                data = resp.json()
            except Exception as exc:  # noqa: BLE001 —— 网络/HTTP/JSON 异常统一包装
                # 只记异常类型：requests 的异常消息含完整 URL，而 URL 的 q= 参数就是截图原文
                logger.warning("Google 免费通道请求失败（%s）", type(exc).__name__)
                raise TranslationError(
                    f"Google 免费通道请求失败（{type(exc).__name__}）。大陆网络常不可直连："
                    "可在 config.json 将 translate.provider 改为 \"baidu\" 或 \"ollama\""
                ) from exc
            translated = parse_google_response(data)
            if translated.strip():  # 空块跳过
                results.append(translated)
        return "\n".join(results)

    def translate_units(self, units: list[str], source: str = "auto", target: str = "zh-CN") -> list[str]:
        """逐单元并发翻译（用于原文↔译文精确对齐），顺序与 units 一致。"""
        return map_units(self.translate, units, self.unit_workers)
