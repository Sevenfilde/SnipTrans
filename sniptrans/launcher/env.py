"""启动器环境层：检测 venv / 依赖 / 运行状态，安装依赖，启动与停止主程序。

只依赖标准库——保证在「裸」环境（未装任何第三方包）下也能运行并完成安装。
所有函数不碰 UI；耗时操作（安装/启动）由调用方放到后台线程。
"""
from __future__ import annotations

import logging
import os
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from sniptrans.paths import CONFIG_FILE, LOG_DIR, PID_FILE, PROJECT_ROOT

logger = logging.getLogger("sniptrans.launcher.env")

VENV_DIR = PROJECT_ROOT / ".venv"
VENV_PY = VENV_DIR / "Scripts" / "python.exe"
VENV_PYW = VENV_DIR / "Scripts" / "pythonw.exe"
REQUIREMENTS = PROJECT_ROOT / "requirements.txt"
LAUNCHER_OUT = LOG_DIR / "launcher.out.log"  # pythonw 下主程序 stdout/stderr 兜底

MUTEX_NAME = r"Local\SnipTransSingleInstance"  # 与 app._check_single_instance 一致
PIP_MIRROR = "https://pypi.tuna.tsinghua.edu.cn/simple"
REQUIRED_IMPORTS = "import rapidocr_onnxruntime, PIL, pystray, requests, numpy"

_IS_WIN = sys.platform == "win32"
_CREATE_NO_WINDOW = 0x08000000
_DETACHED_PROCESS = 0x00000008
_STILL_ACTIVE = 259

if _IS_WIN:
    import ctypes

    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _kernel32.OpenMutexW.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_wchar_p]
    _kernel32.OpenMutexW.restype = ctypes.c_void_p
    _kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
    _kernel32.CloseHandle.restype = ctypes.c_int
    _kernel32.OpenProcess.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32]
    _kernel32.OpenProcess.restype = ctypes.c_void_p
    _kernel32.GetExitCodeProcess.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32)]
    _kernel32.GetExitCodeProcess.restype = ctypes.c_int
    # 64 位句柄必须显式声明：不声明时句柄按 32 位 int 截断，TerminateProcess 会静默失败
    _kernel32.TerminateProcess.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
    _kernel32.TerminateProcess.restype = ctypes.c_int
else:
    _kernel32 = None  # type: ignore[assignment]


@dataclass
class EnvStatus:
    """启动器一次探测的快照。"""

    venv: bool = False
    deps: bool = False
    running: bool = False
    pid: int | None = None


# ---------------- 探测 ----------------

def enable_dpi_awareness() -> None:
    """高 DPI 屏上避免界面被位图拉伸模糊；必须在创建 Tk() 之前调用。"""
    if not _IS_WIN:
        return
    try:
        import ctypes

        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except (AttributeError, OSError):
            ctypes.windll.user32.SetProcessDPIAware()
    except Exception:  # noqa: BLE001 —— API 缺失时忽略，不影响功能
        pass


def python_version() -> str:
    return f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}"


def venv_exists() -> bool:
    return VENV_PY.exists()


def _mutex_exists(name: str) -> bool:
    """命名互斥量是否已被某进程持有（主程序运行中即持有 MUTEX_NAME）。"""
    if _kernel32 is None:
        return False
    handle = _kernel32.OpenMutexW(0x00100000, False, name)  # SYNCHRONIZE
    if not handle:
        return False
    _kernel32.CloseHandle(handle)
    return True


def is_running() -> bool:
    return _mutex_exists(MUTEX_NAME)


