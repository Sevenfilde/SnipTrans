"""翻译层：Translator 协议、文本分块、责任链与通道工厂。

Provider 实现在同目录 google_free.py / baidu_api.py / ollama.py，
由 build_translator 按需延迟加载（保证未装 requests 的裸环境也能导入本包）。
"""
from __future__ import annotations

import logging
import re
from concurrent.futures import ThreadPoolExecutor
from typing import Callable, Protocol

logger = logging.getLogger("sniptrans.translate")


class TranslationError(RuntimeError):
    """翻译失败；message 必须是面向用户、可操作的中文提示。"""


class Translator(Protocol):
    name: str

    def translate(self, text: str, source: str = "auto", target: str = "zh-CN") -> str:
        ...


def map_units(translate_fn: Callable[[str], str], units: list[str], workers: int = 4) -> list[str]:
    """并发翻译多个单元，返回与 units 等长的译文列表（顺序保持）。"""
    if not units:
        return []
    with ThreadPoolExecutor(max_workers=max(1, min(workers, len(units)))) as pool:
        return list(pool.map(translate_fn, units))


# 在句末标点后切分（零宽断言，切出的片段拼接后与原文一致）
_SENTENCE_SPLIT = re.compile(r"(?<=[。．！?？!；;：:])")


def chunk_text(text: str, limit: int = 1500) -> list[str]:
    """把长文本按段落/句子边界切成不超过 limit 的块；空串返回 []；空行会被折叠。

    保证：每块长度 <= limit；各块按顺序拼接（段间以 \\n 连接）可还原原文。
    """
    text = (text or "").strip()
    if not text:
        return []
    if len(text) <= limit:
        return [text]
    chunks: list[str] = []
    for para in text.split("\n"):
        if not para:
            continue
        current = ""
        for seg in _SENTENCE_SPLIT.split(para):
            if not seg:
                continue
            if len(seg) > limit:
                # 超长单句按 limit 硬切
                if current:
                    chunks.append(current)
                    current = ""
                chunks.extend(seg[i:i + limit] for i in range(0, len(seg), limit))
                continue
            if current and len(current) + len(seg) > limit:
                chunks.append(current)
                current = seg
            else:
                current += seg
        if current:
            chunks.append(current)
    return chunks


class ChainTranslator:
    """责任链：按顺序尝试多个通道，成功即返回；全部失败抛 TranslationError。"""

    name = "chain"

    def __init__(self, translators: list[Translator]) -> None:
        self.translators = translators
        self.last_used: str | None = None

    def translate(self, text: str, source: str = "auto", target: str = "zh-CN") -> str:
        failures: list[str] = []
        for translator in self.translators:
            try:
                result = translator.translate(text, source, target)
            except Exception as exc:  # noqa: BLE001 —— 单通道失败不影响后续通道
                logger.warning("翻译通道 %s 失败：%s", translator.name, exc)
                failures.append(f"{translator.name}：{exc}")
                continue
            if result and result.strip():
                self.last_used = translator.name
                logger.info("翻译通道 %s 成功（原文 %s 字）", translator.name, len(text))
                return result
            failures.append(f"{translator.name}：返回为空")
        raise TranslationError("所有翻译通道均失败 —— " + "；".join(failures))

    def translate_units(self, units: list[str], source: str = "auto", target: str = "zh-CN") -> list[str]:
        """逐单元翻译：整批走第一个成功的通道（通道内并发）；全部通道失败抛异常。"""
        failures: list[str] = []
        for translator in self.translators:
            unit_fn = getattr(translator, "translate_units", None)

            def run(us: list[str], _t=translator, _uf=unit_fn) -> list[str]:
                if _uf is not None:
                    return _uf(us, source, target)
                return map_units(_t.translate, us, 4)

            try:
                results = run(units)
            except Exception as exc:  # noqa: BLE001
                logger.warning("翻译通道 %s 逐单元失败：%s", translator.name, exc)
                failures.append(f"{translator.name}：{exc}")
                continue
            if results and all(r and r.strip() for r in results):
                self.last_used = translator.name
                logger.info("翻译通道 %s 逐单元成功（%d 单元）", translator.name, len(units))
                return results
            failures.append(f"{translator.name}：存在空译文")
        raise TranslationError("所有翻译通道均失败 —— " + "；".join(failures))


# 通道注册表：build_translator 用 importlib 延迟加载，避免循环导入与可选依赖问题
_PROVIDER_CLASSES: dict[str, tuple[str, str]] = {
    "google_free": ("sniptrans.translate.google_free", "GoogleFreeTranslator"),
    "baidu": ("sniptrans.translate.baidu_api", "BaiduTranslator"),
    "ollama": ("sniptrans.translate.ollama", "OllamaTranslator"),
}


def build_translator(cfg: dict) -> Translator:
    """按配置构建翻译器。cfg 为完整配置 dict；translate.provider=="auto" 时用责任链。"""
    section = cfg.get("translate", {}) or {}

    def make(name: str) -> Translator:
        if name not in _PROVIDER_CLASSES:
            raise TranslationError(f"未知翻译通道：{name}（可选：{', '.join(_PROVIDER_CLASSES)}）")
        module_name, class_name = _PROVIDER_CLASSES[name]
        try:
            import importlib

            module = importlib.import_module(module_name)
        except ImportError as exc:
            raise TranslationError(f"通道 {name} 加载失败：{exc}") from exc
        return getattr(module, class_name)(section.get(name, {}) or {})

    provider = str(section.get("provider", "auto") or "auto")
    if provider == "auto":
        names = section.get("auto_chain") or ["google_free", "baidu", "ollama"]
        return ChainTranslator([make(name) for name in names])
    return make(provider)
