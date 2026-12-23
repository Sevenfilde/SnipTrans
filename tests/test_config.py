"""配置模块单元测试。"""
import json
import tempfile
import unittest
from pathlib import Path

from sniptrans.config import DEFAULT_CONFIG, Config, deep_merge


class TestDeepMerge(unittest.TestCase):
    def test_nested_override(self):
        base = {"a": {"b": 1, "c": 2}, "d": 3}
        self.assertEqual(deep_merge(base, {"a": {"b": 9}}), {"a": {"b": 9, "c": 2}, "d": 3})

    def test_does_not_mutate_inputs(self):
        base = {"a": {"b": 1}}
        deep_merge(base, {"a": {"b": 2}})
        self.assertEqual(base["a"]["b"], 1)

    def test_list_replaced_wholesale(self):
        self.assertEqual(deep_merge({"l": [1, 2]}, {"l": [3]}), {"l": [3]})


class TestConfig(unittest.TestCase):
    def test_load_creates_default_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.json"
            cfg = Config.load(path)
            self.assertTrue(path.exists())
            self.assertEqual(cfg["translate"]["provider"], "auto")
            on_disk = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(on_disk["hotkey"]["translate_clipboard"],
                             DEFAULT_CONFIG["hotkey"]["translate_clipboard"])
            self.assertNotIn("toolbar", on_disk, "悬浮按钮已下线，配置不应再有 toolbar 段")

    def test_user_override_merged_with_defaults(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.json"
            path.write_text(json.dumps({"translate": {"provider": "baidu"}}), encoding="utf-8")
            cfg = Config.load(path)
            self.assertEqual(cfg["translate"]["provider"], "baidu")
            self.assertEqual(cfg["translate"]["target_lang"], "zh-CN")  # 默认值保留

    def test_get_dotted(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Config.load(Path(tmp) / "config.json")
            self.assertEqual(cfg.get("translate.target_lang"), "zh-CN")
            self.assertIsNone(cfg.get("nope.missing"))
            self.assertEqual(cfg.get("nope.missing", 7), 7)

    def test_broken_config_self_heals(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.json"
            path.write_text("enabled:\ntrue\n", encoding="utf-8")  # 用户手改坏的非 JSON
            cfg = Config.load(path)
            # 回退默认 + 自愈：坏文件备份为 .broken，原路径重写合法 JSON
            self.assertTrue((Path(tmp) / "config.json.broken").exists())
            self.assertEqual(cfg["translate"]["provider"], "auto")
            self.assertEqual(json.loads(path.read_text(encoding="utf-8"))["hotkey"]["enabled"], True)


if __name__ == "__main__":
    unittest.main()
