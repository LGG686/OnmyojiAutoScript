# This Python file uses the following encoding: utf-8
"""周末「时运加成」御魂自选弹窗识别测试（离线，不依赖设备/OCR）。"""
from types import SimpleNamespace
import unittest

import numpy as np

from tasks.Orochi.script_task import ScriptTask


def make_frame(rule=None, x=0, y=0):
    frame = np.zeros((720, 1280, 3), dtype=np.uint8)
    if rule is not None:
        height, width = rule.image.shape[:2]
        frame[y:y + height, x:x + width] = rule.image
    return frame


class TimeLuckPopupTest(unittest.TestCase):
    def setUp(self):
        self.task = ScriptTask.__new__(ScriptTask)
        self.task.interval_timer = {}
        self.task.clicks = []
        self.task.device = SimpleNamespace(image=None, click=self._click)

    def _click(self, x, y, control_name=None):
        self.task.clicks.append((x, y, control_name))

    def test_detects_title_and_click_continue(self):
        self.task.device.image = make_frame(ScriptTask.I_TIME_LUCK, 455, 82)

        self.assertTrue(self.task.close_time_luck_popup())
        self.assertEqual(len(self.task.clicks), 1)
        x, y, control_name = self.task.clicks[0]
        x0, y0, width, height = ScriptTask.C_TIME_LUCK_CONTINUE.roi_front
        self.assertTrue(x0 <= x <= x0 + width)
        self.assertTrue(y0 <= y <= y0 + height)
        self.assertEqual(control_name, ScriptTask.I_TIME_LUCK.name)

    def test_ignores_other_screens(self):
        self.task.device.image = make_frame()

        self.assertFalse(self.task.close_time_luck_popup())
        self.assertEqual(self.task.clicks, [])


if __name__ == '__main__':
    unittest.main()
