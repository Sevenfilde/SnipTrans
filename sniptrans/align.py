"""原文与译文的对齐：把两段文本切成句段，建立原文区间 → 译文区间的映射。

用于「在原文中选中一段 → 译文对应部分高亮」。没有词级对齐模型，
采用两级策略（近似但稳定）：
1. 两边句段数一致：一一对应（最常见的可靠情形）；
2. 数量不一致：按原文句段索引等比例切分译文。
"""
from __future__ import annotations

import re

# 句末标点 + 换行都视为句段边界（OCR 文本通常按行、无句号，换行即句界）
# 注意包含 ASCII 句点 "." —— 英文句子的句号，漏掉会导致整段映射
_SENT_DELIM = re.compile(r"[。．…！!？?；;：:\n.]")


def split_sentences(text: str) -> list[tuple[int, int]]:
    """把文本切成句段，返回偏移区间列表 [start, end)，边界符归入前一段末尾。"""
    text = text or ""
    spans: list[tuple[int, int]] = []
    start = 0
    for m in _SENT_DELIM.finditer(text):
        end = m.end()
        if end > start:
            spans.append((start, end))
        start = end
    if start < len(text):
        spans.append((start, len(text)))
    return spans


def align(source: str, translated: str) -> list[tuple[int, int, int, int]]:
    """建立映射 [(原文起, 原文止, 译文起, 译文止), ...]；任一侧为空返回 []。"""
    source = source or ""
    translated = translated or ""
    # 空白句段（纯换行等）不参与对齐，避免空映射
    src = [(a, b) for a, b in split_sentences(source) if source[a:b].strip()]
    if not src or not translated:
        return []

    tgt = split_sentences(translated)
    if len(tgt) == len(src):
        return [(a0, a1, b0, b1) for (a0, a1), (b0, b1) in zip(src, tgt)]

    # 数量不一致：按原文句段索引等比例切分译文
    n, total = len(src), len(translated)
    segs: list[tuple[int, int, int, int]] = []
    pos = 0
    for i, (a0, a1) in enumerate(src):
        end = total if i == n - 1 else min(total, round(total * (i + 1) / n))
        segs.append((a0, a1, pos, end))
        pos = end
    return segs


_CLAUSE_DELIM = re.compile(r"(?<=[，,、；;：:])")


def split_units(text: str, max_len: int = 60) -> list[tuple[int, int, str]]:
    """把原文切成"翻译单元"：句段为主；超过 max_len 的长句再按逗号等次级标点细分。

    返回 [(原文起, 原文止, 单元文本), ...]，区间为绝对偏移；
    空白单元（纯换行等）跳过——逐单元翻译时单元 i ↔ 译文第 i 行，映射精确。
    """
    units: list[tuple[int, int, str]] = []
    for a, b in split_sentences(text):
        seg = text[a:b]
        if not seg.strip():
            continue
        if len(seg.strip()) <= max_len or not _CLAUSE_DELIM.search(seg):
            units.append((a, b, seg))
            continue
        pieces = [p for p in _CLAUSE_DELIM.split(seg) if p]
        consumed, buf_start, buf = a, a, ""
        for piece in pieces:
            if buf and len(buf) + len(piece) > max_len:
                units.append((buf_start, consumed, buf))
                buf_start, buf = consumed, piece
            else:
                buf += piece
            consumed += len(piece)
        if buf:
            units.append((buf_start, consumed, buf))
    return units


def segments_from_units(unit_spans: list[tuple[int, int]], translated: str) -> list[tuple[int, int, int, int]]:
    """逐单元翻译结果的精确映射：单元 i ↔ 译文第 i 行（译文以 \\n 连接各单元译文）。

    行数与单元数不一致（异常情况）返回 []，由调用方回退比例对齐。
    """
    translated = translated or ""
    lines = translated.split("\n")
    if len(lines) != len(unit_spans):
        return []
    segs: list[tuple[int, int, int, int]] = []
    offset = 0
    for (a0, a1), line in zip(unit_spans, lines):
        segs.append((a0, a1, offset, offset + len(line)))
        offset += len(line) + 1
    return segs
