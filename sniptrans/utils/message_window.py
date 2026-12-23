"""Win32 message-only 窗口：独立线程跑消息循环，按消息号分发回调。

供剪贴板监听（sniptrans.clipboard）与全局热键（sniptrans.hotkey）共用。
非 Windows 平台导入本模块不报错，调用方法时给出友好错误。
"""
from __future__ import annotations

import logging
import queue
import threading
from typing import Any, Callable

logger = logging.getLogger("sniptrans.utils.message_window")

# ---- Win32 常量 ----
WM_DESTROY = 0x0002
WM_QUIT = 0x0012
WM_APP_QUIT = 0x8000 + 1  # 自定义退出消息（WM_APP+1）：收到即 DestroyWindow
WM_APP_INVOKE = 0x8000 + 2  # 自定义调度消息（WM_APP+2）：在消息循环线程执行排队的函数
HWND_MESSAGE = -3  # message-only 窗口的父句柄

# ---- Win32 加载（非 Windows 下导入不炸）----
try:
    import ctypes

    _user32 = ctypes.WinDLL("user32", use_last_error=True)
    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
except (AttributeError, OSError):  # 非 Windows：无 ctypes.WinDLL 或 DLL 加载失败
    ctypes = None  # type: ignore[assignment]
    _user32 = None  # type: ignore[assignment]
    _kernel32 = None  # type: ignore[assignment]

_IS_WIN32 = _user32 is not None

if _IS_WIN32:
    # WNDPROC 64 位安全签名：hwnd=指针, msg=UINT, wParam=UINT_PTR, lParam/LRESULT=LONG_PTR
    WNDPROC = ctypes.WINFUNCTYPE(
        ctypes.c_ssize_t, ctypes.c_void_p, ctypes.c_uint, ctypes.c_size_t, ctypes.c_ssize_t
    )

    class _POINT(ctypes.Structure):
        _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]

    class _MSG(ctypes.Structure):
        _fields_ = [
            ("hwnd", ctypes.c_void_p),
            ("message", ctypes.c_uint),
            ("wParam", ctypes.c_size_t),
            ("lParam", ctypes.c_ssize_t),
            ("time", ctypes.c_uint32),
            ("pt", _POINT),
        ]

    class _WNDCLASSEXW(ctypes.Structure):
        _fields_ = [
            ("cbSize", ctypes.c_uint),
            ("style", ctypes.c_uint),
            ("lpfnWndProc", WNDPROC),
            ("cbClsExtra", ctypes.c_int),
            ("cbWndExtra", ctypes.c_int),
            ("hInstance", ctypes.c_void_p),
            ("hIcon", ctypes.c_void_p),
            ("hCursor", ctypes.c_void_p),
            ("hbrBackground", ctypes.c_void_p),
            ("lpszMenuName", ctypes.c_wchar_p),
            ("lpszClassName", ctypes.c_wchar_p),
            ("hIconSm", ctypes.c_void_p),
        ]

    _WNDPROC_ARGTYPES = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_size_t, ctypes.c_ssize_t]
    _user32.DefWindowProcW.argtypes = _WNDPROC_ARGTYPES
    _user32.DefWindowProcW.restype = ctypes.c_ssize_t
    _user32.RegisterClassExW.argtypes = [ctypes.POINTER(_WNDCLASSEXW)]
    _user32.RegisterClassExW.restype = ctypes.c_ushort  # ATOM
    _user32.CreateWindowExW.argtypes = [
        ctypes.c_uint, ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_uint,
        ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
        ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
    ]
    _user32.CreateWindowExW.restype = ctypes.c_void_p
    _user32.DestroyWindow.argtypes = [ctypes.c_void_p]
    _user32.DestroyWindow.restype = ctypes.c_int
    _user32.PostQuitMessage.argtypes = [ctypes.c_int]
    _user32.PostQuitMessage.restype = None
    _user32.PostMessageW.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_size_t, ctypes.c_ssize_t]
    _user32.PostMessageW.restype = ctypes.c_int
    _user32.PostThreadMessageW.argtypes = [ctypes.c_uint, ctypes.c_uint, ctypes.c_size_t, ctypes.c_ssize_t]
    _user32.PostThreadMessageW.restype = ctypes.c_int
    _user32.UnregisterClassW.argtypes = [ctypes.c_wchar_p, ctypes.c_void_p]
    _user32.UnregisterClassW.restype = ctypes.c_int
    _user32.GetMessageW.argtypes = [ctypes.POINTER(_MSG), ctypes.c_void_p, ctypes.c_uint, ctypes.c_uint]
    _user32.GetMessageW.restype = ctypes.c_int
    _user32.TranslateMessage.argtypes = [ctypes.POINTER(_MSG)]
    _user32.TranslateMessage.restype = ctypes.c_int
    _user32.DispatchMessageW.argtypes = [ctypes.POINTER(_MSG)]
    _user32.DispatchMessageW.restype = ctypes.c_ssize_t
    _kernel32.GetModuleHandleW.argtypes = [ctypes.c_wchar_p]
    _kernel32.GetModuleHandleW.restype = ctypes.c_void_p
    _kernel32.GetCurrentThreadId.restype = ctypes.c_uint32


