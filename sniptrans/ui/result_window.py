"""翻译结果卡片：原文、译文两个单元，各自带一枚「复制」。

张小龙式：两个单元就是用户要的两样东西——原图里写了什么、翻译是什么。
Esc / 红灯即走；复制后有 1.2s 的「已复制 ✓」反馈；默认停靠右上角顶端。
在原文里选中词句：淡绿条给出所选内容的精确翻译，译文对应单元同步高亮。

cfg 键：
  - auto_copy_translation: bool  出结果时自动复制译文（默认 False）

线程约定：所有公开方法只在 tkinter 主线程被调用；内部不新建线程。
"""
from __future__ import annotations

import logging
import sys
import tkinter as tk
from typing import Any, Callable

from sniptrans.align import segments_from_units
from . import ACCENT, BG, PANEL, SUBTLE, TEXT, apply_font, dock_corner, system_dpi_scale

_LOG = logging.getLogger("sniptrans.ui")

_WIN_W, _WIN_H = 520, 440
_TITLEBAR_H = 32                     # 自绘标题栏（Mac 红绿灯）高度
_DOCK_RIGHT, _DOCK_TOP = 24, 24      # 停靠在右上角顶端
_COPY_FEEDBACK_MS = 1200
_DOTS_INTERVAL_MS = 400
_BTN_HOVER = "#ECECEC"
_ACCENT_HOVER = "#1BD472"
_SELECT_BG = "#CDEBD9"              # 浅色主题下的选中高亮（淡绿）
_ERROR_FG = "#B26B00"               # 浅色下的暖橙警示
_HIGHLIGHT = "#DFF2E6"              # 选区翻译条 / 译文对应单元：淡绿高亮
_MAC_RED, _MAC_YELLOW, _MAC_GREEN = "#FF5F57", "#FEBC2E", "#28C840"  # Mac 红绿灯
_TITLEBAR_H = 36
_HINT_TEXT = "可检查网络，或在 config.json 切换翻译通道 / 运行 python -m sniptrans --check 自检"


def _safe(action: Callable[[], object]) -> None:
    try:
        action()
    except tk.TclError:
        pass


