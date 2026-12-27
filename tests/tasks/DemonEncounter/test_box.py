"""逢魔宝箱购买流程的离线回归测试，不需要设备和 OCR。"""
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import cv2
import numpy as np

from module.exception import GameStuckError
from tasks.DemonEncounter.script_task import ScriptTask

# 真实的“获得奖励”弹窗（购买体力后），只截取弹窗部分
REWARD = Path(__file__).parent / 'fixtures' / 'box_reward.png'
REWARD_X, REWARD_Y = 340, 170
POPUP = (350, 180, 927, 470)  # 点弹窗里面关不掉


def paste(frame, *rules):
    for rule in rules:
        x, y = rule.roi_front[:2]
        height, width = rule.image.shape[:2]
        frame[y:y + height, x:x + width] = rule.image
    return frame


def blank():
    return np.zeros((720, 1280, 3), dtype=np.uint8)


def reward_popup():
    popup = cv2.cvtColor(cv2.imread(str(REWARD)), cv2.COLOR_BGR2RGB)
    frame = blank()
    frame[REWARD_Y:REWARD_Y + popup.shape[0], REWARD_X:REWARD_X + popup.shape[1]] = popup
    return frame


class BoxGame(ScriptTask):
    """按点击切换画面的假游戏，只运行 _box"""

    def __init__(self, item=None, sushi=False, opens=True, pays=True, delay=0):
        # 不调用父类的 __init__，避免创建真实的 Config 和 Device
        self.interval_timer = {}
        self.config = SimpleNamespace(demon_encounter=SimpleNamespace(
            box_buy_config=SimpleNamespace(box_buy_sushi=sushi)))
        self.device = SimpleNamespace(image=None, click=self.on_click)
        self.opens, self.pays, self.delay = opens, pays, delay
        self.state, self.now, self.clicks, self.waiting = 'map', 1000.0, [], 0
        items = [item] if item else []
        self.frames = {
            'map': paste(blank(), self.I_DE_LOCATION, self.I_DE_FIND),
            'box': paste(blank(), self.I_DE_FIND, self.I_JADE_50, *items),
            # 截图里就是体力，其他物品贴在同样的位置
            'reward': paste(reward_popup(), *(rule for rule in items if rule is not self.I_SUSHI)),
        }
        self.frames['paying'] = self.frames['map']

    def screenshot(self):
        self.now += 0.35
        if self.now > 1200:
            raise AssertionError(f'stuck at {self.state}: {self.clicks[-5:]}')
        if self.state == 'paying':
            self.waiting += 1
            if self.waiting > self.delay:
                self.state = 'reward'
        self.device.image = self.frames[self.state]

    def on_click(self, x, y, control_name=None):
        self.clicks.append(control_name)
        # 和 Device.click_record_check 一致：同一按钮点 10 次会重启游戏
        if self.clicks.count(control_name) >= 10:
            raise AssertionError(f'Too many click for a button: {control_name}')
        if self.state == 'map' and control_name == self.C_DE_4.name and self.opens:
            self.state = 'box'
        elif self.state == 'box' and control_name == self.I_JADE_50.name:
            self.state = 'paying' if self.pays else 'box'
        elif self.state == 'box':
            self.state = 'map'
        elif self.state == 'reward' and not (POPUP[0] <= x <= POPUP[2] and POPUP[1] <= y <= POPUP[3]):
            self.state = 'map'

    def play(self):
        with patch('module.base.timer.time', SimpleNamespace(time=lambda: self.now)):
            self._box(self.C_DE_4)
        return self.clicks.count(self.I_JADE_50.name)


class DemonEncounterBoxTest(unittest.TestCase):
    def test_sushi_is_bought_once_and_reward_is_closed(self):
        game = BoxGame(sushi=True, item=ScriptTask.I_SUSHI)
        self.assertEqual(game.play(), 1)
        self.assertEqual(game.state, 'map')

    def test_amulet_is_bought_once_and_reward_is_closed(self):
        game = BoxGame(item=ScriptTask.I_MYSTERY_AMULET)
        self.assertEqual(game.play(), 1)
        self.assertEqual(game.state, 'map')

    def test_reward_popup_may_appear_late(self):
        game = BoxGame(item=ScriptTask.I_MYSTERY_AMULET, delay=5)
        self.assertEqual(game.play(), 1)
        self.assertEqual(game.state, 'map')
        self.assertIn(ScriptTask.I_UI_REWARD.name, game.clicks)

    def test_unwanted_box_is_closed_without_buying(self):
        for item in (None, ScriptTask.I_SUSHI):
            game = BoxGame(item=item)
            self.assertEqual(game.play(), 0)
            self.assertEqual(game.state, 'map')

    def test_failed_payment_is_not_repeated_forever(self):
        game = BoxGame(item=ScriptTask.I_MYSTERY_AMULET, pays=False)
        self.assertLessEqual(game.play(), 3)
        self.assertEqual(game.state, 'map')

    def test_box_that_does_not_open_is_skipped(self):
        game = BoxGame(opens=False)
        self.assertEqual(game.play(), 0)

    def test_box_that_cannot_be_closed_raises(self):
        game = BoxGame()
        game.frames['map'] = game.frames['box']
        with self.assertRaises(GameStuckError):
            game.play()


if __name__ == '__main__':
    unittest.main()
