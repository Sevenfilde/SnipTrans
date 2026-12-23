"""翻译管线：图像 → OCR → 翻译（同步执行；线程与 UI 调度由 app 负责）。"""
from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass, field

from PIL import Image

from sniptrans.align import segments_from_units, split_units
from sniptrans.config import Config
from sniptrans.ocr import OcrError, OcrResult, create_engine
from sniptrans.translate import TranslationError, build_translator

logger = logging.getLogger("sniptrans.pipeline")


@dataclass
class PipelineResult:
    """管线结果；error 为空且 ok=True 才算成功。

    unit_spans：逐单元翻译时每个单元在原文中的区间——
    结果卡片据此建立"原文选中 → 译文对应高亮"的精确映射。
    """

    ok: bool
    ocr_text: str = ""
    translation: str = ""
    provider: str = ""
    elapsed: float = 0.0
    ocr_elapsed: float = 0.0
    error: str = ""
    image_size: tuple[int, int] = (0, 0)
    unit_spans: list[tuple[int, int]] = field(default_factory=list)


class TranslatePipeline:
    """图像 → OCR → 翻译。懒加载引擎与翻译器，避免启动耗时。

    预热：warmup() 在后台加载 OCR 引擎并用小图跑一次推理，吸收 onnxruntime
    导入（本机实测约 15s，安全软件扫描 DLL 所致）与首次推理的开销，使用户的
    第一次翻译不再等待。引擎创建与预热互斥，不会重复加载。
    """

    def __init__(self, cfg: Config) -> None:
        self.cfg = cfg
        self._engine = None
        self._translator = None
        self._ocr_lock = threading.Lock()
        self._warmed = False

    def _ensure_ocr(self):
        with self._ocr_lock:
            if self._engine is None:
                self._engine = create_engine(self.cfg["ocr"])
            return self._engine

    def _ensure_translator(self):
        if self._translator is None:
            self._translator = build_translator(self.cfg.data)
        return self._translator

    def ensure_translator(self):
        """公开翻译器（供"选中即译"等扩展功能复用，懒加载）。"""
        return self._ensure_translator()

    @property
    def is_warm(self) -> bool:
        """OCR 引擎已加载且已完成过一次推理（用户无需再等模型加载）。"""
        return self._warmed

    def warmup(self) -> float:
        """后台预热 OCR：加载引擎 + 小图推理一次。返回耗时（秒）；失败抛异常由调用方记录。"""
        started = time.perf_counter()
        engine = self._ensure_ocr()
        engine.recognize(Image.new("RGB", (64, 32), "white"))
        self._warmed = True
        elapsed = time.perf_counter() - started
        logger.info("OCR 预热完成（%.1fs）：之后的翻译不再等待模型加载", elapsed)
        return elapsed

    def run(self, image: Image.Image) -> PipelineResult:
        # perf_counter：单调且高精度（monotonic 在 Windows 上约 15ms 粒度，快路径会测出 0）
        started = time.perf_counter()
        result = PipelineResult(ok=False, image_size=tuple(image.size))

        # 1) OCR（本地推理）
        try:
            engine = self._ensure_ocr()
        except OcrError as exc:
            result.error = str(exc)
            return result
        except Exception as exc:  # noqa: BLE001
            logger.exception("OCR 引擎初始化失败")
            result.error = f"OCR 引擎初始化失败：{exc}"
            return result

        try:
            ocr_start = time.perf_counter()
            ocr: OcrResult = engine.recognize(image)
            result.ocr_elapsed = time.perf_counter() - ocr_start
            self._warmed = True
        except Exception as exc:  # noqa: BLE001
            logger.exception("OCR 识别失败")
            result.error = f"OCR 识别失败：{exc}"
            return result

        if ocr.is_empty:
            result.error = "未识别到文字（可能是纯图片）。可换个包含文字的区域再试。"
            return result
        result.ocr_text = ocr.text

        # 2) 翻译：优先逐单元并发（单元 i ↔ 译文第 i 行，映射精确），失败回退整段
        section = self.cfg["translate"]
        source_lang = str(section.get("source_lang", "auto"))
        target_lang = str(section.get("target_lang", "zh-CN"))
        unit_spans: list[tuple[int, int]] = []
        try:
            translator = self._ensure_translator()
            translated = None
            units = split_units(ocr.text)
            unit_fn = getattr(translator, "translate_units", None)
            if len(units) >= 2 and unit_fn is not None:
                try:
                    parts = unit_fn([u for _, _, u in units], source_lang, target_lang)
                    if len(parts) == len(units) and all(p.strip() for p in parts):
                        translated = "\n".join(parts)
                        unit_spans = [(a, b) for a, b, _ in units]
                except TranslationError as exc:
                    logger.warning("逐单元翻译失败，回退整段翻译：%s", exc)
            if translated is None:
                translated = translator.translate(ocr.text, source_lang, target_lang)
        except TranslationError as exc:
            result.error = f"翻译失败：{exc}"
            return result
        except Exception as exc:  # noqa: BLE001
            logger.exception("翻译异常")
            result.error = f"翻译失败：{exc}"
            return result

        result.translation = translated
        result.unit_spans = unit_spans
        result.provider = getattr(translator, "last_used", None) or getattr(translator, "name", "")
        result.ok = True
        result.elapsed = time.perf_counter() - started
        logger.info(
            "管线完成：原文 %s 字 → 译文 %s 字（%.2fs，OCR %.2fs，通道 %s）",
            len(ocr.text), len(translated), result.elapsed, result.ocr_elapsed, result.provider,
        )
        return result
