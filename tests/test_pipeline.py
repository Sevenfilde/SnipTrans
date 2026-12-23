"""翻译管线单元测试（注入假引擎与假翻译器；不触网、不加载真实 OCR 模型）。"""
import os
import tempfile
import unittest

from PIL import Image

from sniptrans.config import Config
from sniptrans.ocr import OcrLine, OcrResult
from sniptrans.pipeline import TranslatePipeline
from sniptrans.translate import TranslationError


class FakeEngine:
    name = "fake"

    def __init__(self, lines):
        self._lines = lines

    def recognize(self, image):
        return OcrResult(lines=self._lines, elapsed=0.01)


class FakeTranslator:
    name = "fake_trans"
    last_used = "fake_trans"

    def __init__(self, error=None, unit_error=False):
        self._error = error
        self._unit_error = unit_error

    def translate(self, text, source="auto", target="zh-CN"):
        if self._error:
            raise self._error
        return f"译文：{text}"

    def translate_units(self, units, source="auto", target="zh-CN"):
        if self._unit_error:
            raise TranslationError("逐单元失败")
        return [f"译{i}：{u}" for i, u in enumerate(units)]


def _make_cfg():
    tmp = tempfile.mkdtemp(prefix="sniptrans_test_")
    return Config.load(os.path.join(tmp, "config.json"))


class TestPipeline(unittest.TestCase):
    def test_success(self):
        pipe = TranslatePipeline(_make_cfg())
        pipe._engine = FakeEngine([OcrLine("Hello", 0.95)])
        pipe._translator = FakeTranslator()
        result = pipe.run(Image.new("RGB", (10, 10), "white"))
        self.assertTrue(result.ok)
        self.assertEqual(result.ocr_text, "Hello")
        self.assertEqual(result.translation, "译文：Hello")
        self.assertEqual(result.provider, "fake_trans")
        self.assertGreater(result.elapsed, 0)

    def test_empty_ocr(self):
        pipe = TranslatePipeline(_make_cfg())
        pipe._engine = FakeEngine([])
        pipe._translator = FakeTranslator()
        result = pipe.run(Image.new("RGB", (10, 10), "white"))
        self.assertFalse(result.ok)
        self.assertIn("未识别到文字", result.error)

    def test_translation_error_surfaced(self):
        pipe = TranslatePipeline(_make_cfg())
        pipe._engine = FakeEngine([OcrLine("Hello", 0.95)])
        pipe._translator = FakeTranslator(error=TranslationError("网络不通"))
        result = pipe.run(Image.new("RGB", (10, 10), "white"))
        self.assertFalse(result.ok)
        self.assertIn("翻译失败", result.error)
        self.assertIn("网络不通", result.error)


class TestWarmup(unittest.TestCase):
    def test_warmup_loads_engine_and_runs_once(self):
        pipe = TranslatePipeline(_make_cfg())
        self.assertFalse(pipe.is_warm)
        calls = []

        class CountingEngine(FakeEngine):
            def recognize(self, image):
                calls.append(image.size)
                return super().recognize(image)

        pipe._engine = CountingEngine([OcrLine("x", 0.9)])
        elapsed = pipe.warmup()
        self.assertTrue(pipe.is_warm)
        self.assertEqual(len(calls), 1, "预热应恰好推理一次")
        self.assertGreaterEqual(elapsed, 0)

    def test_run_marks_warm(self):
        pipe = TranslatePipeline(_make_cfg())
        pipe._engine = FakeEngine([OcrLine("Hello", 0.95)])
        pipe._translator = FakeTranslator()
        self.assertFalse(pipe.is_warm)
        self.assertTrue(pipe.run(Image.new("RGB", (10, 10), "white")).ok)
        self.assertTrue(pipe.is_warm, "真实翻译过一次后也算已预热")


    def test_unit_path_exact_mapping(self):
        pipe = TranslatePipeline(_make_cfg())
        pipe._engine = FakeEngine([OcrLine("Hello.", 0.95), OcrLine("World.", 0.95)])
        pipe._translator = FakeTranslator()
        result = pipe.run(Image.new("RGB", (10, 10), "white"))
        self.assertTrue(result.ok)
        self.assertEqual(result.translation, "译0：Hello.\n译1：World.")
        self.assertEqual(result.unit_spans, [(0, 6), (7, 13)])

    def test_unit_failure_falls_back_to_whole(self):
        pipe = TranslatePipeline(_make_cfg())
        pipe._engine = FakeEngine([OcrLine("Hello.", 0.95), OcrLine("World.", 0.95)])
        pipe._translator = FakeTranslator(unit_error=True)
        result = pipe.run(Image.new("RGB", (10, 10), "white"))
        self.assertTrue(result.ok, "逐单元失败应回退整段翻译")
        self.assertEqual(result.translation, "译文：Hello.\nWorld.")
        self.assertEqual(result.unit_spans, [], "回退整段后无精确映射")


try:
    import rapidocr_onnxruntime  # noqa: F401

    _HAVE_RAPID = True
except ImportError:
    _HAVE_RAPID = False


@unittest.skipIf(_HAVE_RAPID, "已安装 rapidocr，跳过引擎缺失场景")
class TestMissingEngine(unittest.TestCase):
    def test_engine_missing_error(self):
        pipe = TranslatePipeline(_make_cfg())
        result = pipe.run(Image.new("RGB", (10, 10), "white"))
        self.assertFalse(result.ok)
        self.assertIn("OCR 引擎未安装", result.error)


if __name__ == "__main__":
    unittest.main()
