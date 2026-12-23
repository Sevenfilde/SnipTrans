"""翻译层核心（分块 / 责任链 / 工厂）单元测试。不触网。"""
import copy
import unittest

from sniptrans.config import DEFAULT_CONFIG
from sniptrans.translate import ChainTranslator, TranslationError, build_translator, chunk_text


class FakeTranslator:
    def __init__(self, name, fail=False, empty=False):
        self.name = name
        self._fail = fail
        self._empty = empty

    def translate(self, text, source="auto", target="zh-CN"):
        if self._fail:
            raise TranslationError("boom")
        if self._empty:
            return "   "
        return f"[{self.name}]{text}"


class TestChunkText(unittest.TestCase):
    def test_short_text_single_chunk(self):
        self.assertEqual(chunk_text("短句"), ["短句"])
        self.assertEqual(chunk_text(""), [])
        self.assertEqual(chunk_text(None), [])

    def test_long_text_respects_limit_and_preserves_content(self):
        text = "。".join(["这是一个测试句子" * 4] * 40) + "。"
        chunks = chunk_text(text, 200)
        self.assertTrue(chunks)
        self.assertTrue(all(len(c) <= 200 for c in chunks))
        self.assertEqual("".join(chunks), text)

    def test_hard_split_overlong_sentence(self):
        chunks = chunk_text("字" * 500, 100)
        self.assertEqual([len(c) for c in chunks], [100, 100, 100, 100, 100])


class TestChainTranslator(unittest.TestCase):
    def test_first_success_wins(self):
        chain = ChainTranslator([FakeTranslator("a"), FakeTranslator("b")])
        self.assertEqual(chain.translate("hi"), "[a]hi")
        self.assertEqual(chain.last_used, "a")

    def test_falls_back_on_failure(self):
        chain = ChainTranslator([FakeTranslator("a", fail=True), FakeTranslator("b")])
        self.assertEqual(chain.translate("hi"), "[b]hi")
        self.assertEqual(chain.last_used, "b")

    def test_empty_result_counts_as_failure(self):
        chain = ChainTranslator([FakeTranslator("a", empty=True), FakeTranslator("b")])
        self.assertEqual(chain.translate("hi"), "[b]hi")

    def test_all_fail_raises_with_reasons(self):
        chain = ChainTranslator([FakeTranslator("a", fail=True), FakeTranslator("b", empty=True)])
        with self.assertRaises(TranslationError) as ctx:
            chain.translate("hi")
        self.assertIn("a", str(ctx.exception))
        self.assertIn("b", str(ctx.exception))


class TestBuildTranslator(unittest.TestCase):
    @staticmethod
    def _cfg(provider):
        cfg = copy.deepcopy(DEFAULT_CONFIG)
        cfg["translate"]["provider"] = provider
        return cfg

    def test_unknown_provider_raises(self):
        with self.assertRaises(TranslationError):
            build_translator(self._cfg("no_such"))

    def test_auto_returns_chain(self):
        translator = build_translator(self._cfg("auto"))
        self.assertIsInstance(translator, ChainTranslator)


if __name__ == "__main__":
    unittest.main()
