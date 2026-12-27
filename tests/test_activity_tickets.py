"""Exercise activity ticket checks without a game device or an OCR server."""

import unittest
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np

from module.base.timer import Timer
from module.exception import TaskEnd
from module.ocr.sub_ocr import DigitCounter
from tasks.ActivityShikigami.script_task import ScriptTask as Activity
from tasks.BudokaiTournament.script_task import ScriptTask as Tournament


class ActivityTicketTests(unittest.TestCase):
    activities = [(Activity, 'ap', 'ActivityShikigami'),
                  (Tournament, 'daily_training', 'BudokaiTournament')]

    def make_task(self, kind, mode):
        task = kind.__new__(kind)
        task.conf = SimpleNamespace(
            general_climb=SimpleNamespace(run_sequence_v=[mode], limit_time_v=None, ap_limit=10),
            general_battle=Mock(),
            run_sequence=lambda: [mode],
            daily_training=SimpleNamespace(limit_daily_training=5),
        )
        task.config = SimpleNamespace(model=SimpleNamespace(running_task=''))
        task.device = SimpleNamespace(image=np.zeros((720, 1280, 3), dtype=np.uint8))
        task.wait_until_appear = Mock(return_value=True)
        task.screenshot = Mock()
        task.goto_page = Mock()
        task.set_next_run = Mock()
        return task

    def mock_ocr(self, rule, *values):
        model = Mock()
        model.ocr_single_line.side_effect = [(text, 1.0) for text in values]
        context = patch.dict(rule.__dict__, model=model)
        context.start()
        self.addCleanup(context.stop)
        return model.ocr_single_line

    def test_digit_api_keeps_true_zero_and_counter_preserves_input_in_log(self):
        task = self.make_task(Activity, 'ap')
        self.mock_ocr(task.O_REMAIN_AP, '00', '000', '12')
        self.assertEqual([task.O_REMAIN_AP.ocr(task.device.image) for _ in range(3)], [0, 0, 12])
        with patch('module.ocr.sub_ocr.logger.warning') as warning:
            self.assertEqual(DigitCounter.ocr_str_digit_counter('invalid text'), (0, 0, 0))
            self.assertIn('invalid text', warning.call_args.args[0])
        self.assertEqual(DigitCounter.ocr_str_digit_counter('3/8'), (3, 5, 8))

    def test_counter_log_preserves_raw_text_before_cleanup(self):
        task = self.make_task(Activity, 'boss')
        rule = task.O_REMAIN_BOSS
        self.mock_ocr(rule, '12/XX')
        with patch('module.ocr.base_ocr.logger.warning') as warning:
            self.assertEqual(rule.ocr(task.device.image), (0, 0, 0))
            self.assertIn('12/XX', warning.call_args_list[0].args[0])
            self.assertIn(str(rule.roi), warning.call_args_list[0].args[0])

    def test_missing_button_never_reads_ticket_area(self):
        task = self.make_task(Tournament, 'daily_training')
        task.wait_until_appear.return_value = False
        read = self.mock_ocr(task.O_REMAIN_AP)
        with self.assertRaises(TaskEnd):
            task.check_tickets_enough()
        task.set_next_run.assert_called_once()
        self.assertEqual(task.wait_until_appear.call_count, 3)
        read.assert_not_called()

    def test_button_timeout_and_unclear_ocr_retry_until_positive(self):
        task = self.make_task(Activity, 'ap')
        task.wait_until_appear.side_effect = [False, True, True]
        read = self.mock_ocr(task.O_REMAIN_AP, '00', '900')
        self.assertTrue(task.check_tickets_enough())
        self.assertEqual(read.call_count, 2)
        task.set_next_run.assert_not_called()

    def test_zero_requires_confirmation(self):
        task = self.make_task(Tournament, 'daily_training')
        self.mock_ocr(task.O_REMAIN_AP, '0', '7', '0', '0')
        self.assertTrue(task.check_tickets_enough())
        self.assertFalse(task.check_tickets_enough())
        task.set_next_run.assert_not_called()

    def test_cultivation_drills_accepts_plain_number_or_valid_counter(self):
        task = self.make_task(Tournament, 'cultivation_drills')
        self.mock_ocr(task.O_REMAIN_BOSS, '5', '12/10', '3/10', '10/10', '10/10')
        self.assertTrue(task.check_tickets_enough())
        self.assertTrue(task.check_tickets_enough())
        self.assertFalse(task.check_tickets_enough())
        task.wait_until_appear.assert_not_called()
        self.assertEqual(task.screenshot.call_count, 5)

    def test_ticket_digits_keep_corrections_but_reject_unclear_input(self):
        task = self.make_task(Activity, 'ap')
        read = self.mock_ocr(task.O_REMAIN_AP, '1,200', '1O', '1l', '00', 'noise', '0/30/8')
        self.assertTrue(task.check_tickets_enough())
        self.assertEqual(read.call_count, 1)
        self.assertTrue(task.check_tickets_enough())
        self.assertEqual(read.call_count, 2)
        self.assertTrue(task.check_tickets_enough())
        self.assertEqual(read.call_count, 3)
        with self.assertRaises(TaskEnd):
            task.check_tickets_enough()
        task.set_next_run.assert_called_once()

    def run_activity(self, kind, mode, visible, *counts):
        task = self.make_task(kind, mode)
        del task.wait_until_appear  # 走实际等待和截图逻辑。
        task.conf.general_climb.random_sleep = task.conf.daily_training.random_sleep = False
        task.conf.general_climb.active_souls_clean = task.conf.daily_training.active_souls_clean = False
        task.ui_click = task.ui_clicks = task.switch_soul = Mock()
        task.lock_team = Mock()
        task.ocr_appear = Mock(return_value=visible)
        task.appear_then_click = task.ui_reward_appear_click = Mock(return_value=False)
        task.appear = Mock(side_effect=lambda rule: rule is task.I_TO_BATTLE_MAIN)
        read = self.mock_ocr(task.O_REMAIN_AP, *counts)
        with patch('module.base.timer.time.time', return_value=100) as clock:
            def frame():
                clock.return_value += 1.1
                if task.screenshot.call_count > 20:
                    self.fail('Activity loop did not stop after 20 frames')

            def battle():
                clock.return_value += 240
                return True

            task.screenshot.side_effect = frame
            task.start_battle = Mock(side_effect=battle)
            with self.assertRaises(TaskEnd):
                task.run()
        return task, read

    def test_full_activity_loop_defers_missing_button_or_unreadable_tickets(self):
        for kind, mode, name in self.activities:
            for visible in (False, True):
                with self.subTest(task=name, visible=visible):
                    start = datetime.now()
                    task, read = self.run_activity(kind, mode, visible, '', '00', 'noise')
                    self.assertEqual(read.call_count, 3 if visible else 0)
                    task.start_battle.assert_not_called()
                    self.assertEqual(task.goto_page.call_count, 1)
                    task.set_next_run.assert_called_once()
                    request = task.set_next_run.call_args.kwargs
                    self.assertEqual(request['task'], name)
                    self.assertFalse(request['success'])
                    self.assertFalse(request['server'])
                    self.assertTrue(start < request['target'] <= datetime.now() + timedelta(minutes=5))

    def test_full_activity_loop_finishes_after_battle_and_confirmed_zero(self):
        for kind, mode, name in self.activities:
            with self.subTest(task=name):
                task, read = self.run_activity(kind, mode, True, '1,200', '0', '0')
                task.start_battle.assert_called_once()
                self.assertEqual(read.call_count, 3)
                self.assertEqual(task.goto_page.call_count, 2)
                task.set_next_run.assert_called_once_with(task=name, success=True)

    def test_transient_button_loss_resets_after_battle(self):
        task = self.make_task(Activity, 'ap')
        task.ocr_appear = Mock(side_effect=[False, True, False, True])
        missing = Timer(10)
        with patch('module.base.timer.time.time', side_effect=[100, 101, 200, 201]):
            self.assertFalse(task._challenge_ready(missing))
            self.assertTrue(task._challenge_ready(missing))
            self.assertFalse(task._challenge_ready(missing))
            self.assertTrue(task._challenge_ready(missing))
        task.set_next_run.assert_not_called()
