"""Windows 核心逻辑单元测试：签名/剪贴板/热键解析/OCR 归一化（不触网、不弹 UI）。"""
from __future__ import annotations

import unittest
from types import SimpleNamespace
from unittest.mock import patch

from PIL import Image

from sniptrans.clipboard import grab_clipboard_image, image_signature
from sniptrans.hotkey import parse_hotkey
from sniptrans.ocr.rapidocr_engine import RapidOcrEngine


def _box(x1: int, y1: int, x2: int, y2: int) -> list[tuple[int, int]]:
    return [(x1, y1), (x2, y1), (x2, y2), (x1, y2)]


class TestImageSignature(unittest.TestCase):
    def test_same_image_same_signature(self):
        image = Image.new("RGB", (4, 4), "red")
        self.assertEqual(image_signature(image), image_signature(image))

    def test_different_images_different_signature(self):
        self.assertNotEqual(
            image_signature(Image.new("RGB", (4, 4), "red")),
            image_signature(Image.new("RGB", (4, 4), "blue")),
        )


class TestGrabClipboardImage(unittest.TestCase):
    def test_no_image_returns_none(self):
        with patch("sniptrans.clipboard.ImageGrab.grabclipboard", return_value=None):
            self.assertIsNone(grab_clipboard_image())

    def test_file_list_returns_none(self):
        with patch("sniptrans.clipboard.ImageGrab.grabclipboard", return_value=["C:/a.png"]):
            self.assertIsNone(grab_clipboard_image())

    def test_busy_clipboard_returns_none_without_raise(self):
        # 剪贴板被占用：重试后仍失败 → 返回 None，绝不抛异常
        with patch(
            "sniptrans.clipboard.ImageGrab.grabclipboard", side_effect=OSError("clip busy")
        ):
            self.assertIsNone(grab_clipboard_image(retries=2, delay=0))


class TestParseHotkey(unittest.TestCase):
    def test_ctrl_alt_t(self):
        self.assertEqual(parse_hotkey("ctrl+alt+t"), (0x0002 | 0x0001, ord("T")))

    def test_ctrl_shift_g(self):
        self.assertEqual(parse_hotkey("ctrl+shift+g"), (0x0002 | 0x0004, ord("G")))

    def test_f3(self):
        self.assertEqual(parse_hotkey("f3"), (0, 0x70 + 3 - 1))

    def test_plain_single_key(self):
        self.assertEqual(parse_hotkey("a"), (0, ord("A")))
        self.assertEqual(parse_hotkey("space"), (0, 0x20))

    def test_invalid(self):
        for combo in ("", "ctrl+", "+t", "ctrl+bad", "hyper+x", "f99", "ctrl+alt+"):
            with self.subTest(combo=combo):
                self.assertIsNone(parse_hotkey(combo))


class TestRapidOcrNormalize(unittest.TestCase):
    def test_tuple_shape(self):
        # 1.3.x：(list|None, elapse)，元素 [box, text, score]
        out = ([[_box(0, 0, 10, 10), "你好", 0.92], [_box(0, 20, 10, 30), "world", 0.55]], 0.123)
        items = RapidOcrEngine._normalize(out)
        self.assertEqual(len(items), 2)
        self.assertEqual(items[0], (_box(0, 0, 10, 10), "你好", 0.92))
        self.assertEqual(items[1], (_box(0, 20, 10, 30), "world", 0.55))

    def test_tuple_none_result(self):
        self.assertEqual(RapidOcrEngine._normalize((None, 0.05)), [])

    def test_object_shape(self):
        # 1.4.x：SimpleNamespace 模拟 RapidOCROutput 的 .boxes/.txts/.scores
        out = SimpleNamespace(boxes=[_box(0, 0, 5, 5)], txts=["hello"], scores=[0.8])
        self.assertEqual(RapidOcrEngine._normalize(out), [(_box(0, 0, 5, 5), "hello", 0.8)])

    def test_object_all_none(self):
        out = SimpleNamespace(boxes=None, txts=None, scores=None)
        self.assertEqual(RapidOcrEngine._normalize(out), [])

    def test_none(self):
        self.assertEqual(RapidOcrEngine._normalize(None), [])

    def test_bare_list(self):
        out = [[_box(1, 1, 9, 9), "text", 0.7]]
        self.assertEqual(RapidOcrEngine._normalize(out), [(_box(1, 1, 9, 9), "text", 0.7)])


if __name__ == "__main__":
    unittest.main()
