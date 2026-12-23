"""启动器环境层单元测试（不安装、不启动任何进程）。"""
import os
import sys
import unittest

from sniptrans import paths
from sniptrans.launcher import env

_IS_WIN = sys.platform == "win32"


class TestPaths(unittest.TestCase):
    def test_layout(self):
        self.assertTrue(env.PROJECT_ROOT.name == "OCR" or env.PROJECT_ROOT.exists())
        self.assertEqual(env.VENV_PY.parent.parent, env.VENV_DIR)
        self.assertEqual(paths.PID_FILE.parent.name, "logs")
        self.assertTrue(env.REQUIREMENTS.exists(), "requirements.txt 应位于项目根")


class TestPidFile(unittest.TestCase):
    def tearDown(self):
        paths.PID_FILE.unlink(missing_ok=True)

    def test_roundtrip_and_alive(self):
        paths.PID_FILE.parent.mkdir(parents=True, exist_ok=True)
        paths.PID_FILE.write_text(f"{os.getpid()}\n", encoding="utf-8")
        self.assertEqual(env.read_pid(), os.getpid())
        if _IS_WIN:
            self.assertTrue(env.is_pid_alive(os.getpid()))

    def test_missing_returns_none(self):
        paths.PID_FILE.unlink(missing_ok=True)
        self.assertIsNone(env.read_pid())
        self.assertFalse(env.is_pid_alive(0))
        self.assertFalse(env.is_pid_alive(-5))


@unittest.skipUnless(_IS_WIN, "互斥量检测仅 Windows")
class TestMutexDetect(unittest.TestCase):
    def test_absent_then_present(self):
        import ctypes

        name = r"Local\SnipTransTestMutexForUnitTest"
        self.assertFalse(env._mutex_exists(name))
        handle = ctypes.windll.kernel32.CreateMutexW(None, False, name)
        self.assertTrue(handle)
        try:
            self.assertTrue(env._mutex_exists(name))
        finally:
            ctypes.windll.kernel32.CloseHandle(handle)


class TestBasePython(unittest.TestCase):
    def test_not_frozen_returns_current_interpreter(self):
        # 测试进程非打包模式：应直接返回当前解释器，不做任何搜索
        self.assertEqual(env.find_base_python(), sys.executable)


class TestProbe(unittest.TestCase):
    def test_probe_returns_status_without_side_effects(self):
        status = env.probe()
        self.assertIsInstance(status, env.EnvStatus)
        self.assertEqual(status.running, env.is_running())
        if not status.venv:
            self.assertFalse(status.deps, "无 venv 时依赖必为未就绪")


if __name__ == "__main__":
    unittest.main()
