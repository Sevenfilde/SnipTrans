"""OCR 阅读顺序排序单元测试。"""
import unittest

from sniptrans.ocr import OcrLine, OcrResult, sort_reading_order


def box(x1, y1, x2, y2):
    return [(x1, y1), (x2, y1), (x2, y2), (x1, y2)]


class TestSortReadingOrder(unittest.TestCase):
    def test_two_rows_left_to_right(self):
        items = [
            (box(0, 40, 50, 60), "C", 0.9),
            (box(60, 0, 110, 20), "B", 0.9),
            (box(0, 2, 50, 22), "A", 0.9),
        ]
        texts = [text for _box, text, _score in sort_reading_order(items)]
        self.assertEqual(texts, ["A", "B", "C"])

    def test_single_row_sorted_by_x(self):
        items = [
            (box(120, 0, 170, 20), "右", 0.9),
            (box(0, 1, 50, 21), "左", 0.9),
            (box(60, 0, 110, 20), "中", 0.9),
        ]
        texts = [text for _box, text, _score in sort_reading_order(items)]
        self.assertEqual(texts, ["左", "中", "右"])

    def test_empty(self):
        self.assertEqual(sort_reading_order([]), [])


class TestOcrResult(unittest.TestCase):
    def test_text_join_and_empty(self):
        result = OcrResult(lines=[OcrLine("a", 0.9), OcrLine("b", 0.8)])
        self.assertEqual(result.text, "a\nb")
        self.assertFalse(result.is_empty)
        self.assertTrue(OcrResult().is_empty)


if __name__ == "__main__":
    unittest.main()
