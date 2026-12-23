"""RapidOCR 本地引擎：延迟导入 rapidocr_onnxruntime，兼容 1.3.x / 1.4.x 返回结构。"""
from __future__ import annotations

import logging
import threading
import time
from typing import Any

from sniptrans.ocr import OcrError, OcrLine, OcrResult, sort_reading_order

logger = logging.getLogger("sniptrans.ocr.rapidocr_engine")

_DEFAULT_DET_MAX_SIDE = 1920


class RapidOcrEngine:
    """基于 rapidocr_onnxruntime 的本地 OCR 引擎。

    重依赖在 __init__ 中延迟导入：未安装环境下本模块本身可正常 import，
    只有真正创建引擎时才报可读的错误。

    性能要点（实测）：
    - RapidOCR 默认 det 为 min/736，会把小截图放大到短边 736（520x120 → 3180x736，
      像素 ×17，检测 0.02s → 0.75s）。屏幕截图文字锐利不需要放大，改用 max 模式：
      只在长边超过 det_max_side 时缩小，小截图快 4 倍。
    - 关闭方向分类（use_cls）：截图文字总是正的，省一次模型前向。
    - recognize 串行化：预热线程与用户请求可能并发调用同一引擎。
    """

    name = "rapidocr"

    def __init__(self, cfg: dict) -> None:
        cfg = cfg or {}
        try:
            self._min_score = float(cfg.get("min_score", 0.5))
        except (TypeError, ValueError):
            self._min_score = 0.5
        try:
            det_max_side = int(cfg.get("det_max_side") or _DEFAULT_DET_MAX_SIDE)
        except (TypeError, ValueError):
            det_max_side = _DEFAULT_DET_MAX_SIDE
        try:
            from rapidocr_onnxruntime import RapidOCR  # 延迟导入：保证未安装环境可导入本模块
        except ImportError as exc:
            # 带上真实原因：安全软件扫描时的偶发失败、DLL 加载失败等都能在这里看到
            raise OcrError(
                f"OCR 引擎未安装或加载失败（{exc}）。"
                "请打开启动器点「重新检测」后重新安装，或手动执行 pip install -r requirements.txt"
            ) from exc
        self._engine = RapidOCR(  # 单例：一次创建反复使用
            det_limit_type="max", det_limit_side_len=det_max_side, use_cls=False
        )
        self._lock = threading.Lock()
        logger.info(
            "RapidOCR 引擎已就绪（min_score=%.2f, det=max/%d, cls=off）",
            self._min_score, det_max_side,
        )

    def recognize(self, image: "PIL.Image.Image") -> OcrResult:
        """识别图片文字：归一化 → 按分数/空文本过滤 → 阅读顺序排序。"""
        started = time.perf_counter()
        with self._lock:
            try:
                import numpy as np  # 延迟导入：模块顶部不依赖 numpy

                array = np.asarray(image.convert("RGB"))
                raw = self._engine(array)
            except Exception as exc:  # noqa: BLE001 —— 任何异常统一包装为 OcrError
                raise OcrError(f"OCR 识别失败：{exc}") from exc
        items = [
            (box, text, score)
            for box, text, score in self._normalize(raw)
            if text.strip() and score >= self._min_score
        ]
        ordered = sort_reading_order(items)
        return OcrResult(
            lines=[OcrLine(text=text, score=score, box=box) for box, text, score in ordered],
            elapsed=time.monotonic() - started,
        )

    @staticmethod
    def _normalize(out: Any) -> list[tuple]:
        """把 RapidOCR 的各种返回结构归一化为 [(box, text, score), ...]。

        兼容三种形态：
        1. 1.3.x：(list|None, elapse) 元组，列表元素为 [box, text, score]；
        2. 1.4.x：RapidOCROutput 对象，含 .boxes/.txts/.scores（均可能为 None）；
        3. 裸 list：元素为 [box, text, score]。
        """
        if out is None:
            return []

        # 形态 2：1.4.x 对象（优先判定——RapidOCROutput 可能是 NamedTuple，须先于 tuple 分支）
        boxes = getattr(out, "boxes", None)
        txts = getattr(out, "txts", None)
        if boxes is not None and txts is not None:
            scores = getattr(out, "scores", None) or []
            items: list[tuple] = []
            for index, box in enumerate(boxes):
                text = str(txts[index]) if index < len(txts) else ""
                try:
                    score = float(scores[index]) if index < len(scores) else 1.0
                except (TypeError, ValueError):
                    score = 1.0
                items.append((box, text, score))
            return items

        # 形态 1：1.3.x 元组 (list|None, elapse)
        if isinstance(out, tuple):
            result = out[0] if out else None
            if result is None:
                return []
            return RapidOcrEngine._parse_item_list(result)

        # 形态 3：裸 list，元素 [box, text, score]
        if isinstance(out, list):
            return RapidOcrEngine._parse_item_list(out)

        return []

    @staticmethod
    def _parse_item_list(result: Any) -> list[tuple]:
        """解析 [box, text, score] 列表；畸形元素跳过，text=None 归为空串。"""
        items: list[tuple] = []
        for item in result:
            try:
                box, text = item[0], item[1]
                score = float(item[2])
            except (TypeError, ValueError, IndexError):
                logger.debug("跳过无法解析的 OCR 元素：%r", item)
                continue
            items.append((box, text if text is not None else "", score))
        return items
