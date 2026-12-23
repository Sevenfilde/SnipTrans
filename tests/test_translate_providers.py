"""翻译通道 Provider 单元测试：解析纯函数 + 网络异常包装 + 分块行为。

绝不发起真实网络：网络相关用例在 setUp 把 sys.modules["requests"]
替换为 MagicMock（requests 未安装也能测，装了也绝不真连）。
"""
from __future__ import annotations

import hashlib
import sys
import unittest
from unittest.mock import MagicMock, Mock, patch

from sniptrans.translate import TranslationError, build_translator, chunk_text
from sniptrans.translate.baidu_api import (
    BAIDU_ERRORS,
    BaiduTranslator,
    map_baidu_target,
    parse_baidu_response,
)
from sniptrans.translate.google_free import GoogleFreeTranslator, parse_google_response
from sniptrans.translate.ollama import (
    OllamaTranslator,
    SYSTEM_PROMPT,
    parse_ollama_response,
)


class NetworkSafeTestCase(unittest.TestCase):
    """网络相关用例基类：setUp 注入 MagicMock 版 requests，结束后还原。"""

    def setUp(self) -> None:
        self._real_requests = sys.modules.get("requests")
        sys.modules["requests"] = MagicMock()
        self.addCleanup(self._restore_requests)

    def _restore_requests(self) -> None:
        if self._real_requests is None:
            sys.modules.pop("requests", None)
        else:
            sys.modules["requests"] = self._real_requests


class TestParseGoogleResponse(unittest.TestCase):
    def test_normal_joins_first_elements(self) -> None:
        # 与真实响应同形：顶层 data[0] 是分句列表，其后是检测语言等元信息
        data = [
            [
                ["你好", "hello", None, None, None],
                ["世界", "world", None, None, 5],
            ],
            None,
            "en",
        ]
        self.assertEqual(parse_google_response(data), "你好世界")

    def test_empty_first_segment_returns_empty_string(self) -> None:
        self.assertEqual(parse_google_response([[], None, "en"]), "")
        self.assertEqual(parse_google_response([["", "hello", None]]), "")

    def test_bad_structure_raises(self) -> None:
        for bad in ([], None, {"data": 1}, ["oops"], [123]):
            with self.assertRaises(TranslationError):
                parse_google_response(bad)


class TestMapBaiduTarget(unittest.TestCase):
    def test_four_mappings(self) -> None:
        self.assertEqual(map_baidu_target("zh-CN"), "zh")
        self.assertEqual(map_baidu_target("zh-TW"), "cht")
        self.assertEqual(map_baidu_target("yue"), "yue")
        self.assertEqual(map_baidu_target("en"), "en")  # 未知码原样返回


class TestParseBaiduResponse(unittest.TestCase):
    def test_normal_returns_dst_list(self) -> None:
        data = {
            "from": "en",
            "to": "zh",
            "trans_result": [
                {"src": "hello", "dst": "你好"},
                {"src": "world", "dst": "世界"},
            ],
        }
        self.assertEqual(parse_baidu_response(data), ["你好", "世界"])

    def test_missing_trans_result_raises(self) -> None:
        for bad in ({}, {"error_code": "54001", "error_msg": "Invalid sign"}, None, []):
            with self.assertRaises(TranslationError):
                parse_baidu_response(bad)


class TestParseOllamaResponse(unittest.TestCase):
    def test_normal_returns_content(self) -> None:
        self.assertEqual(parse_ollama_response({"message": {"content": "译文"}}), "译文")

    def test_missing_message_raises(self) -> None:
        for bad in ({}, {"message": None}, {"message": {}}, {"message": {"content": 1}}, None):
            with self.assertRaises(TranslationError):
                parse_ollama_response(bad)


class TestSystemPrompt(unittest.TestCase):
    def test_auto_uses_original_language(self) -> None:
        prompt = SYSTEM_PROMPT("auto", "zh-CN")
        self.assertIn("其原始语言", prompt)
        self.assertIn("zh-CN", prompt)

    def test_explicit_source_is_kept(self) -> None:
        prompt = SYSTEM_PROMPT("English", "简体中文")
        self.assertIn("English", prompt)
        self.assertIn("简体中文", prompt)


class TestBuildTranslatorRegistry(unittest.TestCase):
    def test_build_each_provider(self) -> None:
        cases = [
            ("google_free", GoogleFreeTranslator),
            ("baidu", BaiduTranslator),
            ("ollama", OllamaTranslator),
        ]
        for provider, cls in cases:
            cfg = {"translate": {"provider": provider, provider: {}}}
            with self.subTest(provider=provider):
                self.assertIsInstance(build_translator(cfg), cls)


class TestGoogleNetwork(NetworkSafeTestCase):
    def test_connection_error_wrapped_as_translation_error(self) -> None:
        translator = GoogleFreeTranslator({})
        with patch("requests.get", side_effect=ConnectionError("域名解析失败")):
            with self.assertRaises(TranslationError) as ctx:
                translator.translate("hello world")
        self.assertIn("Google 免费通道请求失败", str(ctx.exception))
        self.assertIn("ollama", str(ctx.exception))

    def test_empty_text_makes_no_request(self) -> None:
        translator = GoogleFreeTranslator({})
        with patch("requests.get", side_effect=AssertionError("空文本不应触网")) as mock_get:
            self.assertEqual(translator.translate("   "), "")
        self.assertFalse(mock_get.called)


