"""对齐算法单元测试（纯函数）。"""
import unittest

from sniptrans.align import align, segments_from_units, split_sentences, split_units


class TestSplitSentences(unittest.TestCase):
    def test_by_punctuation(self):
        spans = split_sentences("Hello. World!")
        self.assertEqual([(0, 6), (6, 13)], spans)  # 句段含句末标点，不含后随空格

    def test_by_newline(self):
        spans = split_sentences("line one\nline two\n")
        self.assertEqual([(0, 9), (9, 18)], spans)

    def test_no_delimiter_single_span(self):
        self.assertEqual([(0, 5)], split_sentences("hello"))

    def test_empty(self):
        self.assertEqual([], split_sentences(""))


class TestAlign(unittest.TestCase):
    def test_exact_sentence_count_maps_one_to_one(self):
        segs = align("Hello. World.", "你好。世界。")
        self.assertEqual(len(segs), 2)
        self.assertEqual(segs[0], (0, 6, 0, 3))
        self.assertEqual(segs[1], (6, 13, 3, 6))

    def test_proportional_when_counts_differ(self):
        segs = align("aaa\nbbb\nccc", "一二三四五六七八九")  # 3 句段 vs 1
        self.assertEqual(len(segs), 3)
        self.assertEqual([(b0, b1) for _, _, b0, b1 in segs],
                         [(0, 3), (3, 6), (6, 9)])

    def test_whitespace_only_source_spans_skipped(self):
        segs = align("Hello.\n\nWorld.", "你好。\n\n世界。")
        # 空行句段不参与对齐；ASCII 句号分割后为 "Hello." 与 "World." 两段。
        # 译文 4 个句段 ≠ 原文 2 个 → 等比例切分：译文 8 字符对半 (0,4) (4,8)
        self.assertEqual(len(segs), 2)
        self.assertEqual(segs[0][2:4], (0, 4))
        self.assertEqual(segs[1][2:4], (4, 8))

    def test_monotone_and_bounded(self):
        source = "第一句。第二句！third sentence? 第四；第五\n第六"
        translated = "译文甲。译文乙！丙丁？戊；己\n庚"
        segs = align(source, translated)
        self.assertTrue(segs)
        prev_b = 0
        for a0, a1, b0, b1 in segs:
            self.assertLessEqual(a0, a1)
            self.assertGreaterEqual(b0, prev_b)
            self.assertLessEqual(b1, len(translated))
            prev_b = b1

    def test_empty_inputs(self):
        self.assertEqual([], align("", "你好"))
        self.assertEqual([], align("hello", ""))


class TestSplitUnits(unittest.TestCase):
    def test_short_sentences_unchanged(self):
        spans = split_sentences("Hello. World.")
        units = split_units("Hello. World.")
        self.assertEqual([(a, b) for a, b, _ in units], spans)

    def test_long_sentence_split_by_comma(self):
        text = "The quick brown fox jumps over the lazy dog, and then it runs away far into the woods."
        units = split_units(text, max_len=30)
        self.assertGreater(len(units), 1, "超过 30 字且含逗号的句应被细分")
        # 区间连续且拼接等于原文
        self.assertEqual("".join(u for _, _, u in units), text)
        for (_, end_a, _), (start_b, _, _) in zip(units, units[1:]):
            self.assertEqual(end_a, start_b)

    def test_no_clause_delimiter_stays_whole(self):
        units = split_units("word " * 30)  # 无逗号：不切
        self.assertEqual(len(units), 1)


class TestSegmentsFromUnits(unittest.TestCase):
    def test_exact_line_mapping(self):
        spans = [(0, 6), (7, 13)]
        segs = segments_from_units(spans, "你好。\n世界。")
        self.assertEqual(segs, [(0, 6, 0, 3), (7, 13, 4, 7)])

    def test_line_count_mismatch_returns_empty(self):
        self.assertEqual(segments_from_units([(0, 6)], "你好。\n世界。"), [])


if __name__ == "__main__":
    unittest.main()