def read_pid() -> int | None:
    try:
        return int(PID_FILE.read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return None


def is_pid_alive(pid: int) -> bool:
    if _kernel32 is None or pid <= 0:
        return False
    handle = _kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return False
    try:
        code = ctypes.c_uint32(0)
        if not _kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
            return False
        return code.value == _STILL_ACTIVE
    finally:
        _kernel32.CloseHandle(handle)


def probe_deps(timeout: float = 120.0) -> bool:
    """在 venv 里真实 import 一遍依赖（首次加载 onnxruntime 可能较慢，超时放宽）。"""
    if not venv_exists():
        return False
    try:
        proc = subprocess.run(
            [str(VENV_PY), "-c", REQUIRED_IMPORTS],
            cwd=str(PROJECT_ROOT), capture_output=True, timeout=timeout,
            creationflags=_CREATE_NO_WINDOW if _IS_WIN else 0,
        )
        return proc.returncode == 0
    except (OSError, subprocess.TimeoutExpired) as exc:
        logger.warning("依赖探测失败：%s", type(exc).__name__)
        return False


def probe() -> EnvStatus:
    """完整探测：运行状态 → venv → 依赖。"""
    running = is_running()
    pid = read_pid() if running else None
    if running and pid is None:
        # 互斥量比 PID 文件早几毫秒就位：短暂等待，避免显示 "PID None"
        deadline = time.monotonic() + 1.5
        while pid is None and time.monotonic() < deadline:
            time.sleep(0.1)
            pid = read_pid()
    has_venv = venv_exists()
    return EnvStatus(venv=has_venv, deps=probe_deps() if has_venv else False,
                     running=running, pid=pid)


# ---------------- 子进程流式执行 ----------------

def _run_stream(cmd: list[str], line_cb: Callable[[str], None],
                timeout: float | None = None) -> int:
    """运行子进程，逐行把输出交给 line_cb；返回退出码。失败抛 OSError。"""
    env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUTF8="1")
    flags = _CREATE_NO_WINDOW if _IS_WIN else 0
    with subprocess.Popen(
        cmd, cwd=str(PROJECT_ROOT), env=env, stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
        encoding="utf-8", errors="replace", creationflags=flags,
    ) as proc:
        assert proc.stdout is not None
        for line in proc.stdout:
            line_cb(line.rstrip("\r\n"))
        return proc.wait(timeout=timeout)


def find_base_python() -> str | None:
    """找一个真正的 Python 解释器用于创建 venv。

    打包成 exe 后 sys.executable 是启动器自身（且自带的 Python 没有 ensurepip），
    依次尝试：py 启动器 → PATH 上的 python → DSH 运行时自带的 Python。
    """
    if not getattr(sys, "frozen", False):
        return sys.executable
    for cmd in (
        ["py", "-3", "-c", "import sys; print(sys.executable)"],
        ["python", "-c", "import sys; print(sys.executable)"],
    ):
        try:
            out = subprocess.run(
                cmd, capture_output=True, text=True, timeout=20,
                creationflags=_CREATE_NO_WINDOW if _IS_WIN else 0,
            ).stdout.strip()
            # WindowsApps 下的 python.exe 是微软商店占位程序，不是真解释器
            if out and Path(out).exists() and "WindowsApps" not in out:
                return out
        except (OSError, subprocess.TimeoutExpired):
            continue
    try:
        candidates = sorted(Path.home().glob(".dsh/dsh-runtimes/*/dependencies/python/python.exe"), reverse=True)
        for cand in candidates:
            if cand.exists():
                return str(cand)
    except OSError:
        pass
    return None


def create_venv(line_cb: Callable[[str], None]) -> bool:
    base = find_base_python()
    if base is None:
        line_cb("未找到可用的 Python 解释器：请先安装 Python 3.10+（安装时勾选 Add to PATH）")
        return False
    line_cb(f"创建虚拟环境：{VENV_DIR}")
    line_cb(f"使用解释器：{base}")
    code = _run_stream([base, "-m", "venv", str(VENV_DIR)], line_cb, timeout=600)
    ok = code == 0 and venv_exists()
    line_cb("虚拟环境创建完成" if ok else f"虚拟环境创建失败（退出码 {code}）")
    return ok


def install_deps(line_cb: Callable[[str], None], mirror: str = PIP_MIRROR) -> bool:
    line_cb("安装依赖（含本地 OCR 模型，首次约需几分钟）…")
    code = _run_stream(
        [str(VENV_PY), "-m", "pip", "install", "--disable-pip-version-check",
         "--progress-bar", "off", "-i", mirror, "-r", str(REQUIREMENTS)],
        line_cb, timeout=3600,
    )
    ok = code == 0
    line_cb("依赖安装完成" if ok else f"依赖安装失败（退出码 {code}）")
    return ok


# ---------------- 启动 / 停止 ----------------

def start_app() -> bool:
    """以 pythonw 后台启动主程序（脱离启动器，无控制台窗口）。"""
    if not venv_exists():
        return False
    exe = VENV_PYW if VENV_PYW.exists() else VENV_PY
    try:
        LAUNCHER_OUT.parent.mkdir(parents=True, exist_ok=True)
        sink = open(LAUNCHER_OUT, "ab")  # noqa: SIM115 —— 需要子进程继承句柄
    except OSError:
        sink = subprocess.DEVNULL  # type: ignore[assignment]
    flags = (_DETACHED_PROCESS | _CREATE_NO_WINDOW) if _IS_WIN else 0
    try:
        subprocess.Popen(
            [str(exe), "-m", "sniptrans"], cwd=str(PROJECT_ROOT),
            stdin=subprocess.DEVNULL, stdout=sink, stderr=sink,
            close_fds=True, creationflags=flags,
        )
    except OSError as exc:
        logger.warning("启动主程序失败：%s", type(exc).__name__)
        return False
    finally:
        if sink is not subprocess.DEVNULL:
            sink.close()  # 父进程关闭自己的句柄副本，子进程已继承
    return True


