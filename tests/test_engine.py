from dataclasses import replace
from threading import Event
from time import monotonic, sleep
import unittest
from unittest.mock import Mock, call

from horde_clicker.config import Action, Settings, Target
from horde_clicker.engine import Playback, Status, WindowState


TARGET = Target(10, "Проверка", 20, 30, "test.exe", 40)
KEY = Action("key", key="a")


class PlaybackTests(unittest.TestCase):
    def setUp(self):
        self.backend = Mock()
        self.backend.window_state.return_value = WindowState.ACTIVE
        self.backend.perform.side_effect = lambda _action, _target, allowed, _wait: allowed()
        self.player = Playback(self.backend)
        self.addCleanup(self.stop_player)

    def stop_player(self):
        self.player.stop()
        self.player.join(1)
        self.assertFalse(self.player.is_active())

    def start(self, actions=(KEY,), cycle_ms=0, repeat_count=1):
        self.assertTrue(self.player.start(Settings(actions, cycle_ms, repeat_count), TARGET))

    def wait_for(self, test):
        deadline = monotonic() + 2
        while not test():
            if monotonic() >= deadline:
                self.fail(f"Condition not reached. Playback state: {self.player.snapshot()}")
            sleep(0.005)

    def wait_status(self, status):
        self.wait_for(lambda: self.player.snapshot().status is status)

    def test_action_order_and_finite_repeats(self):
        left = Action("left", x=-100, y=22)
        right = Action("right", x=0, y=0)
        self.start((left, Action("wait", wait_ms=5), KEY, right), repeat_count=3)
        self.player.join(2)
        ordered = [left, KEY, right] * 3
        self.assertEqual([args[0] for args, _ in self.backend.perform.call_args_list], ordered)
        self.assertEqual(self.player.snapshot().cycles, 3)
        self.assertEqual(self.player.snapshot().status, Status.STOPPED)
        self.assertFalse(self.player.is_active())

    def test_delays_after_action_and_between_cycles(self):
        times = []

        def perform(action, _target, _allowed, _wait):
            times.append((action.key, monotonic()))
            return True

        self.backend.perform.side_effect = perform
        self.start(
            (replace(KEY, after_ms=30), Action("wait", wait_ms=25, after_ms=25), Action("key", key="b")),
            cycle_ms=70, repeat_count=2,
        )
        self.player.join(2)
        self.assertEqual([key for key, _ in times], ["a", "b", "a", "b"])
        for index, milliseconds in enumerate((80, 70, 80)):
            self.assertGreaterEqual(times[index + 1][1] - times[index][1], milliseconds / 1000 - 0.003)

    def test_finite_run_does_not_wait_after_final_cycle(self):
        self.start(cycle_ms=60_000)
        self.player.join(0.5)
        self.assertFalse(self.player.is_active())
        self.assertEqual(self.player.snapshot().cycles, 1)

    def test_emergency_stop_interrupts_all_waits(self):
        waits = (
            ((Action("wait", wait_ms=60_000), KEY), 0, 0, 0),
            ((replace(KEY, after_ms=60_000), KEY), 0, 1, 0),
            ((KEY,), 60_000, 1, 1),
        )
        for actions, cycle_ms, calls, cycles in waits:
            with self.subTest(actions=actions, cycle_ms=cycle_ms):
                self.backend.perform.reset_mock()
                self.start(actions, cycle_ms=cycle_ms, repeat_count=None)
                self.wait_for(lambda: (
                    self.player.snapshot().status is Status.RUNNING
                    and self.backend.perform.call_count == calls
                    and self.player.snapshot().cycles == cycles
                ))
                self.player.stop()
                self.player.join(0.5)
                self.assertFalse(self.player.is_active())
                self.assertEqual(self.backend.perform.call_count, calls)

    def test_pause_freezes_delay_and_resumes_same_cycle(self):
        self.start((replace(KEY, after_ms=140), KEY))
        self.wait_for(lambda: self.backend.perform.call_count == 1)
        self.player.pause()
        self.wait_status(Status.PAUSED)
        paused_seconds = self.player.snapshot().seconds
        sleep(0.18)
        self.assertEqual(self.player.snapshot().seconds, paused_seconds)
        self.assertEqual(self.backend.perform.call_count, 1)
        self.player.toggle_pause()
        self.player.join(1)
        self.assertEqual(self.backend.perform.call_count, 2)
        self.assertEqual(self.player.snapshot().cycles, 1)

    def test_waits_until_target_is_foreground(self):
        self.backend.window_state.return_value = WindowState.AWAY
        self.start()
        self.wait_for(lambda: self.backend.window_state.called and self.player.snapshot().status is Status.WAITING)
        self.backend.perform.assert_not_called()
        self.backend.window_state.return_value = WindowState.ACTIVE
        self.player.join(1)
        self.backend.perform.assert_called_once()
        self.assertEqual(self.player.snapshot().cycles, 1)

    def test_rechecks_focus_between_actions(self):
        def switch_window(_action, _target, _allowed, _wait):
            if self.backend.perform.call_count == 1:
                self.backend.window_state.return_value = WindowState.AWAY
            return True

        self.backend.perform.side_effect = switch_window
        self.start((KEY, KEY))
        self.wait_for(lambda: (
            self.backend.perform.call_count == 1 and self.player.snapshot().status is Status.WAITING
        ))
        self.backend.perform.assert_called_once()
        self.assertEqual(self.player.snapshot().cycles, 0)
        self.backend.window_state.return_value = WindowState.ACTIVE
        self.player.join(1)
        self.assertEqual(self.backend.perform.call_count, 2)
        self.assertEqual(self.player.snapshot().cycles, 1)

    def test_focus_race_retries_same_action(self):
        self.backend.perform.side_effect = [False, True]
        self.start()
        self.player.join(1)
        self.assertEqual(self.backend.perform.call_count, 2)
        self.assertEqual(self.backend.window_state.call_args_list, [call(TARGET)] * 3)

    def test_closed_window_stops_even_when_manually_paused(self):
        self.start((KEY,), cycle_ms=60_000, repeat_count=None)
        self.wait_for(lambda: self.player.snapshot().cycles == 1)
        self.player.pause()
        self.wait_status(Status.PAUSED)
        self.backend.window_state.return_value = WindowState.CLOSED
        self.player.join(1)
        result = self.player.snapshot()
        self.assertEqual(result.status, Status.STOPPED)
        self.assertIn("закрыто", result.detail)
        self.backend.perform.assert_called_once()

    def test_worker_error_does_not_continue(self):
        self.backend.perform.side_effect = OSError("Ошибка ввода")
        self.start((KEY, KEY))
        self.player.join(1)
        self.assertEqual(self.player.snapshot().status, Status.ERROR)
        self.assertEqual(self.player.snapshot().detail, "Ошибка ввода")
        self.backend.perform.assert_called_once()

    def test_rejects_duplicate_start_and_stale_start_command(self):
        self.assertFalse(self.player.start(Settings((KEY,)), TARGET, permitted=lambda: False))
        self.backend.perform.assert_not_called()
        self.start((KEY,), cycle_ms=60_000, repeat_count=None)
        self.assertFalse(self.player.start(Settings((KEY,)), TARGET))

    def test_stop_flag_visible_before_input(self):
        entered = Event()
        release = Event()

        def guarded(action, target, allowed, wait):
            entered.set()
            release.wait(1)
            return allowed()

        self.backend.perform.side_effect = guarded
        self.start()
        try:
            self.assertTrue(entered.wait(1))
            self.player.stop()
        finally:
            release.set()
        self.player.join(1)
        self.assertEqual(self.player.snapshot().cycles, 0)

    def test_empty_sequence_rejected(self):
        with self.assertRaises(ValueError):
            self.player.start(Settings(), TARGET)
