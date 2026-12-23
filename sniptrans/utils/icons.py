"""托盘图标：运行时绘制「译」字图标，避免在仓库里放二进制资源。"""
from __future__ import annotations

from PIL import Image, ImageDraw, ImageFont

_CANDIDATE_FONTS = ("msyhbd.ttc", "msyh.ttc", "simhei.ttf", "simsun.ttc", "arial.ttf")


def make_tray_icon(size: int = 64) -> Image.Image:
    """生成深色圆角方块 + 「译」字的托盘图标。"""
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    draw.rounded_rectangle(
        [2, 2, size - 3, size - 3],
        radius=max(6, size // 5),
        fill=(32, 33, 36, 255),
        outline=(87, 88, 90, 255),
        width=1,
    )
    font = None
    for name in _CANDIDATE_FONTS:
        try:
            font = ImageFont.truetype(name, int(size * 0.52))
            break
        except Exception:
            continue
    if font is None:
        font = ImageFont.load_default()
    text = "译"
    try:
        left, top, right, bottom = draw.textbbox((0, 0), text, font=font)
        width, height = right - left, bottom - top
    except Exception:
        width = height = 0
        left = top = 0
    x = (size - width) / 2 - left
    y = (size - height) / 2 - top
    draw.text((x, y), text, fill=(232, 232, 232, 255), font=font)
    return img
