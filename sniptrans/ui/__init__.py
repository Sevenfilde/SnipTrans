"""sniptrans.ui —— 轻译的 tkinter 界面包。

本包只负责「界面」：翻译结果卡片（result_window.py，含 Mac 红绿灯标题栏）。

设计哲学（张小龙式）：只有一个主动作「翻译」；8 秒不用即走；无弹窗无广告；
深色安静小卡片；细节体贴。

线程约定：本包所有公开方法只在 tkinter 主线程被调用；内部不新建线程。
"""
from __future__ import annotations

import logging

import tkinter as tk

_LOG = logging.getLogger("sniptrans.ui")

# ---------------- 共享主题：浅色清爽（白底） ----------------
BG = "#FFFFFF"       # 窗口/卡片底色
PANEL = "#F4F4F4"    # 面板底色（译文区、次级按钮）
TEXT = "#1B1B1B"     # 主文字
SUBTLE = "#8A8A8A"   # 次要文字（提示、小字）
ACCENT = "#07C160"   # 微信绿：主按钮（翻译 / 复制）

# ---------------- 字体主题 ----------------
FONT_FAMILY = "Microsoft YaHei UI"
FONT_SIZE = 10             # 常规字号
FONT_SIZE_TRANSLATE = 12   # 译文字号（卡片主内容）
FONT_SIZE_SMALL = 9        # 徽标 / 分区标签等小字


def font_tuple(size: int = FONT_SIZE, weight: str = "normal") -> tuple[str, int, str]:
    """统一构造 (family, size, weight) 字体元组，便于整体更换字体。"""
    return (FONT_FAMILY, size, weight)


def apply_font(widget: tk.Misc, size: int = FONT_SIZE, weight: str = "normal") -> None:
    """给控件套主题字体；设置失败时保留 Tk 默认字体，不影响功能。"""
    try:
        widget.configure(font=font_tuple(size, weight))
    except tk.TclError:
        _LOG.debug("apply_font 失败，控件回退默认字体：%r", widget, exc_info=True)


_dpi_scale_cache: float | None = None


def system_dpi_scale() -> float:
    """系统 DPI 缩放系数（96 DPI = 1.0）。非 Windows 或查询失败返回 1.0。"""
    global _dpi_scale_cache
    if _dpi_scale_cache is None:
        scale = 1.0
        try:
            import ctypes

            scale = float(ctypes.windll.user32.GetDpiForSystem()) / 96.0
        except Exception:  # noqa: BLE001
            scale = 1.0
        if not 0.5 <= scale <= 5.0:
            scale = 1.0
        _dpi_scale_cache = scale
    return _dpi_scale_cache


def dock_corner(
    screen_w: int, screen_h: int, width: int, height: int,
    anchor: str = "top_right", right: int = 24, top: int = 24,
) -> tuple[int, int]:
    """角落停靠（纯函数，可单测）：anchor 含 top/bottom 决定纵向、left/right 决定横向。

    right/top 是距对应边缘的像素；bottom_right 锚点下 top 表示距底边。
    一律 clamp 进屏幕。
    """
    x = right if "left" in anchor else screen_w - right - width
    y = top if "top" in anchor else screen_h - top - height
    x = max(0, min(int(x), screen_w - width))
    y = max(0, min(int(y), screen_h - height))
    return x, y


__all__ = [
    "BG",
    "PANEL",
    "TEXT",
    "SUBTLE",
    "ACCENT",
    "FONT_FAMILY",
    "FONT_SIZE",
    "FONT_SIZE_TRANSLATE",
    "FONT_SIZE_SMALL",
    "font_tuple",
    "apply_font",
    "system_dpi_scale",
    "dock_corner",
]