class TestGoogleChunking(NetworkSafeTestCase):
    def test_3000_chars_chunked_by_1200_and_joined(self) -> None:
        text = "字" * 3000  # 无标点、无换行 → chunk_text 按 1200 硬切
        chunks = chunk_text(text, 1200)
        good = [[["你好", "hello", None, None, None]], None, "en"]
        resp = Mock(json=lambda: good, raise_for_status=lambda: None)
        translator = GoogleFreeTranslator({})
        with patch("requests.get", return_value=resp) as mock_get:
            result = translator.translate(text)
        self.assertEqual(mock_get.call_count, len(chunks))
        self.assertEqual(result, "\n".join(["你好"] * len(chunks)))
        # 每次请求携带对应分块，公共参数与 UA 正确
        for call, chunk in zip(mock_get.call_args_list, chunks):
            self.assertEqual(call.kwargs["params"]["q"], chunk)
        first = mock_get.call_args_list[0]
        self.assertEqual(first.args[0], "https://translate.googleapis.com/translate_a/single")
        self.assertEqual(first.kwargs["params"]["client"], "gtx")
        self.assertEqual(first.kwargs["params"]["sl"], "auto")
        self.assertEqual(first.kwargs["params"]["tl"], "zh-CN")
        self.assertEqual(first.kwargs["params"]["dt"], "t")
        self.assertEqual(
            first.kwargs["headers"]["User-Agent"],
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) SnipTrans/0.1",
        )


class TestBaiduNetwork(NetworkSafeTestCase):
    @staticmethod
    def _translator() -> BaiduTranslator:
        return BaiduTranslator({"appid": "20240001", "secret": "testsecret"})

    def test_unconfigured_raises_before_any_request(self) -> None:
        translator = BaiduTranslator({})
        with patch("requests.get", side_effect=AssertionError("未配置时不应触网")) as mock_get:
            with self.assertRaises(TranslationError) as ctx:
                translator.translate("hello")
        self.assertIn("未配置", str(ctx.exception))
        self.assertFalse(mock_get.called)

    def test_connection_error_wrapped_as_translation_error(self) -> None:
        with patch("requests.get", side_effect=ConnectionError("网络不可达")) as mock_get:
            with self.assertRaises(TranslationError) as ctx:
                self._translator().translate("hello")
        self.assertIn("百度通道请求失败", str(ctx.exception))
        self.assertEqual(mock_get.call_count, 1)

    def test_error_code_raises_with_known_message(self) -> None:
        resp = Mock(
            json=lambda: {"error_code": "54001", "error_msg": "Invalid sign"},
            raise_for_status=lambda: None,
        )
        with patch("requests.get", return_value=resp):
            with self.assertRaises(TranslationError) as ctx:
                self._translator().translate("hello")
        self.assertIn("百度翻译错误 54001", str(ctx.exception))
        self.assertIn(BAIDU_ERRORS["54001"], str(ctx.exception))

    def test_error_code_accepts_int(self) -> None:
        resp = Mock(
            json=lambda: {"error_code": 54003, "error_msg": "blocked"},
            raise_for_status=lambda: None,
        )
        with patch("requests.get", return_value=resp):
            with self.assertRaises(TranslationError) as ctx:
                self._translator().translate("hello")
        self.assertIn("54003", str(ctx.exception))
        self.assertIn(BAIDU_ERRORS["54003"], str(ctx.exception))

    def test_sign_and_params_and_success(self) -> None:
        resp = Mock(
            json=lambda: {"trans_result": [{"src": "hello", "dst": "你好"}]},
            raise_for_status=lambda: None,
        )
        with patch("requests.get", return_value=resp) as mock_get:
            result = self._translator().translate("hello")
        self.assertEqual(result, "你好")
        params = mock_get.call_args.kwargs["params"]
        self.assertEqual(params["q"], "hello")
        self.assertEqual(params["from"], "auto")
        self.assertEqual(params["to"], "zh")
        self.assertTrue(params["salt"].isdigit())  # salt 为随机数字串
        expected = hashlib.md5(
            f"20240001{params['q']}{params['salt']}testsecret".encode("utf-8")
        ).hexdigest()
        self.assertEqual(params["sign"], expected)  # md5(appid+q+salt+secret) 小写


class TestOllamaNetwork(NetworkSafeTestCase):
    def test_connection_error_wrapped_as_translation_error(self) -> None:
        translator = OllamaTranslator({})
        with patch("requests.post", side_effect=ConnectionError("connection refused")) as mock_post:
            with self.assertRaises(TranslationError) as ctx:
                translator.translate("hello")
        self.assertIn("Ollama 通道连接失败", str(ctx.exception))
        self.assertIn("127.0.0.1:11434", str(ctx.exception))
        self.assertIn("qwen2.5:7b", str(ctx.exception))
        self.assertEqual(mock_post.call_count, 1)

    def test_payload_and_success_strip(self) -> None:
        resp = Mock(json=lambda: {"message": {"content": "  译文 \n"}}, raise_for_status=lambda: None)
        translator = OllamaTranslator({"host": "http://127.0.0.1:11434/", "model": "qwen2.5:7b"})
        with patch("requests.post", return_value=resp) as mock_post:
            result = translator.translate("hello", source="auto", target="zh-CN")
        self.assertEqual(result, "译文")  # 译文已 strip
        self.assertEqual(mock_post.call_args.args[0], "http://127.0.0.1:11434/api/chat")
        payload = mock_post.call_args.kwargs["json"]
        self.assertEqual(payload["model"], "qwen2.5:7b")
        self.assertFalse(payload["stream"])
        self.assertEqual(payload["options"], {"temperature": 0})
        self.assertEqual(payload["messages"][0]["role"], "system")
        self.assertIn("其原始语言", payload["messages"][0]["content"])
        self.assertEqual(payload["messages"][1], {"role": "user", "content": "hello"})


if __name__ == "__main__":
    unittest.main()
