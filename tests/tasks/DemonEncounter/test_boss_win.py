"""逢魔首领结算页的离线回归测试，不需要设备和 OCR。"""
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import cv2
import numpy as np

from tasks.DemonEncounter.config import DemonBattleConfig
from tasks.DemonEncounter.script_task import ScriptTask

# 真实截图：首领伤害排名页，只截取顶部的鼓面，不含玩家信息
WIN = Path(__file__).parent / 'fixtures' / 'boss_win.png'
WIN_X, WIN_Y = 239, 36


def paste(*rules):
    frame = np.zeros((720, 1280, 3), dtype=np.uint8)
    for rule in rules:
        x, y = rule.roi_front[:2]
        height, width = rule.image.shape[:2]
        frame[y:y + height, x:x + width] = rule.image
    return frame


def win_frame():
    win = cv2.cvtColor(cv2.imread(str(WIN)), cv2.COLOR_BGR2RGB)
    frame = paste()
    frame[WIN_Y:WIN_Y + win.shape[0], WIN_X:WIN_X + win.shape[1]] = win
    return frame


class BossGame(ScriptTask):
    """按时间和点击切换画面的假游戏，只运行 execute_boss"""

    def __init__(self, prepare=False, reward_delay=1):
        # 不调用父类的 __init__，避免创建真实的 Config 和 Device
        self.interval_timer = {}
        self.conf = SimpleNamespace(best_demon_boss_config=SimpleNamespace(),
                                    demon_battle_config=DemonBattleConfig())
        self.O_DE_BOSS_PEOPLE = SimpleNamespace(ocr=lambda image: (10, 290, 300))
        self.device = SimpleNamespace(
            image=None, click=self.on_click,
            click_record_clear=lambda: None,
            stuck_record_clear=lambda: None,
            stuck_record_add=lambda button: None,
        )
        self.state, self.now, self.clicks, self.battles = 'detail', 1000.0, [], 0
        # 不用点击、到时间自己切换的画面：{画面: (秒数, 下一个画面)}
        self.auto = {
            'gather': (10, 'prepare' if prepare else 'fight'),
            'fight': (30, 'win'),
            'loading': (reward_delay, 'reward'),
        }
        self.since = self.now
        self.frames = {
            'detail': paste(self.I_BOSS_FIRE),
            'gather': paste(self.I_BOSS_GATHER),
            'prepare': paste(self.I_PREPARE_HIGHLIGHT),
            'fight': paste(),
            'win': win_frame(),
            'loading': paste(),
            'reward': paste(self.I_REWARD),
            'done': paste(self.I_BOSS_GATHER, self.I_BOSS_DONE_CHECK, self.I_BOSS_BACK_WHITE),
            'map': paste(self.I_DE_LOCATION),
        }

    def go(self, state):
        self.state, self.since = state, self.now

    def sleep(self, seconds):
        self.now += seconds

    def screenshot(self):
        self.now += 0.35
        if self.now > 1300:
            raise AssertionError(f'stuck at {self.state}')
        if self.state in self.auto and self.now - self.since > self.auto[self.state][0]:
            self.go(self.auto[self.state][1])
        self.device.image = self.frames[self.state]
        return self.device.image

    def on_click(self, x, y, control_name=None):
        self.clicks.append(control_name)
        target = {
            ('detail', self.I_BOSS_FIRE.name): 'gather',
            ('win', self.I_DE_WIN.name): 'loading',
            ('reward', self.I_REWARD.name): 'done',
            ('done', self.I_BOSS_BACK_WHITE.name): 'map',
        }.get((self.state, control_name))
        if target is None:
            raise AssertionError(f'Unexpected click {control_name} at {self.state}')
        self.go(target)

    def run_general_battle(self, config=None, buff=None):
        # 战前设置不在这里测试，直接开打；等待结算用正式代码
        self.battles += 1
        self.go('fight')
        return self.battle_wait(random_click_swipt_enable=False)

    def play(self):
        clock = SimpleNamespace(time=lambda: self.now, monotonic=lambda: self.now, sleep=self.sleep)
        with patch('module.base.timer.time', clock), \
                patch('tasks.DemonEncounter.script_task.time', clock), \
                patch('tasks.DemonEncounter.script_task.sleep', self.sleep):
            self.execute_boss()


class BossWinPageTest(unittest.TestCase):
    def check(self, game, battles):
        game.play()
        self.assertEqual(game.state, 'map')
        self.assertEqual(game.battles, battles)
        self.assertEqual(game.clicks, [game.I_BOSS_FIRE.name, game.I_DE_WIN.name,
                                       game.I_REWARD.name, game.I_BOSS_BACK_WHITE.name])

    def test_win_page_without_prepare_button(self):
        self.check(BossGame(), battles=0)

    def test_reward_shown_after_battle_wait_returned(self):
        # battle_wait 点完胜利页 3 秒后返回，奖励页可能更晚出现
        self.check(BossGame(prepare=True, reward_delay=6), battles=1)

    def test_normal_battle_is_unchanged(self):
        self.check(BossGame(prepare=True), battles=1)


if __name__ == '__main__':
    unittest.main()
