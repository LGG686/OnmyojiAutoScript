"""Exercise raid ticket and reward handling without a connected device."""

import unittest
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np

from module.config.config import Config
from module.exception import TaskEnd
from tasks.RealmRaid.script_task import ScriptTask


class RealmRaidTests(unittest.TestCase):
    def setUp(self):
        task = self.task = ScriptTask.__new__(ScriptTask)
        task.config = SimpleNamespace(model=SimpleNamespace(running_task="RealmRaid"))
        task.device = SimpleNamespace(image=np.zeros((720, 1280, 3), dtype=np.uint8))
        task.screenshot = Mock()
        task.wait_until_appear = Mock(return_value=True)
        task.appear_then_click = Mock()
        task.set_next_run = Mock()
        model = Mock()
        self.read = model.ocr_single_line
        ocr = patch.dict(task.O_NUMBER.__dict__, model=model)
        ocr.start()
        self.addCleanup(ocr.stop)
        task.O_TEXT = Mock()
        task.O_TEXT.ocr.return_value = ''

    def readings(self, *counts):
        self.read.side_effect = [(text, 1.0) for text in counts]

    def assert_deferred(self, action):
        with self.assertRaises(TaskEnd):
            action()
        self.task.set_next_run.assert_called_once()
        request = self.task.set_next_run.call_args.kwargs
        self.assertEqual(request['task'], 'RealmRaid')
        self.assertFalse(request['success'])
        self.assertTrue(request['finish'])
        self.assertFalse(request['server'])
        self.assertTrue(datetime.now() < request['target'] <= datetime.now() + timedelta(minutes=5))

    def test_empty_and_below_base_are_normal_stops(self):
        self.readings('0/30', '0/30', '4/30', '4/30', '5/30')
        self.assertFalse(self.task.is_ticket())
        self.assertFalse(self.task.check_ticket(5))
        self.assertTrue(self.task.check_ticket(5))
        self.task.set_next_run.assert_not_called()

    def test_retries_invalid_counters(self):
        self.readings('1//2', '31/30', '7/3O')
        self.assertTrue(self.task.check_ticket())
        self.task.set_next_run.assert_not_called()

    def test_three_failed_reads_defer_ticket_check(self):
        self.readings('0/30x8', '0/30x8', '7x/30')
        self.assert_deferred(self.task.check_ticket)
        self.assertEqual(self.read.call_count, 3)

    def test_missing_raid_page_aborts_before_reading(self):
        self.task.wait_until_appear.return_value = False
        self.assert_deferred(self.task.check_ticket)
        self.task.wait_until_appear.assert_called_once_with(self.task.I_BACK_RED, wait_time=10)
        self.read.assert_not_called()

    def test_reward_clears_before_retry(self):
        self.readings('0/0', '3/30')
        self.task.O_TEXT.ocr.side_effect = ['奖励', '遮挡', '3/30']
        self.assertTrue(self.task.check_ticket())
        self.task.appear_then_click.assert_called_once_with(self.task.I_SOUL_RAID, interval=1.5)

    def test_reward_times_out_even_if_button_stays_visible(self):
        self.task.O_TEXT.ocr.return_value = '遮挡'
        with patch('tasks.RealmRaid.script_task.time.monotonic', side_effect=[0, 1, 10]):
            self.assert_deferred(self.task.reward_detect_click)
        self.assertEqual(self.task.appear_then_click.call_count, 1)

    def test_ambiguous_and_low_readings_do_not_stop_on_first_frame(self):
        for first in ('0/30/8', '3/30/1', '0/30', '1/30'):
            with self.subTest(first=first):
                self.read.reset_mock()
                self.readings(first, '7/30')
                self.assertTrue(self.task.check_ticket(base=2))
                self.assertEqual(self.read.call_count, 2)
                self.task.set_next_run.assert_not_called()

    def test_invalid_read_breaks_zero_confirmation(self):
        self.readings('0/30', '0/0', '0/30')
        self.assert_deferred(self.task.check_ticket)

    def test_retry_time_is_capped_without_extending_custom_interval(self):
        config = self.task.config = Config.__new__(Config)
        scheduler = SimpleNamespace()
        config.model = SimpleNamespace(running_task='RealmRaid', realm_raid=SimpleNamespace(scheduler=scheduler))
        config.reload = config.save = Mock()
        del self.task.set_next_run  # 使用实际的任务调度逻辑，只替换配置文件读写。
        for interval, expected in [(timedelta(days=1), 300), (timedelta(seconds=45), 45)]:
            with self.subTest(interval=interval):
                scheduler.failure_interval = interval
                start = datetime.now().replace(microsecond=0)
                with self.assertRaises(TaskEnd):
                    self.task.defer_ticket_check('unreadable')
                self.assertAlmostEqual((scheduler.next_run - start).total_seconds(), expected, delta=1)
