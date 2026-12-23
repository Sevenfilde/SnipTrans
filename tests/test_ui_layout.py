"""角落停靠定位算法单元测试（纯函数，无 UI）。"""
import unittest

from sniptrans.ui import dock_corner

SW, SH = 2560, 1440
W, H = 90, 46


class TestDockCorner(unittest.TestCase):
    def test_top_right_default(self):
        x, y = dock_corner(SW, SH, W, H, anchor="top_right", right=24, top=24)
        self.assertEqual(x, SW - 24 - W)
        self.assertEqual(y, 24)
        self.assertLess(y, 100, "按钮应在屏幕顶端")

    def test_bottom_right_legacy(self):
        x, y = dock_corner(SW, SH, W, H, anchor="bottom_right", right=24, top=320)
        self.assertEqual(x, SW - 24 - W)
        self.assertEqual(y, SH - 320 - H)

    def test_clamped_into_screen(self):
        x, y = dock_corner(SW, SH, W, H, anchor="top_right", right=24, top=0)
        self.assertGreaterEqual(y, 0)
        self.assertGreaterEqual(x, 0)

    def test_oversized_window_clamped(self):
        x, y = dock_corner(800, 600, 1000, 700, anchor="top_right", right=24, top=24)
        self.assertEqual((x, y), (0, 0))


if __name__ == "__main__":
    unittest.main()
