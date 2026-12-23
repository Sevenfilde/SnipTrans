"""轻译启动器（极简）：一行状态、一枚按键。

没有停止/重新检测/打开配置/打开日志等按键，没有日志区：
- 运行状态每 2 秒自动感知（互斥量探测，零开销），托盘退出后按钮自动变回「启动」；
- 首次使用点主键自动补齐环境（建 venv → 装依赖 → 启动），活动行显示当前阶段与耗时；
- 明细日志在 logs/launcher.log 与 logs/sniptrans.log，界面不留痕迹。

线程约定：耗时操作在后台线程，结果经 queue 回到主线程刷新。
"""
from __future__ import annotations

import logging
import queue
import sys
import threading
import time
import tkinter as tk
from typing import Callable

from sniptrans import __version__
from sniptrans.launcher import env
from sniptrans.ui import apply_font

BG = "#FFFFFF"
FG = "#1B1B1B"
MUTED = "#8A8A8A"
PANEL = "#F4F4F4"
BORDER = "#E0E0E0"
OK = "#07C160"
_ERR = "#D93025"

_LOG = logging.getLogger("sniptrans.launcher")


class LauncherApp:
    """极简启动器窗口：一个状态点、一行状态、一枚主按键、一行活动。"""

    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self._queue: "queue.Queue[tuple[str, object]]" = queue.Queue()
        self._busy = False
        self._busy_since = 0.0
        self._running = False
        self._pid: int | None = None
        self._deps_ready: bool | None = None  # None=尚未探测
        self._last_phase = ""

        root.title(f"轻译 SnipTrans {__version__}")
        root.configure(bg=BG)
        root.geometry("420x230")
        root.resizable(False, False)
        self._build()
        self._set_idle_ui()
        threading.Thread(target=self._probe_worker, name="launcher-probe", daemon=True).start()
        self.root.after(100, self._poll)

    # ------------------------------------------------------------ 构建

    def _build(self) -> None:
        outer = tk.Frame(self.root, bg=BG, padx=30, pady=26)
        outer.pack(fill="both", expand=True)

        title = tk.Label(outer, text="轻译 SnipTrans", bg=BG, fg=FG, anchor="w")
        apply_font(title, 13, "bold")
        title.pack(fill="x")
        slogan = tk.Label(outer, text="Win+Shift+S 截图，左键点托盘「译」图标翻译", bg=BG, fg=MUTED, anchor="w")
        apply_font(slogan, 9)
        slogan.pack(fill="x", pady=(4, 18))

        status_row = tk.Frame(outer, bg=BG)
        status_row.pack(fill="x")
        self._dot = tk.Label(status_row, text="●", bg=BG, fg=MUTED)
        apply_font(self._dot, 10)
        self._dot.pack(side="left")
        self._status = tk.Label(status_row, text="正在检测环境…", bg=BG, fg=MUTED, anchor="w")
        apply_font(self._status, 10)
        self._status.pack(side="left", padx=(8, 0))

        self._activity = tk.Label(outer, text="", bg=BG, fg=MUTED, anchor="w")
        apply_font(self._activity, 9)
        self._activity.pack(fill="x", pady=(6, 12))

        self._btn = tk.Label(outer, text="启动轻译", bg=PANEL, fg=FG, cursor="hand2",
                             pady=9, anchor="center",
                             highlightthickness=1, highlightbackground=BORDER)
        apply_font(self._btn, 11)
        self._btn.pack(fill="x", ipadx=0)
        self._btn.bind("<Button-1>", self._on_click)
        self._btn.bind("<Enter>", lambda _e: self._hover(True))
        self._btn.bind("<Leave>", lambda _e: self._hover(False))

    def _hover(self, entered: bool) -> None:
        if self._busy:
            return
        self._btn.configure(bg="#ECECEC" if entered else PANEL)

    # ------------------------------------------------------------ 状态机

    def _set_idle_ui(self) -> None:
        """按当前缓存状态刷新空闲态 UI。"""
        self._activity.configure(text="")
        if self._running:
            pid = f" · PID {self._pid}" if self._pid else ""
            self._dot.configure(fg=OK)
            self._status.configure(text=f"运行中{pid} · 托盘区「译」图标", fg=MUTED)
            text = "停止"
        else:
            self._dot.configure(fg=MUTED)
            if self._deps_ready:
                self._status.configure(text="未运行", fg=MUTED)
                text = "启动轻译"
            elif self._deps_ready is None:
                self._status.configure(text="正在检测环境…", fg=MUTED)
                text = "启动轻译"
            else:
                self._status.configure(text="依赖未安装", fg=MUTED)
                text = "安装依赖并启动"
        self._btn.configure(text=text, state="normal", fg=FG, bg=PANEL)

    def _set_busy_ui(self, phase: str) -> None:
        self._busy = True
        self._busy_since = time.monotonic()
        self._last_phase = phase
        self._btn.configure(state="disabled", fg=MUTED, bg=PANEL)
        self._activity.configure(text=phase)

    # ------------------------------------------------------------ 主按键

    def _on_click(self, _event: object = None) -> None:
        if self._busy:
            return
        if self._running:
            self._set_busy_ui("正在停止…")
            threading.Thread(target=self._stop_worker, name="launcher-stop", daemon=True).start()
            return
        self._set_busy_ui("正在准备…")
        threading.Thread(target=self._start_worker, name="launcher-start", daemon=True).start()

    def _start_worker(self) -> None:
        try:
            if not env.venv_exists() and not env.create_venv(self._phase):
                self._queue.put(("fail", "虚拟环境创建失败"))
                return
            if not env.probe_deps():
                self._queue.put(("phase", "正在安装依赖（首次约几分钟）…"))
                if not env.install_deps(lambda _line: None):
                    self._queue.put(("fail", "依赖安装失败，详见 logs/launcher.log"))
                    return
            self._queue.put(("phase", "正在启动轻译…"))
            if not env.start_app() or not env.wait_running(timeout=12.0):
                self._queue.put(("fail", "启动失败，详见 logs/sniptrans.log"))
                return
            self._queue.put(("phase", "轻译已启动，托盘区出现「译」图标"))
        except Exception:  # noqa: BLE001
            _LOG.exception("启动流程异常")
            self._queue.put(("fail", "发生异常，详见日志"))
        finally:
            self._queue.put(("refresh", None))

    def _stop_worker(self) -> None:
        ok = env.stop_app()
        self._queue.put(("phase", "轻译已停止" if ok else "停止失败：请右键托盘图标退出"))
        self._queue.put(("refresh", None))

    def _probe_worker(self) -> None:
        try:
            status = env.probe()
        except Exception:  # noqa: BLE001
            _LOG.exception("环境探测异常")
            status = env.EnvStatus()
        self._queue.put(("probed", status))

    # ------------------------------------------------------------ 后台消息与轮询

    def _phase(self, text: str) -> None:
        self._queue.put(("phase", text))

    def _poll(self) -> None:
        try:
            while True:
                kind, payload = self._queue.get_nowait()
                if kind == "phase":
                    if not self._busy_since:
                        self._busy_since = time.monotonic()
                    self._last_phase = str(payload)
                elif kind == "probed":
                    status = payload  # type: ignore[union-attr]
                    self._deps_ready = status.deps
                    self._running = status.running
                    self._pid = status.pid
                    self._busy = False
                    self._busy_since = 0.0
                    self._set_idle_ui()
                elif kind == "fail":
                    self._busy = False
                    self._busy_since = 0.0
                    self._dot.configure(fg=_ERR)
                    self._status.configure(text=str(payload), fg=MUTED)
                    self._activity.configure(text="")
                    self._btn.configure(state="normal", fg=FG)
                elif kind == "refresh":
                    # 完整重探（含 PID 与依赖状态），probe 回来后自动回到空闲态
                    self._busy = False
                    self._busy_since = 0.0
                    threading.Thread(target=self._probe_worker, name="launcher-probe", daemon=True).start()
        except queue.Empty:
            pass

        # 忙碌时刷新活动行的耗时
        if self._busy and self._busy_since:
            self._activity.configure(text=f"{self._last_phase}  {int(time.monotonic() - self._busy_since)}s")

        # 空闲时每 2s 自动感知运行状态（托盘退出后按钮自动复原）
        now = time.monotonic()
        if now - getattr(self, "_last_autocheck", 0.0) >= 2.0:
            self._last_autocheck = now
            if not self._busy:
                running = env.is_running()
                if running != self._running or (running and env.read_pid() != self._pid):
                    threading.Thread(target=self._probe_worker, name="launcher-probe", daemon=True).start()

        self.root.after(100, self._poll)


def main(argv: list[str] | None = None) -> int:
    """入口。--check：无界面自检（打包验证用），结果写 logs/launcher-check.txt。"""
    argv = list(sys.argv[1:] if argv is None else argv)
    try:
        env.LOG_DIR.mkdir(parents=True, exist_ok=True)
        logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s",
                            filename=str(env.LOG_DIR / "launcher.log"), encoding="utf-8")
    except OSError:
        pass
    if "--check" in argv:
        status = env.probe()
        report = env.LOG_DIR / "launcher-check.txt"
        report.write_text(
            f"frozen={getattr(sys, 'frozen', False)}\nroot={env.PROJECT_ROOT}\n"
            f"python={env.python_version()}\nbase_python={env.find_base_python()}\n"
            f"venv={status.venv}\ndeps={status.deps}\nrunning={status.running}\npid={status.pid}\n",
            encoding="utf-8",
        )
        return 0 if (status.venv and status.deps) else 2
    env.enable_dpi_awareness()
    root = tk.Tk()
    LauncherApp(root)
    root.mainloop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
