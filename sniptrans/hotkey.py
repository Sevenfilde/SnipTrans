"""全局热键：组合键解析与 RegisterHotKey 管理（内部自建 message-only 窗口）。"""
from __future__ import annotations

import logging
from typing import Callable

from sniptrans.utils.message_window import MessageWindow

logger = logging.getLogger("sniptrans.hotkey")

WM_HOTKEY = 0x0312  # wparam 即注册时的 id

# 修饰键（MOD_* 常量）
_MODIFIERS: dict[str, int] = {
    "ctrl": 0x0002,
    "control": 0x0002,
    "alt": 0x0001,
    "shift": 0x0004,
    "win": 0x0008,
    "windows": 0x0008,
}

# 特殊键名 → 虚拟键码
_SPECIAL_KEYS: dict[str, int] = {
    "space": 0x20,
    "enter": 0x0D,
    "esc": 0x1B,
    "escape": 0x1B,
    "tab": 0x09,
    "up": 0x26,
    "down": 0x28,
    "left": 0x25,
    "right": 0x27,
    "home": 0x24,
    "end": 0x23,
    "insert": 0x2D,
    "delete": 0x2E,
    "del": 0x2E,
    "pageup": 0x21,
    "pagedown": 0x22,
}

try:
    import ctypes

    _user32 = ctypes.WinDLL("user32", use_last_error=True)
    _user32.RegisterHotKey.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_uint, ctypes.c_uint]
    _user32.RegisterHotKey.restype = ctypes.c_int
    _user32.UnregisterHotKey.argtypes = [ctypes.c_void_p, ctypes.c_int]
    _user32.UnregisterHotKey.restype = ctypes.c_int
except (AttributeError, OSError):  # 非 Windows：导入不炸
    ctypes = None  # type: ignore[assignment]
    _user32 = None  # type: ignore[assignment]


def parse_hotkey(combo: str) -> tuple[int, int] | None:
    """解析组合键："ctrl+alt+t" → (MOD_CONTROL|MOD_ALT, ord('T'))；失败返回 None。

    修饰键：ctrl/control/alt/shift/win/windows；普通键：单字符（大写 ord）、
    "f1".."f24"、space/enter/esc/tab/方向键/home/end/insert/delete/pageup/pagedown。
    """
    if not combo:
        return None
    parts = [part.strip().lower() for part in str(combo).split("+")]
    if any(not part for part in parts):
        return None  # 空段（如 "ctrl+"）直接判非法
    modifiers = 0
    for mod in parts[:-1]:
        code = _MODIFIERS.get(mod)
        if code is None:
            return None
        modifiers |= code
    key = parts[-1]
    if len(key) == 1:
        return modifiers, ord(key.upper())  # 单字符按大写 ord
    if key.startswith("f") and key[1:].isdigit():
        number = int(key[1:])
        if 1 <= number <= 24:
            return modifiers, 0x70 + number - 1
        return None
    vk = _SPECIAL_KEYS.get(key, 0)
    if vk:
        return modifiers, vk
    return None


class HotkeyManager:
    """全局热键管理：内部自建 MessageWindow，处理 WM_HOTKEY（wparam 即注册 id）。

    注意：on_hotkey(name) 在消息循环线程被调用（绝不是 UI 线程），
    调用方需自行 marshal 到 UI 线程。
    """

    def __init__(self, on_hotkey: Callable[[str], None]) -> None:
        self._on_hotkey = on_hotkey
        self._window: MessageWindow | None = None
        self._next_id = 1
        self._names: dict[int, str] = {}  # 注册 id → name

    def register(self, name: str, combo: str) -> bool:
        """注册热键；失败（组合键非法/被占用/窗口创建失败）返回 False，不抛异常。"""
        parsed = parse_hotkey(combo)
        if parsed is None:
            logger.warning("热键解析失败：%r（name=%s）", combo, name)
            return False
        if not self._ensure_window():
            return False
        modifiers, vk = parsed
        key_id = self._next_id
        window = self._window

        def _register_on_window_thread() -> tuple[bool, int]:
            # RegisterHotKey 有线程亲缘性（1408 ERROR_WINDOW_OF_OTHER_THREAD），
            # 必须在窗口所属线程执行；错误码也要在同线程捕获
            ok = bool(_user32.RegisterHotKey(window.hwnd, key_id, modifiers, vk))
            return ok, ctypes.get_last_error()

        try:
            ok, error = window.invoke(_register_on_window_thread)
        except Exception as exc:  # noqa: BLE001 —— 调度失败视为注册失败
            logger.warning("热键注册失败：%s=%s（%s）", name, combo, exc)
            return False
        if not ok:
            logger.warning(
                "热键注册失败：%s=%s（Win32 错误码 %d，可能被其他程序占用）", name, combo, error
            )
            return False
        self._next_id += 1
        self._names[key_id] = name
        logger.info("热键已注册：%s = %s（id=%d）", name, combo, key_id)
        return True

    def unregister_all(self) -> None:
        """注销全部已注册热键。"""
        window = self._window
        if window is not None and window.hwnd and _user32 is not None:
            ids = list(self._names)

            def _unregister_on_window_thread() -> None:
                # 与 RegisterHotKey 同理，在线程亲缘的窗口线程上注销
                for key_id in ids:
                    _user32.UnregisterHotKey(window.hwnd, key_id)

            try:
                window.invoke(_unregister_on_window_thread)
            except Exception:  # noqa: BLE001 —— 窗口已在关闭流程中则忽略
                logger.debug("热键注销调度失败（窗口可能已停止）", exc_info=True)
        self._names.clear()

    def stop(self) -> None:
        """注销全部热键并停止消息循环（幂等）。"""
        self.unregister_all()
        if self._window is not None:
            self._window.stop()
            self._window = None

    def _ensure_window(self) -> bool:
        """首次注册时懒创建消息窗口；失败返回 False。"""
        if self._window is not None:
            return True
        try:
            window = MessageWindow("SnipTransHotkey")
            window.set_handler(WM_HOTKEY, self._on_wm_hotkey)
            window.start()
        except Exception as exc:  # noqa: BLE001 —— 含非 Windows 平台的友好错误
            logger.warning("热键消息窗口创建失败：%s", exc)
            return False
        self._window = window
        return True

    def _on_wm_hotkey(self, wparam: int, lparam: int) -> None:
        # 注意：本回调在 MessageWindow 消息循环线程执行（不是 UI 线程），需自行 marshal
        name = self._names.get(int(wparam))
        if name is None:
            return
        try:
            self._on_hotkey(name)
        except Exception:  # noqa: BLE001 —— 回调异常不能打断消息循环
            logger.exception("热键回调异常（name=%s）", name)