def _require_win32() -> None:
    """非 Windows 平台给出友好错误。"""
    if not _IS_WIN32:
        raise RuntimeError("此功能仅在 Windows 上可用（未加载 user32.dll）")


class MessageWindow:
    """Win32 message-only 窗口；独立线程跑消息循环，按消息号分发回调。

    用法：set_handler(msg, cb) → start() → stop()。回调 callback(wparam, lparam)
    在消息循环线程被调用（绝不是 UI 线程），调用方需自行 marshal 到 UI 线程。
    """

    def __init__(self, class_name: str) -> None:
        self._class_name = str(class_name)
        self._hwnd = 0
        self._thread: threading.Thread | None = None
        self._thread_id = 0
        self._ready = threading.Event()
        self._start_error: str | None = None
        self._handlers: dict[int, Callable[[int, int], None]] = {}
        self._invoke_queue: "queue.Queue[tuple[Callable[[], Any], threading.Event, dict]]" = queue.Queue()
        self._invoke_lock = threading.Lock()  # 保证 fn 入队与 PostMessage 配对
        # WNDPROC 回调对象必须保存为实例属性，防止被 GC 回收后窗口过程失效
        self._wndproc_ref: Callable[..., int] | None = None

    @property
    def hwnd(self) -> int:
        # 未就绪时返回 0：窗口尚未创建完成（start 未调用/创建中/失败）或已 stop 销毁
        return self._hwnd

    def set_handler(self, msg: int, callback: Callable[[int, int], None]) -> None:
        """注册消息回调 callback(wparam, lparam)；在消息循环线程被调用。"""
        self._handlers[int(msg)] = callback

    def invoke(self, fn: Callable[[], Any]) -> Any:
        """把 fn 调度到消息循环线程执行并等待完成，返回 fn() 的结果；异常原样抛出。

        用途：Win32 API 有线程亲缘性（如 RegisterHotKey 要求窗口属于调用线程），
        调用方借此在窗口线程上执行此类调用。禁止在消息循环线程内调用（会死锁）。
        """
        _require_win32()
        if not self._hwnd:
            raise RuntimeError("消息窗口未就绪（未 start 或已 stop），无法调度")
        done = threading.Event()
        box: dict = {}
        with self._invoke_lock:
            self._invoke_queue.put((fn, done, box))
            if not _user32.PostMessageW(self._hwnd, WM_APP_INVOKE, 0, 0):
                raise RuntimeError(f"调度消息投递失败（Win32 错误码 {ctypes.get_last_error()}）")
        if not done.wait(timeout=3.0):
            raise TimeoutError("消息循环线程 3s 内未完成调度（可能阻塞中）")
        if "error" in box:
            raise box["error"]
        return box.get("result")

    def start(self) -> None:
        """启动后台消息循环线程（非阻塞）；等待窗口创建完成后返回。"""
        _require_win32()
        if self._thread is not None and self._thread.is_alive():
            raise RuntimeError("MessageWindow 已在运行，不支持重复 start；如需重启请先 stop")
        self._wndproc_ref = WNDPROC(self._on_message)
        self._ready.clear()
        self._start_error = None
        self._thread = threading.Thread(
            target=self._message_loop, name=f"{self._class_name}-loop", daemon=True
        )
        self._thread.start()
        # 用 Event 等窗口创建完成，避免调用方拿到 hwnd=0 的竞态（超时 3s 报错）
        if not self._ready.wait(timeout=3.0):
            self.stop()
            raise RuntimeError(f"MessageWindow 窗口创建超时（类名 {self._class_name}）")
        if self._start_error:
            raise RuntimeError(self._start_error)

    def stop(self) -> None:
        """请求退出消息循环并 join 线程（幂等）。"""
        thread = self._thread
        if thread is None or not thread.is_alive():
            return
        if self._hwnd:
            _user32.PostMessageW(self._hwnd, WM_APP_QUIT, 0, 0)
        else:
            # 窗口尚未创建完成：直接向线程投递 WM_QUIT 兜底
            _user32.PostThreadMessageW(self._thread_id, WM_QUIT, 0, 0)
        thread.join(timeout=3.0)
        if thread.is_alive():
            logger.warning("消息循环线程未在超时内退出（类名 %s）", self._class_name)
            return
        self._thread = None
        self._hwnd = 0

    def _message_loop(self) -> None:
        """线程主体：注册窗口类 → 创建 message-only 窗口 → GetMessage 循环。"""
        self._thread_id = int(_kernel32.GetCurrentThreadId())
        hinstance = None  # 预置：极端情况下循环退出后的注销调用也不致 NameError
        try:
            hinstance = _kernel32.GetModuleHandleW(None)
            wc = _WNDCLASSEXW()
            wc.cbSize = ctypes.sizeof(_WNDCLASSEXW)
            wc.lpfnWndProc = self._wndproc_ref
            wc.hInstance = hinstance
            wc.lpszClassName = self._class_name
            atom = _user32.RegisterClassExW(ctypes.byref(wc))
            if not atom:
                error = ctypes.get_last_error()
                self._start_error = (
                    f"注册窗口类 {self._class_name} 失败（Win32 错误码 {error}）：请换一个未被占用的类名"
                )
                self._ready.set()
                return
            hwnd = _user32.CreateWindowExW(
                0, self._class_name, "", 0, 0, 0, 0, 0,
                ctypes.c_void_p(HWND_MESSAGE), None, hinstance, None,
            )
            if not hwnd:
                error = ctypes.get_last_error()
                self._start_error = f"创建 message-only 窗口失败（Win32 错误码 {error}）"
                self._ready.set()
                return
            self._hwnd = int(hwnd)
            self._ready.set()
        except Exception as exc:  # noqa: BLE001 —— 初始化异常必须唤醒 start() 的等待
            self._start_error = f"MessageWindow 初始化失败：{exc}"
            self._ready.set()
            return

        msg = _MSG()
        while True:
            ret = _user32.GetMessageW(ctypes.byref(msg), None, 0, 0)
            if ret <= 0:  # 0 = 收到 WM_QUIT；-1 = 出错
                if ret < 0:
                    logger.warning(
                        "GetMessageW 失败（错误码 %d），消息循环退出", ctypes.get_last_error()
                    )
                break
            _user32.TranslateMessage(ctypes.byref(msg))
            _user32.DispatchMessageW(ctypes.byref(msg))

        # 循环退出后注销窗口类，保证同类名之后可再次注册
        _user32.UnregisterClassW(self._class_name, hinstance)

    def _on_message(self, hwnd: int, msg: int, wparam: int, lparam: int) -> int:
        """窗口过程：退出/销毁消息内置处理，其余按 set_handler 注册表分发。"""
        if msg == WM_DESTROY:
            _user32.PostQuitMessage(0)
            return 0
        if msg == WM_APP_QUIT:
            _user32.DestroyWindow(hwnd)
            return 0
        if msg == WM_APP_INVOKE:
            try:
                fn, done, box = self._invoke_queue.get_nowait()
                try:
                    box["result"] = fn()
                except Exception as exc:  # noqa: BLE001 —— 异常带回调用线程
                    box["error"] = exc
                done.set()
            except queue.Empty:
                pass
            return 0
        handler = self._handlers.get(msg)
        if handler is not None:
            try:
                handler(int(wparam), int(lparam))
            except Exception:  # noqa: BLE001 —— 回调异常绝不能打断消息循环
                logger.exception("消息回调异常：msg=0x%04X class=%s", msg, self._class_name)
            return 0
        # 默认分支必须交回系统默认窗口过程（同样的 64 位签名）
        return int(_user32.DefWindowProcW(hwnd, msg, wparam, lparam))
