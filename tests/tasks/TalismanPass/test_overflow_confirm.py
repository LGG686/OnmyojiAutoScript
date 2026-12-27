"""花合战等级奖励达到持有上限时的确认弹窗，离线回归测试，不需要设备和 OCR。"""
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import cv2
import numpy as np

from tasks.TalismanPass.config import LevelReward
from tasks.TalismanPass.script_task import ScriptTask

# 真实截图：樱饼达到上限的弹窗，以及弹窗下面仍然露出来的“选择”按钮
POPUP = Path(__file__).parent / 'fixtures' / 'overflow_popup.png'
POPUP_X, POPUP_Y = 385, 205
CONFIRM = (551, 408, 729, 471)  # “确定”按钮的范围


def paste(*rules):
    frame = np.zeros((720, 1280, 3), dtype=np.uint8)
    for rule in rules:
        x, y = rule.roi_front[:2]
        height, width = rule.image.shape[:2]
        frame[y:y + height, x:x + width] = rule.image
    return frame


def popup_frame():
    popup = cv2.cvtColor(cv2.imread(str(POPUP)), cv2.COLOR_BGR2RGB)
    frame = paste()
    frame[POPUP_Y:POPUP_Y + popup.shape[0], POPUP_X:POPUP_X + popup.shape[1]] = popup
    return frame


class RewardGame(ScriptTask):
    """按点击切换画面的假游戏，只运行 get_flower"""

    def __init__(self, gifts=1, overflow=True):
        # 不调用父类的 __init__，避免创建真实的 Config 和 Device
        self.interval_timer = {}
        self.device = SimpleNamespace(image=None, click=self.on_click)
        self.gifts, self.overflow = gifts, overflow
        self.state, self.now, self.clicks = 'entry', 1000.0, []
        self.frames = {
            'entry': paste(self.I_RED_POINT_LEVEL),
            'list': paste(self.I_TP_GET_ALL),
            'choose': paste(self.I_TP_LEVEL_3),
            'popup': popup_frame(),
            'empty': paste(),
        }

    def screenshot(self):
        self.now += 0.35
        if self.now > 1100:
            raise AssertionError(f'stuck at {self.state}')
        self.device.image = self.frames[self.state]

    def on_click(self, x, y, control_name=None):
        self.clicks.append(control_name)
        # 和 Device.click_record_check 一致：同一按钮点 10 次会重启游戏
        if self.clicks.count(control_name) >= 10:
            raise AssertionError(f'Too many click for a button: {control_name}')
        if self.state == 'entry':
            self.state = 'list'
        elif self.state == 'list':
            self.state = 'choose'
        elif self.state == 'choose' and control_name == self.I_TP_LEVEL_3.name:
            self.state = 'popup' if self.overflow else self.next_gift()
        elif self.state == 'popup' and CONFIRM[0] <= x <= CONFIRM[2] and CONFIRM[1] <= y <= CONFIRM[3]:
            self.state = self.next_gift()

    def next_gift(self):
        self.gifts -= 1
        return 'choose' if self.gifts else 'empty'

    def play(self):
        with patch('module.base.timer.time', SimpleNamespace(time=lambda: self.now)):
            self.get_flower(LevelReward.THREE)
        return (self.clicks.count(self.I_TP_LEVEL_3.name), self.clicks.count(self.I_OVERFLOW_CONFIRME.name))


class TalismanOverflowTest(unittest.TestCase):
    def test_overflow_popup_is_confirmed(self):
        game = RewardGame()
        self.assertEqual(game.play(), (1, 1))
        self.assertEqual(game.state, 'empty')

    def test_every_gift_is_confirmed(self):
        game = RewardGame(gifts=3)
        self.assertEqual(game.play(), (3, 3))
        self.assertEqual(game.state, 'empty')

    def test_reward_without_popup_is_unchanged(self):
        game = RewardGame(gifts=2, overflow=False)
        self.assertEqual(game.play(), (2, 0))
        self.assertEqual(game.state, 'empty')


if __name__ == '__main__':
    unittest.main()
