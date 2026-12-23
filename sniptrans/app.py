"""应用编排：剪贴板监听 → 翻译管线 → 结果卡片；托盘左键即译、热键、单实例。"""
from __future__ import annotations

import logging
import os
import queue
import threading
from concurrent.futures import ThreadPoolExecutor
from typing import Callable

from PIL import Image

from sniptrans.clipboard import ClipboardMonitor, grab_clipboard_image
from sniptrans.config import Config
from sniptrans.hotkey import HotkeyManager
from sniptrans.pipeline import PipelineResult, TranslatePipeline
from sniptrans.paths import PID_FILE
from sniptrans.ui.result_window import ResultWindow
from sniptrans.utils.icons import make_tray_icon
from sniptrans.utils.log import setup_logging

logger = logging.getLogger("sniptrans.app")


class SnipTransApp:
    """轻译主应用。线程模型：

    - tkinter 主线程：全部 UI 操作（经 _ui_queue marshal）
    - 剪贴板监听线程：只负责发现新图片
    - 管线工作线程：OCR + 翻译等耗时操作
    - 托盘线程（pystray）：菜单事件一律 marshal 回主线程
    """

    def __init__(self, config_path: str | None = None) -> None:
        self.cfg = Config.load(config_path)
        self.logger = setup_logging(self.cfg.data)
        self._mutex = self._check_single_instance()
        self._write_pid()  # 紧跟互斥量之后写：启动器按"互斥量 → PID"顺序定位本进程

        import tkinter as tk  # 延迟导入，便于 --check 模式在无 GUI 环境自检

        self._enable_dpi_awareness()
        self.root = tk.Tk()
        self.root.withdraw()
        self.root.title("轻译 SnipTrans")

        self._ui_queue: "queue.Queue[Callable[[], None]]" = queue.Queue()
        self._closing = False
        self._busy = False
        self._busy_lock = threading.Lock()
        self._tray = None
        self._last_image: Image.Image | None = None

        self.pipeline = TranslatePipeline(self.cfg)
        self.result_window = ResultWindow(self.root, cfg=self.cfg["result"],
                                          lookup=self.translate_selection_async)
        self.monitor = ClipboardMonitor(on_image=self._on_clipboard_image)
        self.hotkeys = HotkeyManager(on_hotkey=self._on_hotkey)
        self._worker = ThreadPoolExecutor(max_workers=2, thread_name_prefix="pipeline")

    # ---------- 生命周期 ----------

    def run(self) -> int:
        self.start()
        try:
            self.root.mainloop()
        except KeyboardInterrupt:
            pass
        finally:
            self._shutdown()
        return 0

    def start(self) -> None:
        self.monitor.start()
        hk = self.cfg.get("hotkey", {}) or {}
        combo = str(hk.get("translate_clipboard") or "")
        if hk.get("enabled", True) and combo:
            if not self.hotkeys.register("translate_clipboard", combo):
                logger.warning("全局热键 %s 注册失败（可能被其他程序占用）；托盘图标仍可用", combo)
        self._start_tray()
        if self.cfg.get("ocr.warmup", True):
            self._worker.submit(self._warmup)
        self.root.after(50, self._poll_ui_queue)
        logger.info("轻译已启动：Win+Shift+S 截图后点托盘「译」图标翻译，或按 %s", combo or "(未配置热键)")

    def _warmup(self) -> None:
        """后台预热 OCR（工作线程）：把首次加载的十几秒藏到用户看不见的地方。"""
        try:
            self.pipeline.warmup()
        except Exception:  # noqa: BLE001 —— 预热失败不影响使用，首次翻译时会再尝试加载
            logger.warning("OCR 预热失败（首次翻译时会重试加载）", exc_info=True)

    def _shutdown(self) -> None:
        if getattr(self, "_closing", False):
            return
        self._closing = True
        self._remove_pid()
        logger.info("轻译正在退出…")
        for closer in (self.monitor.stop, self.hotkeys.stop):
            try:
                closer()
            except Exception:
                logger.exception("退出清理失败（忽略）")
        self._worker.shutdown(wait=False, cancel_futures=True)
        if self._tray is not None:
            try:
                self._tray.stop()
            except Exception:
                pass
        for closer in (self.result_window.close, self.root.destroy):
            try:
                closer()
            except Exception:
                pass

    # ---------- 剪贴板 / 热键 ----------

    def _on_clipboard_image(self, image: Image.Image, source: str) -> None:
        """在监控线程被调用：只缓存最新截图（托盘左键/热键都会用到），不弹任何界面。"""
        self._last_image = image
        logger.debug("捕获新截图（%s，%sx%s）", source, *image.size)

    def _on_hotkey(self, name: str) -> None:
        """在热键消息线程被调用。"""
        if name == "translate_clipboard":
            self._submit_ui(self.submit_translate_last_silent)

    # ---------- 翻译主流程 ----------

    def submit_translate_last(self) -> None:
        """翻译剪贴板中的最新图片（主线程调用）。"""
        self._translate_last(silent_when_empty=False)

    def submit_translate_last_silent(self) -> None:
        """热键入口：剪贴板没图时静默忽略（不弹卡片抢焦点，不打扰）。"""
        self._translate_last(silent_when_empty=True)

    def _translate_last(self, silent_when_empty: bool) -> None:
        with self._busy_lock:
            if self._busy:
                logger.debug("已有翻译在进行，忽略本次触发")
                return
            self._busy = True

        # 优先当前剪贴板（用户刚截的图），剪贴板没有图再回退最近缓存的截图
        image = grab_clipboard_image()
        if not isinstance(image, Image.Image):
            image = self._last_image
        if not isinstance(image, Image.Image):
            with self._busy_lock:
                self._busy = False
            if silent_when_empty:
                logger.debug("剪贴板里没有图片，热键触发已忽略")
                return
            self._submit_ui(lambda: self.result_window.show_error(
                "剪贴板里没有图片。\n先用 Win+Shift+S 截一张图，再点托盘「译」图标或按热键。"))
            return

        def _show_loading() -> None:
            self.result_window.close()
            if self.pipeline.is_warm:
                note = "正在识别与翻译…"
            else:
                note = "首次使用：正在加载 OCR 模型（约 10~20 秒，仅此一次）…"
            self.result_window.show_loading(note)

        self._submit_ui(_show_loading)
        self._worker.submit(self._run_pipeline, image)

    def _run_pipeline(self, image: Image.Image) -> None:
        try:
            result = self.pipeline.run(image)
        except Exception:
            logger.exception("管线出现未预期异常")
            result = PipelineResult(ok=False, error="发生未预期的错误，详情见日志 logs/sniptrans.log")
        self._submit_ui(lambda: self._on_pipeline_done(result))

    def _on_pipeline_done(self, result: PipelineResult) -> None:
        with self._busy_lock:
            self._busy = False
        if result.ok:
            self.result_window.show_result(result)
        else:
            self.result_window.show_error(result.error or "未知错误")

    def translate_selection_async(self, text: str, done: Callable[[str], None]) -> None:
        """异步翻译"选中即译"的选中文本；完成后在主线程回调 done(译文)。"""

        def worker() -> None:
            try:
                translator = self.pipeline.ensure_translator()
                section = self.cfg["translate"]
                out = translator.translate(
                    text,
                    str(section.get("source_lang", "auto")),
                    str(section.get("target_lang", "zh-CN")),
                )
            except Exception as exc:  # noqa: BLE001 —— 查词失败也要给用户可见反馈
                out = f"翻译失败：{exc}"
            self._submit_ui(lambda: done(out))

        self._worker.submit(worker)

    # ---------- UI 队列 ----------

    def _submit_ui(self, fn: Callable[[], None]) -> None:
        self._ui_queue.put(fn)

    def _poll_ui_queue(self) -> None:
        if self._closing:
            return
        try:
            while True:
                fn = self._ui_queue.get_nowait()
                try:
                    fn()
                except Exception:
                    logger.exception("UI 回调执行失败")
        except queue.Empty:
            pass
        self.root.after(50, self._poll_ui_queue)

    # ---------- 托盘 ----------

    def _start_tray(self) -> None:
        try:
            import pystray
        except ImportError:
            logger.warning("未安装 pystray，托盘图标不可用（pip install pystray）")
            return
        menu = pystray.Menu(
            # 左键点托盘图标 = 翻译剪贴板里的最新截图（default 动作）
            pystray.MenuItem("翻译剪贴板图片", self._on_tray_translate, default=True),
            pystray.MenuItem("打开配置文件", self._on_tray_open_config),
            pystray.MenuItem("退出", self._on_tray_quit),
        )
        self._tray = pystray.Icon("sniptrans", make_tray_icon(), "轻译 SnipTrans —— 左键点此图标翻译", menu)
        self._tray.run_detached()

    def _on_tray_translate(self, icon, item) -> None:
        """托盘图标左键（pystray 线程）：marshal 到主线程执行。"""
        self._submit_ui(self.submit_translate_last)

    def _on_tray_open_config(self, icon, item) -> None:
        try:
            os.startfile(str(self.cfg.path))  # noqa: S606 —— 打开 json 交给默认编辑器
        except Exception:
            logger.exception("打开配置文件失败")

    def _on_tray_quit(self, icon, item) -> None:
        self._submit_ui(self._shutdown)

    # ---------- 其他 ----------

    @staticmethod
    def _write_pid() -> None:
        """写 PID 文件，供启动器「停止」按钮定位本进程。"""
        try:
            PID_FILE.parent.mkdir(parents=True, exist_ok=True)
            PID_FILE.write_text(str(os.getpid()), encoding="utf-8")
        except OSError:
            logger.warning("写入 PID 文件失败（启动器「停止」按钮将无法定位本进程）", exc_info=True)

    @staticmethod
    def _remove_pid() -> None:
        try:
            PID_FILE.unlink(missing_ok=True)
        except OSError:
            pass

    @staticmethod
    def _enable_dpi_awareness() -> None:
        """高 DPI 屏上让 Windows 不做位图拉伸（否则界面模糊）。必须在创建 Tk() 之前调用。"""
        try:
            import ctypes

            try:
                ctypes.windll.shcore.SetProcessDpiAwareness(1)  # Win 8.1+：系统 DPI 感知
            except (AttributeError, OSError):
                ctypes.windll.user32.SetProcessDPIAware()  # Win 7 兜底
        except Exception:  # noqa: BLE001 —— 非 Windows 或 API 缺失：忽略，不影响运行
            pass

    @staticmethod
    def _check_single_instance():
        """Windows 下用命名互斥量保证单实例；返回互斥量句柄。"""
        try:
            import ctypes

            handle = ctypes.windll.kernel32.CreateMutexW(None, False, "Local\\SnipTransSingleInstance")
            if ctypes.windll.kernel32.GetLastError() == 183:  # ERROR_ALREADY_EXISTS
                raise SystemExit("轻译已在运行中（可查看托盘区「译」图标）。")
            return handle
        except AttributeError:
            logger.debug("非 Windows 平台，跳过单实例检查")
            return None