def wait_running(timeout: float = 10.0) -> bool:
    """等待主程序持有互斥量（即已完成启动）。"""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if is_running():
            return True
        time.sleep(0.25)
    return False


def stop_app() -> bool:
    """停止主程序：按 PID 文件定位 → 校验镜像名 → 轮换三种方式杀 → 验证真死。

    实测教训：
    - taskkill 可能返回 0 却没杀掉目标，必须复查；
    - TerminateProcess 不声明 64 位 argtypes 会静默失败（句柄截断）；
    - PowerShell Stop-Process 在本环境最可靠，作为首选；
    - 校验失败/杀失败时**不能**删 PID 文件——那是下次重试的唯一句柄。
    """
    pid = read_pid()
    if pid is None:
        # PID 文件缺失但应用可能在跑（用户误删/旧版没写）：按命令行搜出它再停
        pids = _find_sniptrans_pids()
        if not pids:
            return False
        pid = pids[0]
    if not is_pid_alive(pid):
        _clear_pid()  # 陈旧的 PID 文件（上次崩溃残留），清掉即可
        return True
    image = _image_name(pid)
    if image is not None and not image.lower().startswith("python"):
        # PID 已被系统复用给别的程序（应用崩溃后残留的旧 PID 文件）：绝不能误杀
        logger.warning("PID %s 现在是 %s，不是轻译的进程，停止操作放弃", pid, image)
        _clear_pid()
        return False
    if _kill_pid(pid):
        _clear_pid()
        return True
    logger.warning("无法停止 PID %s：请右键托盘图标选择「退出」", pid)
    return False  # 保留 PID 文件，下次重试还有句柄


def _image_name(pid: int) -> str | None:
    """查 PID 对应的可执行文件名（tasklist）；查询失败返回 None。"""
    try:
        out = subprocess.run(
            ["tasklist", "/FI", f"PID eq {pid}", "/FO", "CSV", "/NH"],
            capture_output=True, text=True, timeout=20,
            creationflags=_CREATE_NO_WINDOW if _IS_WIN else 0,
        ).stdout or ""
        line = out.strip().splitlines()[0] if out.strip() else ""
        if not line or "INFO:" in line:
            return None
        return line.split('","')[0].strip('"')
    except (OSError, subprocess.TimeoutExpired, IndexError):
        return None


def _find_sniptrans_pids() -> list[int]:
    """按命令行搜出正在运行的轻译进程（PID 文件缺失时的兜底）。"""
    if not _IS_WIN:
        return []
    try:
        out = subprocess.run(
            ["powershell", "-NoProfile", "-Command",
             "Get-CimInstance Win32_Process -Filter \"Name='python.exe' or Name='pythonw.exe'\" "
             "| Where-Object { $_.CommandLine -match 'sniptrans' } | Select-Object -ExpandProperty ProcessId"],
            capture_output=True, text=True, timeout=30,
            creationflags=_CREATE_NO_WINDOW,
        ).stdout or ""
        return [int(x) for x in out.split() if x.strip().isdigit()]
    except (OSError, subprocess.TimeoutExpired, ValueError):
        return []


def _kill_pid(pid: int, attempts: int = 3) -> bool:
    """轮换三种方式杀进程，每种之间都验证；全失败返回 False。"""
    commands = [
        ["powershell", "-NoProfile", "-Command", f"Stop-Process -Id {pid} -Force"],
        ["taskkill", "/F", "/PID", str(pid)],
    ]
    for _ in range(max(1, attempts)):
        if not is_pid_alive(pid):
            return True
        for cmd in commands:
            if not is_pid_alive(pid):
                return True
            try:
                subprocess.run(
                    cmd, capture_output=True, timeout=20,
                    creationflags=_CREATE_NO_WINDOW if _IS_WIN else 0,
                )
            except (OSError, subprocess.TimeoutExpired):
                pass
        _terminate(pid)
        time.sleep(0.3)
    return not is_pid_alive(pid)



def _terminate(pid: int) -> bool:
    """直接 TerminateProcess（不依赖 taskkill 的树遍历）。"""
    if _kernel32 is None:
        return False
    handle = _kernel32.OpenProcess(0x0001, False, pid)  # PROCESS_TERMINATE
    if not handle:
        return False
    try:
        return bool(_kernel32.TerminateProcess(handle, 1))
    finally:
        _kernel32.CloseHandle(handle)


def _clear_pid() -> None:
    try:
        PID_FILE.unlink(missing_ok=True)
    except OSError:
        pass
