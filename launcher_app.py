"""启动器界面：Codex 式浅色极简风。一个主动作「启动轻译」，环境自动补齐。

线程约定：耗时操作（探测/安装/启停）在后台线程，结果经 queue 回到主线程刷新。
仅样式重构：所有回调与逻辑与原版一致。
"""
from __future__ import annotations

import logging
import os
import queue
import sys
import threading
import tkinter as tk
from typing import Callable

from sniptrans import __version__
from sniptrans.launcher import env
from sniptrans.paths import CONFIG_FILE
from sniptrans.ui import apply_font

logger = logging.getLogger("sniptrans.launcher")

# Codex-like light palette
BG = "#FFFFFF"
PANEL = "#F7F7F8"
BORDER = "#E5E5E5"
TEXT = "#111111"
SUBTLE = "#6B6B6B"
PRIMARY = "#111111"
PRIMARY_HOVER = "#2A2A2A"
SECONDARY = "#F0F0F0"
SECONDARY_HOVER = "#E6E6E6"
_OK = "#16A34A"
_WARN = "#B45309"
_ERR = "#DC2626"
_LOG_FILE = env.PROJECT_ROOT / "logs" / "sniptrans.log"


class LauncherApp:
    """轻译启动器主窗口。"""

    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self._queue: "queue.Queue[tuple[str, object]]" = queue.Queue()
        self._busy = False
        self._status = env.EnvStatus()
        root.title("")
        root.configure(bg=BG)
        root.geometry("340x200")
        root.minsize(320, 180)
        root.overrideredirect(True)
        self._maximized=False
        self._restore_geo=None
        self._build()
        self._log(f"v{__version__} · Python {env.python_version()}")
        self.refresh()
        root.after(100, self._poll)

    def _build(self) -> None:
        # Mac traffic lights + draggable title bar
        bar = tk.Frame(self.root, bg=BG, height=36)
        bar.pack(fill="x"); bar.pack_propagate(False)
        for color, cmd in [("#FF5F57", self._close), ("#FEBC2E", self._minimize), ("#28C840", self._toggle_max)]:
            c = tk.Canvas(bar, width=14, height=14, bg=BG, highlightthickness=0, bd=0, cursor="hand2")
            c.create_oval(1,1,13,13, fill=color, outline="")
            c.pack(side="left", padx=(10 if color=="#FF5F57" else 4, 0), pady=11)
            c.bind("<Button-1>", lambda e, f=cmd: f())
        for w in (bar,):
            w.bind("<Button-1>", self._drag_start); w.bind("<B1-Motion>", self._drag_move)
        tk.Frame(self.root, bg=BORDER, height=1).pack(fill="x")
        btns = tk.Frame(self.root, bg=BG)
        btns.pack(fill="both", expand=True, padx=20, pady=28)
        btns.columnconfigure(0, weight=3); btns.columnconfigure(1, weight=2)
        # primary button: whole background = state (red=Start yellow=Starting green=Running), no dot
        self._primary_bg, self._primary_hover_bg, self._primary_fg = "#E5484D", "#D13438", "#FFFFFF"
        pf = tk.Frame(btns, bg=self._primary_bg, cursor="hand2",
                      highlightbackground=self._primary_bg, highlightthickness=1)
        pf.grid(row=0, column=0, sticky="nsew", padx=(0,10), ipady=10)
        self._btn_primary = tk.Label(pf, text="Start", bg=self._primary_bg,
                                     fg=self._primary_fg, cursor="hand2")
        apply_font(self._btn_primary, 11, "bold")
        self._btn_primary.pack(expand=True)
        self._primary_frame = pf
        for w in (pf, self._btn_primary):
            w.bind("<Button-1>", lambda e: self.on_primary() if not self._busy else None)
            w.bind("<Enter>", lambda e: self._primary_hover(True))
            w.bind("<Leave>", lambda e: self._primary_hover(False))
        self._button(btns, "Log", self.on_open_log).grid(row=0, column=1, sticky="nsew", ipady=10)

    def _drag_start(self, e): self._dx, self._dy = e.x_root-self.root.winfo_x(), e.y_root-self.root.winfo_y()
    def _drag_move(self, e):
        if not self._maximized: self.root.geometry(f"+{e.x_root-self._dx}+{e.y_root-self._dy}")
    def _close(self): self.root.destroy()
    def _minimize(self):
        try:
            import ctypes; ctypes.windll.user32.ShowWindow(ctypes.windll.user32.GetAncestor(self.root.winfo_id(),2),6)
        except Exception: self.root.iconify()
    def _toggle_max(self):
        if self._maximized:
            self.root.geometry(self._restore_geo or "340x200"); self._maximized=False
        else:
            self._restore_geo=self.root.geometry(); self.root.geometry(f"{self.root.winfo_screenwidth()}x{self.root.winfo_screenheight()}+0+0"); self._maximized=True

    def _button(self, parent, text, command, primary=False, big=False):
        bg = PRIMARY if primary else SECONDARY
        fg = "#FFFFFF" if primary else TEXT
        hover = PRIMARY_HOVER if primary else SECONDARY_HOVER
        btn = tk.Label(parent, text=text, bg=bg, fg=fg, cursor="hand2",
                       padx=18, pady=10,
                       highlightbackground=BORDER if not primary else PRIMARY, highlightthickness=1)
        apply_font(btn, 11, "bold" if primary else "normal")
        def _enter(_e):
            if str(btn.cget("state")) != "disabled": btn.configure(bg=hover)
        def _leave(_e): btn.configure(bg=bg)
        def _click(_e):
            if str(btn.cget("state")) != "disabled": command()
        btn.bind("<Enter>", _enter); btn.bind("<Leave>", _leave); btn.bind("<Button-1>", _click)
        return btn

    def _primary_hover(self, on):
        bg = self._primary_hover_bg if on and not self._busy else self._primary_bg
        self._primary_frame.configure(bg=bg, highlightbackground=bg)
        self._btn_primary.configure(bg=bg, fg=self._primary_fg)

    def refresh(self):
        if self._busy: return
        self._set_busy(True)
        threading.Thread(target=self._probe_worker, name="launcher-probe", daemon=True).start()

    def _probe_worker(self):
        try: status = env.probe()
        except Exception:
            logger.exception("环境探测异常"); status = env.EnvStatus()
        self._queue.put(("status", status))

    def _apply_status(self, status):
        self._status = status
        self._set_busy(False)

    def _set_busy(self, busy, primary_text=None):
        self._busy = busy
        # (text, bg, hover_bg, fg) — whole button changes color, no dot
        if busy:
            text, bg, hover, fg = "Starting", "#FEBC2E", "#F5B01E", "#111111"
        elif self._status.running:
            text, bg, hover, fg = "Running", "#28C840", "#22B038", "#FFFFFF"
        else:
            text, bg, hover, fg = "Start", "#E5484D", "#D13438", "#FFFFFF"
        self._primary_bg, self._primary_hover_bg, self._primary_fg = bg, hover, fg
        self._primary_frame.configure(bg=bg, highlightbackground=bg)
        self._btn_primary.configure(text=text, bg=bg, fg=fg)

    def on_primary(self):
        if self._busy or self._status.running: return
        self._set_busy(True)
        threading.Thread(target=self._primary_worker, name="launcher-primary", daemon=True).start()

    def _primary_worker(self):
        try:
            if not env.venv_exists() and not env.create_venv(self._log_threadsafe):
                self._queue.put(("error", "虚拟环境创建失败，详见下方日志")); return
            if not env.probe_deps():
                if not env.install_deps(self._log_threadsafe):
                    self._queue.put(("error", "依赖安装失败，详见下方日志；请重启启动器再试")); return
            self._queue.put(("phase", "正在启动轻译…"))
            if not env.start_app():
                self._queue.put(("error", "启动失败：请查看日志")); return
            if env.wait_running(timeout=12.0):
                self._queue.put(("phase", "轻译已启动，托盘区出现「译」图标"))
            else:
                self._queue.put(("warn", "启动后未检测到运行状态：请打开日志查看原因"))
        except Exception:
            logger.exception("启动流程异常"); self._queue.put(("error", "发生异常，详见日志"))
        finally:
            self._queue.put(("status", env.probe()))

    def on_stop(self):
        if self._busy or not self._status.running: return
        self._set_busy(True); self._log("停止轻译…")
        def _worker():
            ok = env.stop_app()
            self._queue.put(("phase" if ok else "warn", "轻译已停止" if ok else "停止失败：请右键托盘图标选择「退出」"))
            self._queue.put(("status", env.probe()))
        threading.Thread(target=_worker, name="launcher-stop", daemon=True).start()

    def on_open_config(self):
        if CONFIG_FILE.exists(): os.startfile(str(CONFIG_FILE))
        else: self._log("配置文件会在轻译首次启动时自动生成。")

    def on_open_log(self):
        if _LOG_FILE.exists(): os.startfile(str(_LOG_FILE))
        else: self._log("日志文件会在轻译首次启动后生成。")

    def on_open_dir(self):
        os.startfile(str(env.PROJECT_ROOT))

    def _log(self, text):
        pass  # 无日志区：仅保留「打开日志」按钮查看文件

    def _log_threadsafe(self, text): self._queue.put(("log", text))

    def _poll(self):
        try:
            while True:
                kind, payload = self._queue.get_nowait()
                if kind == "log": self._log(str(payload))
                elif kind == "status": self._apply_status(payload); continue
                elif kind == "phase":
                    self._log(str(payload)); self._set_busy(True)
                elif kind == "warn": self._log("⚠ " + str(payload))
                elif kind == "error": self._log("✗ " + str(payload))
        except queue.Empty: pass
        self.root.after(100, self._poll)


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    try:
        env.LOG_DIR.mkdir(parents=True, exist_ok=True)
        logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s",
                            filename=str(env.LOG_DIR / "launcher.log"), encoding="utf-8")
    except OSError: pass
    if "--check" in argv:
        status = env.probe(); report = env.LOG_DIR / "launcher-check.txt"
        report.write_text(f"frozen={getattr(sys, 'frozen', False)}\nroot={env.PROJECT_ROOT}\npython={env.python_version()}\nbase_python={env.find_base_python()}\nvenv={status.venv}\ndeps={status.deps}\nrunning={status.running}\npid={status.pid}\n", encoding="utf-8")
        return 0 if (status.venv and status.deps) else 2
    env.enable_dpi_awareness()
    root = tk.Tk(); LauncherApp(root); root.mainloop(); return 0


if __name__ == "__main__":
    sys.exit(main())
