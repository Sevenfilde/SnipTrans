"""命令行入口：python -m sniptrans [--check] [--config PATH] [--version]"""
from __future__ import annotations

import argparse

from sniptrans import __version__


def _selfcheck(cfg) -> int:
    """自检：OCR 引擎与翻译通道连通性（帮助排查问题，不打扰用户日常使用）。"""
    print("== 轻译 SnipTrans 自检 ==")
    print(f"配置文件：{cfg.path}")
    try:
        from sniptrans.ocr import create_engine

        engine = create_engine(cfg["ocr"])
        print(f"[OCR] 引擎 {engine.name} 就绪")
    except Exception as exc:  # noqa: BLE001
        print(f"[OCR] 不可用：{exc}")
    try:
        from sniptrans.translate import build_translator

        translator = build_translator(cfg.data)
        target = cfg.get("translate.target_lang", "zh-CN")
        out = translator.translate("Hello, world!", "auto", target)
        used = getattr(translator, "last_used", None) or getattr(translator, "name", "?")
        print(f"[翻译] 通道 {used}：Hello, world! -> {out}")
    except Exception as exc:  # noqa: BLE001
        print(f"[翻译] 失败：{exc}")
    print("自检完成")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="sniptrans", description="轻译 SnipTrans —— 截图 OCR + 翻译")
    parser.add_argument("--config", help="配置文件路径（默认为项目根目录 config.json）")
    parser.add_argument("--check", action="store_true", help="自检 OCR 引擎与翻译通道后退出")
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    args = parser.parse_args(argv)

    from sniptrans.config import Config

    cfg = Config.load(args.config)

    if args.check:
        return _selfcheck(cfg)

    from sniptrans.app import SnipTransApp
    from sniptrans.utils.log import setup_logging

    setup_logging(cfg.data)
    return SnipTransApp(config_path=args.config).run()


if __name__ == "__main__":
    raise SystemExit(main())
