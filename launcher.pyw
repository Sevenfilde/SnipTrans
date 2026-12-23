"""轻译 SnipTrans 启动器入口。

双击本文件即可打开可视化启动器（经 pythonw 运行，无控制台窗口）：
自动检测环境 → 一键安装依赖 → 一键启动/停止轻译。
"""
import sys
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))


def _main() -> int:
    from sniptrans.launcher.app import main

    return main(sys.argv[1:])


if __name__ == "__main__":
    try:
        raise SystemExit(_main())
    except SystemExit:
        raise
    except Exception:  # pythonw 下没有 stderr，异常只能弹窗告知
        try:
            import tkinter.messagebox as mb

            mb.showerror("轻译启动器", "启动器运行失败：\n\n" + traceback.format_exc())
        except Exception:  # noqa: BLE001 —— 连弹窗都失败就无能为力了
            pass
        raise SystemExit(1)
