import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from module.config.instance_guard import InstanceGuard, _QueueState


class TestInstanceGuard(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "state.json"
        state_file = patch.object(_QueueState, "STATE_FILE", self.path)
        state_file.start()
        self.addCleanup(state_file.stop)
        self.a, self.b, self.c = (InstanceGuard(name) for name in "abc")
        for guard in (self.a, self.b, self.c):
            self.addCleanup(guard._heartbeat.stop)

    def test_release_reserves_turn_for_first_waiter(self):
        self.assertTrue(self.a.try_acquire())
        self.assertFalse(self.b.try_acquire())
        self.assertFalse(self.c.try_acquire())
        self.a.release()
        self.assertFalse(self.a.try_acquire())
        self.assertFalse(self.c.try_acquire())
        self.assertTrue(self.b.try_acquire())
        self.assertTrue(self.b.try_acquire())
        self.b.remove_from_queue()
        self.assertFalse(self.a.try_acquire())
        self.assertTrue(self.c.try_acquire())

    def test_stale_holder_still_respects_fifo(self):
        self.assertTrue(self.a.try_acquire())
        self.assertFalse(self.b.try_acquire())
        state = self.a._state.read()
        state["timestamp"] = "2000-01-01T00:00:00"
        self.a._state.write(state)
        self.assertFalse(self.c.try_acquire())
        self.assertTrue(self.b.try_acquire())

    def test_dead_waiter_expires_while_next_waiter_keeps_polling(self):
        self.assertTrue(self.a.try_acquire())
        with patch("module.config.instance_guard.time.time", return_value=1000) as clock:
            self.assertFalse(self.b.try_acquire())
            self.assertFalse(self.c.try_acquire())
            clock.return_value += _QueueState.WAITER_TIMEOUT - 1
            self.assertFalse(self.c.try_acquire())
            self.a.release()
            clock.return_value += 2
            self.assertFalse(self.a.try_acquire())
            self.assertTrue(self.c.try_acquire())
        self.assertEqual(self.c._state.read()["queue"], ["a"])

    def test_legacy_queue_and_explicit_waiter_removal(self):
        self.a._state.write({"queue": ["b"], "current": None, "timestamp": None})
        self.assertFalse(self.c.try_acquire())
        self.b.remove_from_queue()
        self.assertTrue(self.c.try_acquire())
        self.assertEqual(self.c._state.read()["waiter_seen"], {})

    def test_damaged_file_is_not_treated_as_empty(self):
        self.path.write_text("{", encoding="utf-8")
        with self.assertRaises(json.JSONDecodeError):
            self.a.try_acquire()
        self.assertEqual(self.path.read_text(encoding="utf-8"), "{")

    def test_damaged_state_does_not_leave_heartbeat_or_file_lock_running(self):
        self.assertTrue(self.a.try_acquire())
        thread = self.a._heartbeat._thread
        self.path.write_text("{", encoding="utf-8")
        with self.assertRaises(json.JSONDecodeError):
            self.a.remove_from_queue()
        thread.join(timeout=2)
        self.assertFalse(thread.is_alive())
        with self.assertRaises(json.JSONDecodeError):
            with self.a._state:
                self.fail("Invalid state was accepted")
        self.assertFalse(self.a._state._lock.is_locked)
