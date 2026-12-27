"""离开猫咪小屋时弹出活动广告，离线回归测试，不需要设备和 OCR。"""
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import cv2
import numpy as np

from module.exception import TaskEnd
from tasks.GameUi.page import page_main
from tasks.GameUi.session import NavigatorSession
from tasks.Pets.script_task import ScriptTask

# 真实截图：皮肤广告右上角的关闭按钮
AD_CLOSE = Path(__file__).parent / 'fixtures' / 'skin_ad_close.png'
AD_X, AD_Y = 1120, 0


def paste(*rules):
    frame = np.zeros((720, 1280, 3), dtype=np.uint8)
    for rule in rules:
        x, y = rule.roi_front[:2]
        height, width = rule.image.shape[:2]
        frame[y:y + height, x:x + width] = rule.image
    return frame


def ad_frame():
    close = cv2.cvtColor(cv2.imread(str(AD_CLOSE)), cv2.COLOR_BGR2RGB)
    frame = paste()
    frame[AD_Y:AD_Y + close.shape[0], AD_X:AD_X + close.shape[1]] = close
    return frame


class PetsGame(ScriptTask):
    """按点击切换画面的假游戏，图片识别和页面导航都用正式代码"""

    def __init__(self, ad):
        # 不调用父类的 __init__，避免创建真实的 Config 和 Device
        self.interval_timer = {}
        self.ad = ad
        self.state, self.now, self.clicks = 'main', 1000.0, []
        self.frames = {
            'main': paste(self.I_CHECK_MAIN, self.I_PET_HOUSE),
            'house': paste(self.I_PET_FEAST, self.I_PET_EXIT),
            'ad': ad_frame(),
        }
        self.config = SimpleNamespace(
            pets=SimpleNamespace(pets_config=SimpleNamespace(pets_feast=False)),
            script=SimpleNamespace(device=SimpleNamespace(control_method='minitouch')),
        )
        self.device = SimpleNamespace(
            image=self.frames[self.state],
            click=self.on_click,
            app_lost_login=lambda: False,
            app_is_running=lambda: True,
            get_orientation=lambda: None,
        )
        self.navigator = NavigatorSession(task_category='pets')
        self.navigator.bootstrap([page_main])
        self.set_next_run = Mock()

    def screenshot(self):
        self.now += 0.35
        if self.now > 1060:
            raise AssertionError(f'stuck at {self.state}')
        self.device.image = self.frames[self.state]
        return self.device.image

    def on_click(self, x, y, control_name=None):
        self.clicks.append(control_name)
        if self.state == 'main' and control_name == self.I_PET_HOUSE.name:
            self.state = 'house'
        elif self.state == 'house' and control_name == self.I_PET_EXIT.name:
            self.state = 'ad' if self.ad else 'main'
        elif self.state == 'ad' and control_name == self.I_UI_BACK_RED.name:
            self.state = 'main'
        else:
            raise AssertionError(f'Unexpected click {control_name} at {self.state}')

    def play(self):
        clock = SimpleNamespace(time=lambda: self.now, sleep=lambda _: None)
        with patch('module.base.timer.time', clock), patch('tasks.GameUi.navigator.time', clock):
            self.run()


class PetsExitTest(unittest.TestCase):
    def test_ad_is_closed_and_task_finishes(self):
        game = PetsGame(ad=True)
        with self.assertRaises(TaskEnd):
            game.play()
        self.assertEqual(game.state, 'main')
        self.assertEqual(game.clicks, [game.I_PET_HOUSE.name, game.I_PET_EXIT.name, game.I_UI_BACK_RED.name])
        game.set_next_run.assert_called_once_with(task='Pets', success=True, finish=True)

    def test_exit_without_ad_is_unchanged(self):
        game = PetsGame(ad=False)
        with self.assertRaises(TaskEnd):
            game.play()
        self.assertEqual(game.state, 'main')
        self.assertEqual(game.clicks, [game.I_PET_HOUSE.name, game.I_PET_EXIT.name])


if __name__ == '__main__':
    unittest.main()
