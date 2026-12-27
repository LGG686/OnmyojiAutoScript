"""Exercise the scheduler without starting a game, emulator or queue worker."""
import unittest
from datetime import datetime, time, timedelta
from unittest.mock import Mock, call, patch

from module.exception import GameNotRunningError, RequestHumanTakeover, TaskEnd
from script import InstanceGuard, Script
from tasks.Script.config_device import Device as DeviceConfig
from tasks.Script.config_desktop import Desktop


class SchedulerRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.scheduler = Script('offline')
        self.scheduler.config = self.config = Mock()
        self.scheduler.device = self.device = Mock(is_desktop=False)
        self.config.script.device.run_background_only = True
        self.config.script.optimization.queue_mode = False
        self.config.script.error.error_repeated = False
        self.config.script.error.handle_error = True
        self.config.should_reload.return_value = False
        self.scheduler.exception_handler = Mock()
        logger = patch('script.logger')
        self.addCleanup(logger.stop)
        self.logger = logger.start()

    def test_repeated_game_exit_hits_failure_limit(self):
        self.device.screenshot.side_effect = GameNotRunningError('offline')
        self.scheduler.get_next_task = Mock(side_effect=['RealmRaid'] * 3)
        with patch('script.del_cached_property'), patch('script.I18n.trans_zh_cn'), self.assertRaises(SystemExit):
            self.scheduler.loop()
        self.assertEqual(self.scheduler.failure_record['RealmRaid'], 3)
        self.assertEqual(self.config.task_call.call_args_list, [call('Restart')] * 3)
        self.config.notifier.push.assert_called_once()

    def test_restart_can_run_without_a_game_window(self):
        self.device.screenshot.side_effect = GameNotRunningError('offline')
        with patch('script.load_module') as load:
            load.return_value.ScriptTask.return_value.run.side_effect = TaskEnd
            self.assertTrue(self.scheduler.run('Restart'))
        self.config.task_call.assert_not_called()

    def test_due_task_wakes_emulator_before_device_reconnect(self):
        self.scheduler._emulator_down = True
        self.scheduler.get_next_task = Mock(side_effect=['RealmRaid', StopIteration])
        self.scheduler.run = Mock(return_value=True)
        events = Mock()
        self.device.emulator_start = events.start
        with patch('script.Device', events.connect), self.assertRaises(StopIteration):
            events.connect.return_value.is_desktop = False
            self.scheduler.loop()
        self.assertEqual(events.mock_calls[:2], [call.start(), call.connect(self.config)])
        self.assertFalse(self.scheduler._emulator_down)
        self.scheduler.run.assert_called_once_with('RealmRaid')

    def test_failed_wakeup_keeps_device_down(self):
        self.scheduler._emulator_down = True
        self.device.emulator_start.return_value = False
        with patch('script.Device') as connect, self.assertRaises(RequestHumanTakeover):
            self.scheduler._wake_emulator_if_needed()
        connect.assert_not_called()
        self.assertTrue(self.scheduler._emulator_down)

    @patch('script.time.sleep')
    def test_queue_errors_do_not_grant_access(self, sleep):
        self.config.script.optimization.queue_mode = True
        guard = Mock()
        guard.try_acquire.side_effect = [OSError('locked'), True]
        with patch('script.InstanceGuard', POLL_INTERVAL=InstanceGuard.POLL_INTERVAL,
                   side_effect=[OSError('init'), guard]):
            self.assertTrue(self.scheduler._try_acquire_queue_token())
        self.assertEqual(sleep.call_args_list, [call(InstanceGuard.POLL_INTERVAL)] * 2)
        self.logger.exception.assert_called_once()
        self.device.emulator_stop.assert_not_called()

    @patch('script.time.sleep')
    def test_queue_wait_can_be_interrupted_by_config_reload(self, sleep):
        self.config.script.optimization.queue_mode = True
        self.config.should_reload.return_value = True
        self.scheduler.instance_guard = Mock()
        self.scheduler.instance_guard.try_acquire.return_value = False
        self.assertFalse(self.scheduler._try_acquire_queue_token())
        sleep.assert_called_once_with(InstanceGuard.POLL_INTERVAL)

    def _queue_at_night(self):
        before = datetime(2026, 12, 25, 22, 59, 58)
        self.config.script.optimization.queue_mode = True
        self.config.script.optimization.when_task_queue_empty = 'goto_main'
        self.scheduler.instance_guard = Mock(token_lost=False)
        self.scheduler.instance_guard.try_acquire.side_effect = [False, True]
        task = self.config.get_next.return_value
        task.command = 'RealmRaid'
        task.next_run = before + timedelta(seconds=1)
        return before

    def test_task_due_during_queue_wait_skips_idle_actions(self):
        before = self._queue_at_night()
        self.config.script.anti_ban.enable = False
        self.scheduler._handle_wait_during_idle = Mock(side_effect=AssertionError)
        with patch('script.datetime') as clock, patch('script.time.sleep') as pause:
            clock.now.return_value = before
            pause.side_effect = lambda seconds: setattr(clock.now, 'return_value', before + timedelta(seconds=seconds))
            self.assertEqual(self.scheduler.get_next_task(), 'RealmRaid')
        pause.assert_called_once_with(InstanceGuard.POLL_INTERVAL)

    def test_queue_wait_crosses_sleep_start(self):
        before = self._queue_at_night()
        policy = self.config.script.anti_ban
        policy.enable = True
        policy.sleep_start, policy.sleep_end = time(23), time(7)
        policy.daily_active_limit = timedelta(0)
        self.scheduler._handle_wait_during_idle = Mock(side_effect=StopIteration)
        with patch('script.datetime') as clock, patch('script.time.sleep') as pause:
            clock.now.return_value = before
            pause.side_effect = lambda seconds: setattr(clock.now, 'return_value', before + timedelta(seconds=seconds))
            with self.assertRaises(StopIteration):
                self.scheduler.get_next_task()
        self.scheduler._handle_wait_during_idle.assert_called_once_with(datetime(2026, 12, 26, 7))

    @patch('script.time.sleep')
    @patch('script.datetime')
    def test_sleep_releases_token_only_for_long_waits_with_due_tasks(self, clock, pause):
        self._queue_at_night()
        policy = self.config.script.anti_ban
        policy.enable = True
        policy.sleep_start, policy.sleep_end = time(23), time(7)
        policy.daily_active_limit = timedelta(0)
        self.config.script.optimization.queue_idle_threshold = 10
        self.config.pending_task = [self.config.get_next.return_value]
        self.config.should_reload.return_value = True
        guard = self.scheduler.instance_guard
        guard.should_release.return_value = False
        clock.now.return_value = datetime(2026, 12, 25, 23, 0, 1)
        self.scheduler.wait_until(clock.now.return_value + timedelta(minutes=2))
        guard.release.assert_not_called()
        self.scheduler.wait_until(datetime(2026, 12, 26, 7))
        guard.release.assert_called_once()

    @patch('script.time.sleep')
    def test_first_reliable_denial_closes_device_once_after_lock_error(self, pause):
        self.config.script.optimization.queue_mode = True
        self.config.script.optimization.when_task_queue_empty = 'close_game'
        self.scheduler.instance_guard = Mock()
        self.scheduler.instance_guard.try_acquire.side_effect = [OSError('locked'), False, False, True]
        self.device.emulator_stop.side_effect = lambda: pause.call_count == 1
        self.assertTrue(self.scheduler._try_acquire_queue_token())
        self.device.emulator_stop.assert_called_once()
        self.assertTrue(self.scheduler._emulator_down)
        self.config.start_watching.assert_called_once()

    def test_reload_during_queue_wait_never_starts_previous_instance(self):
        updated = Mock()
        for cfg, serial in [(self.config, 'A'), (updated, 'B')]:
            cfg.script.device = DeviceConfig(serial=serial, run_background_only=True)
            cfg.script.desktop = Desktop()
            cfg.script.optimization.queue_mode = True
            cfg.script.optimization.when_task_queue_empty = 'close_game'
            cfg.script.anti_ban.enable = False
            cfg.get_next.return_value = Mock(command='RealmRaid', next_run=datetime.now() - timedelta(seconds=1))
        self.config.should_reload.return_value = True
        self.device.config = self.config
        self.device.emulator_stop.return_value = True
        self.scheduler.instance_guard = Mock(token_lost=False)
        self.scheduler.instance_guard.try_acquire.side_effect = [False, True]
        self.scheduler.run = Mock(side_effect=StopIteration)
        with patch('script.time.sleep'), patch('module.config.config.Config', return_value=updated), \
                patch('script.Device') as connect, patch('module.device.device.Device', connect):
            connect.return_value.is_desktop = False
            with self.assertRaises(StopIteration):
                self.scheduler.loop()
        self.device.emulator_stop.assert_called_once()
        self.device.emulator_start.assert_not_called()
        self.assertEqual(connect.call_count, 1)
        self.assertIn(updated, [*connect.call_args.args, *connect.call_args.kwargs.values()])
        self.assertFalse(self.scheduler._emulator_down)

    def test_reload_compares_with_device_at_connection_time(self):
        for serial in ('A', 'B'):
            with self.subTest(serial=serial):
                scheduler = Script('offline')
                scheduler.config = self.config
                self.config.script.device = DeviceConfig(serial='A')
                self.config.script.desktop = Desktop()
                updated = Mock()
                updated.script.device = DeviceConfig(serial=serial, emulator_window_minimize=True)
                updated.script.desktop = Desktop()

                with patch('script.Device', return_value=self.device) as connect, \
                        patch('module.device.device.Device', connect), \
                        patch('module.config.config.Config', return_value=updated):
                    self.assertIs(scheduler.device, self.device)
                    scheduler._emulator_down = True
                    # task_delay 可先原地刷新配置，这时旧配置也已经指向新设备。
                    self.config.script = updated.script
                    scheduler._reload_config()
                    scheduler._wake_emulator_if_needed()
                if serial == 'A':
                    self.device.emulator_start.assert_called_once()
                else:
                    self.device.emulator_start.assert_not_called()
                    self.assertNotIn('device', scheduler.__dict__)
                self.device.reset_mock()

    def test_scheduler_exit_removes_queue_entry_even_on_failure(self):
        guard = self.scheduler.instance_guard = Mock()
        self.scheduler.get_next_task = Mock(side_effect=SystemExit(1))
        with self.assertRaises(SystemExit):
            self.scheduler.loop()
        guard.remove_from_queue.assert_called_once()
        self.assertIsNone(self.scheduler.instance_guard)
