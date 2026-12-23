"""剪贴板：图片签名、安全取图与后台监听（win32 通知优先，轮询降级兜底）。"""
from __future__ import annotations

import hashlib
import io
import logging
import sys
import threading
import time
from typing import Callable

from PIL import Image, ImageGrab

from sniptrans.utils.message_window import MessageWindow

logger = logging.getLogger("sniptrans.clipboard")

WM_CLIPBOARDUPDATE = 0x031D  # AddClipboardFormatListener 的通知消息

_IS_WIN32 = sys.platform == "win32"
if _IS_WIN32:
    import ctypes

    _user32 = ctypes.WinDLL("user32", use_last_error=True)
    _user32.AddClipboardFormatListener.argtypes = [ctypes.c_void_p]
    _user32.AddClipboardFormatListener.restype = ctypes.c_int
    _user32.RemoveClipboardFormatListener.argtypes = [ctypes.c_void_p]
    _user32.RemoveClipboardFormatListener.restype = ctypes.c_int
else:
    _user32 = None


def image_signature(image: Image.Image) -> str:
    """图片签名：PNG 字节流的 md5（纯函数，可单测）。"""
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return hashlib.md5(buffer.getvalue()).hexdigest()


def grab_clipboard_image(retries: int = 3, delay: float = 0.2) -> Image.Image | None:
    """从剪贴板取图片；仅当结果是 PIL.Image 才算图片（list/None 返回 None）。

    剪贴板被占用等异常按 retries 重试；全部失败返回 None，绝不抛异常。
    """
    attempts = max(1, int(retries))
    for attempt in range(attempts):
        try:
            data = ImageGrab.grabclipboard()
            if isinstance(data, Image.Image):
                return data
            return None  # list（复制的文件路径）或 None：不算图片
        except Exception as exc:  # noqa: BLE001 —— 剪贴板可能被其他进程占用
            logger.warning("读取剪贴板失败（第 %d/%d 次）：%s", attempt + 1, attempts, exc)
            if attempt + 1 < attempts:
                time.sleep(delay)
    return None


class ClipboardMonitor:
    """监听剪贴板新图片。

    注意：on_image(image, source) 在监控后台线程被调用（绝不是 UI 线程），
    调用方如需更新界面，必须自行 marshal 到 UI 线程。
    source 为 "win32"（AddClipboardFormatListener 通知）或 "poll"（轮询降级）。
    """

    POLL_INTERVAL = 0.6  # 轮询降级间隔（秒）

    def __init__(
        self, on_image: Callable[[Image.Image, str], None], poll_fallback: bool = True
    ) -> None:
        self._on_image = on_image
        self._poll_fallback = poll_fallback
        self._paused = False
        self._started = False
        self._last_signature: str | None = None
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._pending = threading.Event()  # win32 模式：有待处理的通知
        self._window: MessageWindow | None = None
        self._worker: threading.Thread | None = None
        self._poll_thread: threading.Thread | None = None

    def start(self) -> None:
        """启动监听：Windows 优先 win32 通知；不可用时按 poll_fallback 降级轮询。"""
        if self._started:
            return
        # 启动时先记一次当前剪贴板签名：旧图不触发回调（不打扰）
        seed = grab_clipboard_image()
        if seed is not None:
            try:
                self._last_signature = image_signature(seed)
            except Exception:  # noqa: BLE001
                logger.debug("初始剪贴板签名计算失败（忽略）", exc_info=True)
        if self._try_start_win32():
            # 单条工作线程：串行消费通知（取图耗时，绝不能在窗口消息线程做）
            self._worker = threading.Thread(
                target=self._worker_loop, name="sniptrans-clipboard-worker", daemon=True
            )
            self._worker.start()
            logger.info("剪贴板监听已启动（win32 通知模式）")
        elif self._poll_fallback:
            self._poll_thread = threading.Thread(
                target=self._poll_loop, name="sniptrans-clipboard-poll", daemon=True
            )
            self._poll_thread.start()
            logger.info("剪贴板监听已启动（轮询降级，间隔 %.1fs）", self.POLL_INTERVAL)
        else:
            raise RuntimeError("剪贴板监听启动失败：win32 不可用且未启用轮询降级")
        self._started = True

    def stop(self) -> None:
        """停止监听并回收线程与窗口（幂等）。"""
        self._started = False
        self._stop.set()
        self._pending.set()  # 唤醒工作线程以便退出
        if self._window is not None:
            try:
                if _user32 is not None and self._window.hwnd:
                    _user32.RemoveClipboardFormatListener(self._window.hwnd)
            except Exception:  # noqa: BLE001
                logger.debug("RemoveClipboardFormatListener 失败（忽略）", exc_info=True)
            self._window.stop()
            self._window = None
        for thread in (self._worker, self._poll_thread):
            if thread is not None and thread.is_alive():
                thread.join(timeout=2.0)
        self._worker = None
        self._poll_thread = None
        self._stop.clear()

    def pause(self, value: bool) -> None:
        """暂停回调。暂停期间仍更新签名但不回调，避免恢复瞬间喷发旧图。"""
        self._paused = bool(value)

    def _try_start_win32(self) -> bool:
        """尝试 win32 通知模式；任何失败返回 False（由 start 决定是否降级）。"""
        if _user32 is None:
            return False
        window: MessageWindow | None = None
        try:
            window = MessageWindow("SnipTransClipboard")
            window.set_handler(WM_CLIPBOARDUPDATE, self._on_clipboard_update)
            window.start()
            if not _user32.AddClipboardFormatListener(window.hwnd):
                error = ctypes.get_last_error()
                raise OSError(f"AddClipboardFormatListener 失败（Win32 错误码 {error}）")
            self._window = window
            return True
        except Exception as exc:  # noqa: BLE001
            logger.warning("win32 剪贴板监听不可用：%s", exc)
            if window is not None:
                try:
                    window.stop()
                except Exception:  # noqa: BLE001
                    pass
            return False

    def _on_clipboard_update(self, wparam: int, lparam: int) -> None:
        # 运行在 MessageWindow 消息循环线程：只置事件，绝不做取图等耗时操作
        self._pending.set()

    def _worker_loop(self) -> None:
        # 单条工作线程：收到通知后取图、去重、回调（回调运行在监控线程，非 UI 线程）
        while not self._stop.is_set():
            if not self._pending.wait(timeout=0.5):
                continue  # 无通知，回环检查 stop
            self._pending.clear()
            image = grab_clipboard_image()
            if image is not None:
                self._dispatch(image, "win32")

    def _poll_loop(self) -> None:
        # 轮询降级：定期取剪贴板图片，靠签名去重（回调同样运行在监控线程）
        while not self._stop.wait(self.POLL_INTERVAL):
            image = grab_clipboard_image()
            if image is not None:
                self._dispatch(image, "poll")

    def _dispatch(self, image: Image.Image, source: str) -> None:
        """签名去重 + 暂停判断，通过后回调 on_image（监控线程内）。"""
        try:
            signature = image_signature(image)
        except Exception:  # noqa: BLE001
            logger.exception("计算剪贴板图片签名失败，忽略本次")
            return
        with self._lock:
            previous = self._last_signature
            self._last_signature = signature  # 暂停期间也更新签名，恢复后不喷发旧图
            paused = self._paused
        if paused or signature == previous:
            return
        try:
            self._on_image(image, source)
        except Exception:  # noqa: BLE001 —— 回调异常不影响监控
            logger.exception("on_image 回调异常（监控继续）")