class ResultWindow:
    """翻译结果卡片：原文 / 译文两个单元 + 复制、关闭。三态复用同一个 Toplevel。

    线程约定：show_loading / show_result / show_error / close 只在 tkinter
    主线程被调用。
    """

    def __init__(self, root: tk.Misc, cfg: dict,
                 lookup: Callable[[str, Callable[[str], None]], None] | None = None) -> None:
        """lookup(text, done)：异步翻译选中文本，完成后在主线程回调 done(译文)。

        由 app 注入（复用管线翻译器与工作线程），"选中即译"靠它实现。
        """
        self._root = root
        self._lookup = lookup
        self._auto_copy = bool(cfg.get("auto_copy_translation", False))

        self._dots_after: str | None = None
        self._sel_after: str | None = None
        self._sel_gen = 0
        self._sel_cache: dict[str, str] = {}                      # 选中文本 → 译文（本次结果内缓存）
        self._pending_copy: dict[tk.Label, tuple[str, str]] = {}  # 按钮 -> (after_id, 原文案)
        self._btn_labels: dict[tk.Label, str] = {}                # 按钮 -> 静态文案
        self._size: tuple[int, int] = (_WIN_W, _WIN_H + _TITLEBAR_H)
        self._zoomed = False
        self._prev_geom: str | None = None
        self._drag_off: tuple[int, int] | None = None

        self._build()

    # ------------------------------------------------------------ 构建

    def _build(self) -> None:
        self._win = tk.Toplevel(self._root)
        self._win.withdraw()                    # 构造即隐藏，绝不闪现
        self._win.configure(bg=BG)
        self._win.overrideredirect(True)        # 无边框：自绘 Mac 红绿灯标题栏
        self._win.resizable(False, False)
        self._win.geometry(f"{_WIN_W}x{_WIN_H + _TITLEBAR_H}")
        _safe(lambda: self._win.attributes("-topmost", True))
        self._win.bind("<Configure>", self._on_configure)
        self._win.bind("<Escape>", lambda _event: self.close())
        self._apply_round_corners()

        self._build_titlebar()
        self._loading_frame = self._build_loading()
        self._result_frame = self._build_result()
        self._error_frame = self._build_error()

    def _build_titlebar(self) -> None:
        """自绘标题栏：左侧「轻译」，右上角 Mac 式红黄绿三键；按住可拖动窗口。"""
        bar = tk.Frame(self._win, bg=BG, height=_TITLEBAR_H)
        bar.pack(fill="x", side="top")
        bar.pack_propagate(False)
        self._titlebar = bar

        title = tk.Label(bar, text="轻译", bg=BG, fg=SUBTLE)
        apply_font(title, 9)
        title.pack(side="left", padx=(14, 0))

        self._traffic_commands = {
            "red": self.close,
            "yellow": self._minimize,
            "green": self._toggle_zoom,
        }
        for name, color in (("green", _MAC_GREEN), ("yellow", _MAC_YELLOW), ("red", _MAC_RED)):
            light = tk.Canvas(bar, width=16, height=16, bg=BG, highlightthickness=0)
            light.create_oval(1, 1, 15, 15, fill=color, outline="")
            light.pack(side="right", padx=(4, 8 if name == "red" else 4), pady=10)
            light.bind("<Button-1>", lambda _e, cmd=self._traffic_commands[name]: cmd())

        for widget in (bar, title):
            widget.bind("<Button-1>", self._tb_press)
            widget.bind("<B1-Motion>", self._tb_drag)

    def _tb_press(self, event: tk.Event) -> None:
        if self._zoomed:
            return
        self._drag_off = (event.x_root - self._win.winfo_x(),
                          event.y_root - self._win.winfo_y())

    def _tb_drag(self, event: tk.Event) -> None:
        if not self._drag_off or self._zoomed:
            return
        x = event.x_root - self._drag_off[0]
        y = event.y_root - self._drag_off[1]
        self._win.geometry(f"+{x}+{y}")

    def _minimize(self) -> None:
        _safe(self._win.iconify)

    def _apply_round_corners(self) -> None:
        """窗口四角圆角：Win11 走 DWM 原生圆角（抗锯齿）；失败回退区域裁剪（有锯齿）。"""
        if sys.platform != "win32":
            return
        try:
            import ctypes

            hwnd = ctypes.windll.user32.GetParent(self._win.winfo_id())
            if not hwnd:
                return
            preference = ctypes.c_int(2)  # DWMWCP_ROUND
            if ctypes.windll.dwmapi.DwmSetWindowAttribute(
                    hwnd, 33, ctypes.byref(preference), ctypes.sizeof(preference)) == 0:
                return
            width = max(self._win.winfo_width(), self._win.winfo_reqwidth(), 1)
            height = max(self._win.winfo_height(), self._win.winfo_reqheight(), 1)
            region = ctypes.windll.gdi32.CreateRoundRectRgn(0, 0, width + 1, height + 1, 16, 16)
            ctypes.windll.user32.SetWindowRgn(hwnd, region, True)
        except Exception:  # noqa: BLE001 —— 圆角是装饰，失败不影响功能
            pass

    def _toggle_zoom(self) -> None:
        """绿灯：最大化 / 还原（无边框窗口用几何切换）。"""
        try:
            if self._zoomed:
                self._zoomed = False
                self._win.geometry(self._prev_geom or f"{_WIN_W}x{_WIN_H + _TITLEBAR_H}")
            else:
                sw, sh = self._win.winfo_screenwidth(), self._win.winfo_screenheight()
                self._prev_geom = self._win.geometry()
                self._zoomed = True
                self._win.geometry(f"{sw}x{sh}+0+0")
            self._win.update_idletasks()
            self._apply_round_corners()  # 尺寸变化后重应用区域回退方案的圆角
        except tk.TclError:
            pass

    def _build_loading(self) -> tk.Frame:
        frame = tk.Frame(self._win, bg=BG, padx=18, pady=16)
        row = tk.Frame(frame, bg=BG)
        row.pack(anchor="w", pady=(4, 0))
        self._loading_note = tk.Label(row, text="正在识别与翻译…", bg=BG, fg=SUBTLE)
        apply_font(self._loading_note)
        self._loading_note.pack(side="left")
        self._loading_dots = tk.Label(row, text="", bg=BG, fg=SUBTLE,
                                      width=4, anchor="w")  # 固定宽度防抖动
        apply_font(self._loading_dots)
        self._loading_dots.pack(side="left")
        return frame

    def _build_unit(self, parent: tk.Misc, title: str, font_size: int,
                    rows: int, expand: bool) -> tuple[tk.Text, tk.Label, tk.Frame]:
        """构造一个单元：小标题 + 「复制」小键 + 只读文本区。返回 (文本, 复制键, 头部)。"""
        head = tk.Frame(parent, bg=BG)
        head.pack(fill="x", pady=(0, 3))
        label = tk.Label(head, text=title, bg=BG, fg=SUBTLE)
        apply_font(label, 9)
        label.pack(side="left")

        wrap = tk.Frame(parent, bg=PANEL)
        text = tk.Text(wrap, height=rows, wrap="word", state="disabled",
                       bg=PANEL, fg=TEXT, relief="flat", bd=0,
                       padx=12, pady=10, selectbackground=_SELECT_BG,
                       insertontime=0)  # 只读：不显示输入光标
        apply_font(text, font_size)
        bar = tk.Scrollbar(wrap, command=text.yview)
        text.configure(yscrollcommand=bar.set)
        text.pack(side="left", fill="both", expand=True)
        bar.pack(side="right", fill="y")
        wrap.pack(fill="both" if expand else "x", expand=expand)
        btn = self._make_copy_key(head, text)
        return text, btn, head

    def _make_copy_key(self, head: tk.Frame, text: tk.Text) -> tk.Label:
        """单元右上角的小「复制」键：复制该单元文本，反馈「已复制 ✓」。"""
        btn = tk.Label(head, text="复制", bg=BG, fg=ACCENT, cursor="hand2")
        apply_font(btn, 9)
        btn.pack(side="right")

        def _click(_event: object) -> None:
            self._copy_unit(text, btn)

        btn.bind("<Button-1>", _click)
        self._btn_labels[btn] = "复制"
        return btn

    def _build_result(self) -> tk.Frame:
        frame = tk.Frame(self._win, bg=BG, padx=14, pady=12)
        self._orig_text, self._orig_copy, _orig_head = self._build_unit(
            frame, "原文", 10, rows=5, expand=False)

        # 选区即译条（淡绿）：创建但不布局，选中原文时才插入到译文区之前
        self._sel_frame = tk.Frame(frame, bg=_HIGHLIGHT)
        self._sel_label = tk.Label(self._sel_frame, text="", bg=_HIGHLIGHT, fg=TEXT,
                                   wraplength=_WIN_W - 70, justify="left", anchor="w")
        apply_font(self._sel_label, 10)
        self._sel_label.pack(fill="x", padx=10, pady=7)

        self._trans_text, self._trans_copy, self._trans_head = self._build_unit(
            frame, "译文", 12, rows=8, expand=True)
        # 译文对应单元高亮（淡绿，与选区条同色）
        self._trans_text.tag_configure("tgt_hl", background=_HIGHLIGHT)

        # 松开鼠标/选择变化 → 译文高亮 + 所选内容即时翻译（防抖 250ms）
        self._orig_text.bind("<ButtonRelease-1>", lambda _e: self._schedule_sel_lookup())
        self._orig_text.bind("<<Selection>>", lambda _e: self._schedule_sel_lookup())

        # 关闭走右上角红灯 / Esc——卡片不再放任何按键
        return frame

    def _build_error(self) -> tk.Frame:
        frame = tk.Frame(self._win, bg=BG, padx=18, pady=16)
        warn = tk.Label(frame, text="⚠", bg=BG, fg=_ERROR_FG)
        apply_font(warn, 18)
        warn.pack(anchor="w")

        wraplength = _WIN_W - 60
        self._error_msg = tk.Label(frame, text="", bg=BG, fg=TEXT,
                                   wraplength=wraplength, justify="left")
        apply_font(self._error_msg)
        self._error_msg.pack(anchor="w", pady=(10, 0))

        hint = tk.Label(frame, text=_HINT_TEXT, bg=BG, fg=SUBTLE,
                        wraplength=wraplength, justify="left")
        apply_font(hint, 9)
        hint.pack(anchor="w", pady=(10, 0))
        # 关闭走右上角红灯 / Esc
        return frame

    # ------------------------------------------------------------ 公开接口

    def show_loading(self, note: str = "正在识别与翻译…",
                     near: tuple[int, int] | None = None) -> None:
        """进入 loading 态：note + 动态省略号（每 400ms 轮换）。"""
        if not self._alive():
            return
        self._stop_dots()
        self._reset_copy_feedback()
        try:
            self._loading_note.configure(text=note)
            self._loading_dots.configure(text="")
        except tk.TclError:
            return
        self._switch_to(self._loading_frame)
        self._present(near)
        self._dots_after = self._win.after(_DOTS_INTERVAL_MS, self._tick_dots, 1)

    def show_result(self, result: Any) -> None:
        """展示结果：原文 / 译文两个单元（鸭子类型：ocr_text / translation）。"""
        if not self._alive():
            return
        self._stop_dots()
        self._reset_copy_feedback()
        ocr_text = str(getattr(result, "ocr_text", "") or "")
        translation = str(getattr(result, "translation", "") or "")
        self._set_text(self._orig_text, ocr_text)
        self._set_text(self._trans_text, translation)
        # 逐单元翻译 → 单元 i ↔ 译文第 i 行，映射精确；整段翻译路径不做译文高亮
        unit_spans = getattr(result, "unit_spans", None) or []
        self._segments = segments_from_units(unit_spans, translation)
        self._reset_selection()
        for btn in (self._orig_copy, self._trans_copy):
            _safe(lambda b=btn: b.configure(text=self._btn_labels[b]))

        self._switch_to(self._result_frame)
        self._present(None)
        if self._auto_copy:
            self._copy_unit(self._trans_text, self._trans_copy)

    def show_error(self, message: str, near: tuple[int, int] | None = None) -> None:
        """展示错误卡片：⚠ + message（支持换行）+ 自检提示 + 关闭。"""
        if not self._alive():
            return
        self._stop_dots()
        self._reset_copy_feedback()
        self._reset_selection()
        self._error_msg.configure(text=message or "翻译失败")
        self._switch_to(self._error_frame)
        self._present(near)

    def close(self) -> None:
        """收起卡片：withdraw，幂等；root 已销毁时静默。"""
        self._stop_dots()
        self._reset_copy_feedback()
        self._reset_selection()
        self._zoomed = False  # 下次弹出恢复常规尺寸与位置
        _safe(self._win.withdraw)

    # ------------------------------------------------------------ 内部：选中即译（淡绿高亮条）

    def _schedule_sel_lookup(self) -> None:
        """选择变化：防抖 250ms 后触发所选内容的即时翻译。"""
        if self._sel_after is not None:
            _safe(lambda a=self._sel_after: self._win.after_cancel(a))
        self._sel_after = self._win.after(250, self._do_sel_lookup)

    def _do_sel_lookup(self) -> None:
        self._sel_after = None
        if not self._alive():
            return
        try:
            pairs = self._orig_text.tag_ranges("sel")
            selected = self._orig_text.get("sel.first", "sel.last")
        except tk.TclError:
            pairs, selected = (), ""
        selected = selected.strip()

        # 译文对应单元高亮（淡绿）：逐单元翻译的精确映射，选中哪里亮哪里
        _safe(lambda: self._trans_text.tag_remove("tgt_hl", "1.0", "end"))
        if pairs and self._segments:
            s0 = self._to_offset(self._orig_text, str(pairs[0]))
            s1 = self._to_offset(self._orig_text, str(pairs[1]))
            if s1 < s0:
                s0, s1 = s1, s0
            for a0, a1, b0, b1 in self._segments:
                if s0 < a1 and a0 < s1:  # 选中区间与该单元有交集
                    t0 = self._from_offset(self._trans_text, b0)
                    self._trans_text.tag_add("tgt_hl", t0, self._from_offset(self._trans_text, b1))
                    self._trans_text.see(t0)

        if not selected:
            self._hide_sel_strip()
            return
        if selected in self._sel_cache:  # 本次结果内已查过，直接显示
            self._show_sel_strip(selected, self._sel_cache[selected])
            return
        if self._lookup is None:
            return
        self._show_sel_strip(selected, None)  # 先显示"翻译中"
        self._sel_gen += 1
        gen = self._sel_gen

        def done(translation: str) -> None:
            if gen != self._sel_gen or not self._alive():
                return  # 已有更新的选择，丢弃过期结果
            self._sel_cache[selected] = translation
            self._show_sel_strip(selected, translation)

        try:
            self._lookup(selected, done)
        except Exception:  # noqa: BLE001 —— 查词失败不打扰主界面
            _LOG.exception("选区翻译失败")

    def _show_sel_strip(self, selected: str, translation: str | None) -> None:
        """淡绿高亮条：显示所选内容与它的精确翻译。translation=None 表示翻译中。"""
        if not self._alive():
            return
        body = f"「{selected}」 → 翻译中…" if translation is None else f"「{selected}」 → {translation}"
        self._sel_label.configure(text=body)
        try:
            self._sel_frame.pack(fill="x", pady=(8, 0), before=self._trans_head)
        except tk.TclError:
            return

    def _hide_sel_strip(self) -> None:
        _safe(lambda: self._sel_frame.pack_forget())

    def _reset_selection(self) -> None:
        """新结果/收起/出错时：清缓存、取消未决查询、隐藏高亮条与译文高亮。"""
        if self._sel_after is not None:
            _safe(lambda a=self._sel_after: self._win.after_cancel(a))
            self._sel_after = None
        self._sel_gen += 1  # 使在途查询的回调过期
        self._sel_cache.clear()
        self._hide_sel_strip()
        _safe(lambda: self._trans_text.tag_remove("tgt_hl", "1.0", "end"))

    @staticmethod
    def _to_offset(widget: tk.Text, index: str) -> int:
        """Tk 文本索引 "行.列" → 绝对字符偏移。"""
        line, col = (int(p) for p in str(index).split("."))
        total = 0
        for ln in range(1, line):
            total += int(widget.index(f"{ln}.end").split(".")[1]) + 1  # +1 换行符
        return total + col

    @staticmethod
    def _from_offset(widget: tk.Text, offset: int) -> str:
        """绝对字符偏移 → Tk 文本索引 "行.列"；越界自动夹紧。"""
        offset = max(0, int(offset))
        last_line = int(widget.index("end-1c").split(".")[0])
        line = 1
        while line <= last_line:
            line_len = int(widget.index(f"{line}.end").split(".")[1])
            if offset <= line_len:
                return f"{line}.{offset}"
            offset -= line_len + 1
            line += 1
        return f"{last_line}.{max(0, offset)}"

    # ------------------------------------------------------------ 内部：存活/弹出定位

    def _alive(self) -> bool:
        try:
            return bool(self._win.winfo_exists())
        except tk.TclError:
            return False

    def _present(self, near: tuple[int, int] | None) -> None:
        """定位并低调弹出：near 优先；默认右上角顶端；clamp 进屏幕。"""
        try:
            self._win.update_idletasks()
        except tk.TclError:
            return
        width, height = self._size
        screen_w = self._win.winfo_screenwidth()
        screen_h = self._win.winfo_screenheight()
        if self._zoomed:
            _safe(self._win.deiconify)
            _safe(lambda: self._win.attributes("-topmost", True))
            _safe(self._win.lift)
            return
        if near is None:
            scale = system_dpi_scale()
            x, y = dock_corner(
                screen_w, screen_h, width, height, anchor="top_right",
                right=int(_DOCK_RIGHT * scale),
                top=int(_DOCK_TOP * scale),
            )
        else:
            x, y = int(near[0]), int(near[1])
        try:
            self._win.geometry(f"+{x}+{y}")
            self._win.deiconify()
        except tk.TclError:
            return
        _safe(lambda: self._win.attributes("-topmost", True))
        _safe(self._win.lift)
        _safe(self._win.focus_force)  # 低调要焦点：失败也不影响展示

    def _switch_to(self, frame: tk.Frame) -> None:
        """三个状态帧复用同一 Toplevel：只 pack 当前帧，其余撤下。"""
        for f in (self._loading_frame, self._result_frame, self._error_frame):
            if f is frame:
                f.pack(fill="both", expand=True)
            else:
                f.pack_forget()

    def _on_configure(self, event: tk.Event) -> None:
        if self._zoomed:
            return  # 最大化状态下不记录尺寸，避免还原时错位
        if event.widget is self._win and event.width > 1 and event.height > 1:
            self._size = (event.width, event.height)

    # ------------------------------------------------------------ 内部：loading 动画

    def _tick_dots(self, step: int) -> None:
        self._dots_after = None
        if not self._alive():
            return
        try:
            self._loading_dots.configure(text="." * (step % 3 + 1))
        except tk.TclError:
            return
        self._dots_after = self._win.after(_DOTS_INTERVAL_MS, self._tick_dots, step + 1)

    def _stop_dots(self) -> None:
        if self._dots_after is not None:
            after_id = self._dots_after
            self._dots_after = None
            _safe(lambda: self._win.after_cancel(after_id))

    # ------------------------------------------------------------ 内部：复制与反馈

    def _copy_unit(self, text: tk.Text, btn: tk.Label) -> None:
        """复制一个单元的文本；该单元的小「复制」键短暂变「已复制 ✓」。"""
        try:
            content = text.get("1.0", "end-1c")
        except tk.TclError:
            return
        if not content:
            return
        try:
            self._root.clipboard_clear()
            self._root.clipboard_append(content)
        except tk.TclError:
            _LOG.debug("写入剪贴板失败", exc_info=True)
            return
        self._cancel_copy_after(btn)
        original = self._btn_labels.get(btn, "")
        try:
            btn.configure(text="已复制 ✓")
        except tk.TclError:
            return
        after_id = self._win.after(_COPY_FEEDBACK_MS, self._restore_btn, btn, original)
        self._pending_copy[btn] = (after_id, original)

    def _restore_btn(self, btn: tk.Label, original: str) -> None:
        self._pending_copy.pop(btn, None)
        _safe(lambda: btn.configure(text=original))

    def _cancel_copy_after(self, btn: tk.Label) -> None:
        entry = self._pending_copy.pop(btn, None)
        if entry is not None:
            after_id = entry[0]
            _safe(lambda: self._win.after_cancel(after_id))

    def _reset_copy_feedback(self) -> None:
        """切换状态/收起时清掉复制反馈，按钮文案复原，不留残留 after。"""
        for btn in list(self._pending_copy):
            self._cancel_copy_after(btn)
            original = self._btn_labels.get(btn)
            if original is not None:
                _safe(lambda b=btn, t=original: b.configure(text=t))
        self._pending_copy.clear()

    # ------------------------------------------------------------ 内部：控件工厂

    @staticmethod
    def _set_text(text: tk.Text, content: str) -> None:
        """向只读 Text 写内容：临时 normal，写完回 disabled；仍支持鼠标选中复制。"""
        try:
            text.configure(state="normal")
            text.delete("1.0", "end")
            text.insert("1.0", content)
            text.see("1.0")
            text.configure(state="disabled")
        except tk.TclError:
            pass
