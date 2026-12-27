"""Offline tests for WeeklyTrifles._share_collect transition and exit guards."""

import unittest
from types import SimpleNamespace
from unittest.mock import patch

from module.base.timer import Timer
from module.exception import GameStuckError
from tasks.WeeklyTrifles.script_task import ScriptTask


class OfflineWeeklyTrifles(ScriptTask):
    def __init__(
        self,
        transition_delay=1.5,
        start_in_attr_overview=False,
        stick_on_enter=False,
        stick_on_exit=False,
        exit_to_main=False,
    ):
        self.device = SimpleNamespace(click=self.record_click, image=None)
        self.now = 100.0
        self.frames = 0
        self.interval_timer = {}
        self.clicks = []
        self.transition_delay = transition_delay
        self.shiki_click_time = None
        self.share_progress_clicked = False
        self.share_wechat_clicked = False
        self.reward_claimed = False
        self.returned_from_preview = False
        self.returned_to_collection = False
        self.returned_to_main = False
        self.in_attr_overview = start_in_attr_overview
        self.stick_on_enter = stick_on_enter
        self.stick_on_exit = stick_on_exit
        self.exit_to_main = exit_to_main

    def goto_page(self, page):
        pass

    def record_click(self, x, y, control_name):
        self.clicks.append((self.now, control_name))
        if control_name == self.I_WT_SHIKIAGMI.name:
            if self.shiki_click_time is None:
                self.shiki_click_time = self.now
            else:
                # Second click during transition lands on the overlapping attribute badge -> 属性一览
                self.in_attr_overview = True
        elif control_name == self.I_WT_SHARE_PROGRESS.name:
            self.share_progress_clicked = True
        elif control_name == self.I_WT_COLLECT_WECHAT.name:
            self.share_wechat_clicked = True
        elif control_name == self.I_UI_BACK_RED.name:
            if not self.stick_on_exit:
                self.returned_from_preview = True
        elif control_name == self.I_UI_BACK_YELLOW.name:
            if self.stick_on_enter:
                return
            if self.in_attr_overview:
                self.in_attr_overview = False
            elif self.returned_from_preview and not self.stick_on_exit:
                if self.exit_to_main:
                    self.returned_to_main = True
                else:
                    self.returned_to_collection = True

    def screenshot(self):
        self.now += 0.5
        self.frames += 1
        if self.frames > 200:
            raise AssertionError("WeeklyTrifles._share_collect exceeded max frames")

    def ui_reward_appear_click(self):
        if self.share_wechat_clicked and not self.reward_claimed:
            self.reward_claimed = True
            return True
        return False

    def _rule_visible(self, rule):
        if self.returned_to_main:
            return rule is self.I_CHECK_MAIN
        if self.returned_to_collection:
            return rule is self.I_WT_SHIKIAGMI
        if self.returned_from_preview:
            return rule is self.I_UI_BACK_YELLOW
        if self.reward_claimed:
            return rule is self.I_UI_BACK_RED
        if self.share_wechat_clicked:
            return rule is self.I_WT_QR_CODE
        if self.share_progress_clicked:
            return rule in (self.I_WT_LOGO, self.I_WT_COLLECT_WECHAT)
        if self.stick_on_enter:
            return rule is self.I_UI_BACK_YELLOW
        if self.in_attr_overview:
            return rule is self.I_UI_BACK_YELLOW
        if self.shiki_click_time is None:
            return rule in (self.I_WT_SHIKIAGMI, self.I_UI_BACK_YELLOW)
        if self.now - self.shiki_click_time < self.transition_delay:
            return rule in (self.I_WT_SHIKIAGMI, self.I_UI_BACK_YELLOW)
        return rule in (self.I_WT_SHARE_PROGRESS, self.I_UI_BACK_YELLOW)

    def appear(self, target, interval=None, threshold=None):
        if interval:
            if target.name in self.interval_timer:
                if self.interval_timer[target.name].limit != interval:
                    self.interval_timer[target.name] = Timer(interval)
            else:
                self.interval_timer[target.name] = Timer(interval)
            if not self.interval_timer[target.name].reached():
                return False
        matched = self._rule_visible(target)
        if matched and interval:
            self.interval_timer[target.name].reset()
        return matched


class WeeklyTriflesShareCollectTests(unittest.TestCase):
    def run_share_collect(self, task):
        with patch("module.base.timer.time.time", side_effect=lambda: task.now):
            task._share_collect()

    def test_slow_transition_does_not_double_click_shikigami(self):
        task = OfflineWeeklyTrifles(transition_delay=2.0)
        self.run_share_collect(task)
        shiki_clicks = [c for c in task.clicks if c[1] == task.I_WT_SHIKIAGMI.name]
        self.assertEqual(len(shiki_clicks), 1)
        self.assertFalse(task.in_attr_overview)
        self.assertTrue(task.returned_to_collection)

    def test_recovers_from_accidental_attribute_overview_subpage(self):
        task = OfflineWeeklyTrifles(transition_delay=0.5, start_in_attr_overview=True)
        task.shiki_click_time = 90.0
        self.run_share_collect(task)
        back_clicks = [c for c in task.clicks if c[1] == task.I_UI_BACK_YELLOW.name]
        self.assertGreaterEqual(len(back_clicks), 2)
        self.assertFalse(task.in_attr_overview)
        self.assertTrue(task.returned_to_collection)

    def test_enter_stage_raises_stuck_error_on_timeout(self):
        task = OfflineWeeklyTrifles(stick_on_enter=True)
        with self.assertRaisesRegex(GameStuckError, "Enter share collect timeout"):
            self.run_share_collect(task)

    def test_exit_stage_accepts_page_main_fallback(self):
        task = OfflineWeeklyTrifles(transition_delay=1.0, exit_to_main=True)
        self.run_share_collect(task)
        self.assertTrue(task.returned_to_main)

    def test_exit_stage_raises_stuck_error_on_timeout(self):
        task = OfflineWeeklyTrifles(transition_delay=1.0, stick_on_exit=True)
        with self.assertRaisesRegex(GameStuckError, "Exit share collect timeout"):
            self.run_share_collect(task)


if __name__ == "__main__":
    unittest.main()
