"""OCR 层：结果类型、阅读顺序排序与引擎工厂。引擎实现在 rapidocr_engine.py。"""
from __future__ import annotations

import logging
import statistics
from dataclasses import dataclass, field
from typing import Protocol

logger = logging.getLogger("sniptrans.ocr")


class OcrError(RuntimeError):
    """OCR 失败；message 面向用户可读。"""


@dataclass
class OcrLine:
    text: str
    score: float = 1.0
    box: tuple | None = None


@dataclass
class OcrResult:
    lines: list[OcrLine] = field(default_factory=list)
    elapsed: float = 0.0

    @property
    def text(self) -> str:
        return "\n".join(line.text for line in self.lines)

    @property
    def is_empty(self) -> bool:
        return not self.lines


class OcrEngine(Protocol):
    name: str

    def recognize(self, image) -> OcrResult:
        ...  # image: PIL.Image.Image


def sort_reading_order(items: list[tuple]) -> list[tuple]:
    """把 (box, text, score) 列表整理成人类阅读顺序（行优先，行内从左到右）。

    box 为 4 个 (x, y) 顶点；按 y 中心聚类成行（行距阈值 = 行高中位数 × 0.7）。
    """
    if not items:
        return []

    def y_center(box) -> float:
        return sum(point[1] for point in box) / len(box)

    def x_left(box) -> float:
        return min(point[0] for point in box)

    heights = []
    for box, _text, _score in items:
        ys = [point[1] for point in box]
        heights.append(max(ys) - min(ys))
    band = max(statistics.median(heights) * 0.7 if heights else 0.0, 8.0)

    ordered = sorted(items, key=lambda item: (y_center(item[0]), x_left(item[0])))
    rows: list[list[tuple]] = []
    current_row: list[tuple] = []
    last_y: float | None = None
    for item in ordered:
        y = y_center(item[0])
        if last_y is None or abs(y - last_y) <= band:
            current_row.append(item)
        else:
            rows.append(current_row)
            current_row = [item]
        last_y = y
    if current_row:
        rows.append(current_row)

    result: list[tuple] = []
    for row in rows:
        result.extend(sorted(row, key=lambda item: x_left(item[0])))
    return result


def create_engine(cfg: dict) -> OcrEngine:
    """按配置创建 OCR 引擎；未知引擎抛 OcrError。"""
    name = str(cfg.get("engine", "rapidocr"))
    if name != "rapidocr":
        raise OcrError(f"未知 OCR 引擎：{name}（当前仅支持 rapidocr）")
    from sniptrans.ocr.rapidocr_engine import RapidOcrEngine

    return RapidOcrEngine(cfg)
