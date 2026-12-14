from threading import Event
from time import monotonic
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, call

from horde_clicker.config import Action, Settings, Target
from horde_clicker.engine import Playback, Status, WindowState
from horde_clicker.windows import GlobalHotkeys, WindowsBackend


TARGET = Target(100, "Тестовое окно", 200, 300, "test.exe", 400)


class WindowsAdapterTests(unittest.TestCase):
    def setUp(self):
        self.backend = WindowsBackend.__new__(WindowsBackend)
        self.backend.foreground = Mock(return_value=TARGET.hwnd)
        self.backend._is_window = Mock(return_value=True)
        self.backend._identity = Mock(return_value=(TARGET.pid, TARGET.thread_id))
        self.backend._process_info = Mock(return_value=(TARGET.process, TARGET.created))
        self.backend._set_cursor = Mock(return_value=True)
        self.backend.cursor = Mock(return_value=(-30, 45))
        self.backend._window_at = Mock(return_value=TARGET.hwnd)
        self.backend._get_ancestor = Mock(side_effect=lambda hwnd, _flag: hwnd)
        self.backend._mouse = Mock()
        self.backend._buttons = {"left": "L", "right": "R"}
        self.backend.keyboard = SimpleNamespace(Key=SimpleNamespace(enter="KEY_ENTER"))
        self.backend._keyboard = Mock()
        self.allowed = Mock(return_value=True)
        self.wait = Mock(return_value=True)
        self.playback = Playback(self.backend)
        self.addCleanup(self.stop_playback)

    def stop_playback(self):
        self.playback.stop()
        self.playback.join(1)
        self.assertFalse(self.playback.is_active())

    def test_window_identity_and_focus(self):
        self.assertIs(self.backend.window_state(TARGET), WindowState.ACTIVE)
        self.backend.foreground.return_value = 101
        self.assertIs(self.backend.window_state(TARGET), WindowState.AWAY)
        self.backend._process_info.return_value = ("other.exe", 401)
        self.assertIs(self.backend.window_state(TARGET), WindowState.CLOSED)
        self.backend._process_info.return_value = (TARGET.process, TARGET.created)
        self.backend._identity.return_value = (201, 301)
        self.assertIs(self.backend.window_state(TARGET), WindowState.CLOSED)
        self.backend._is_window.return_value = False
        self.assertIs(self.backend.window_state(TARGET), WindowState.CLOSED)

    def test_click_at_physical_negative_coordinates(self):
        timeline = Mock()
        timeline.attach_mock(self.backend._set_cursor, "move")
        timeline.attach_mock(self.wait, "wait")
        timeline.attach_mock(self.backend._mouse, "mouse")
        click = Action("right", x=-30, y=45, move_delay_ms=75, hold_ms=220)
        self.assertTrue(self.backend.perform(click, TARGET, self.allowed, self.wait))
        self.assertEqual(timeline.mock_calls, [
            call.move(-30, 45), call.wait(75), call.mouse.press("R"),
            call.wait(220), call.mouse.release("R"),
        ])
        self.assertEqual(self.backend._window_at.call_count, 2)

    def test_click_outside_target_rejected_before_moving(self):
        self.backend._window_at.return_value = 999
        with self.assertRaisesRegex(ValueError, "вне видимой области"):
            self.backend.perform(Action("left"), TARGET, self.allowed, self.wait)
        self.backend._set_cursor.assert_not_called()
        self.backend._mouse.press.assert_not_called()

    def test_focus_change_after_moving_prevents_click(self):
        self.backend.foreground.side_effect = [TARGET.hwnd, TARGET.hwnd, 999]
        self.assertFalse(self.backend.perform(Action("left", x=-30, y=45), TARGET, self.allowed, self.wait))
        self.backend._set_cursor.assert_called_once()
        self.wait.assert_called_once_with(100)
        self.backend._mouse.press.assert_not_called()

    def test_interruption_after_move_sends_no_button_events(self):
        self.wait.return_value = False
        self.assertFalse(self.backend.perform(Action("left", x=-30, y=45), TARGET, self.allowed, self.wait))
        self.backend._set_cursor.assert_called_once()
        self.assertEqual(self.backend._mouse.mock_calls, [])

    def test_point_revalidated_after_pre_click_delay(self):
        self.backend._window_at.side_effect = [TARGET.hwnd, 999]
        with self.assertRaisesRegex(ValueError, "перекрыта"):
            self.backend.perform(Action("left", x=-30, y=45), TARGET, self.allowed, self.wait)
        self.backend._mouse.press.assert_not_called()

    def test_stop_between_checks_prevents_key(self):
        self.allowed.side_effect = [True, False]
        self.assertFalse(self.backend.perform(Action("key", key="enter"), TARGET, self.allowed, self.wait))
        self.backend._keyboard.press.assert_not_called()

    def test_named_and_character_keys(self):
        for key in ("enter", "Я"):
            self.assertTrue(self.backend.perform(Action("key", key=key), TARGET, self.allowed, self.wait))
        self.assertEqual(self.backend._keyboard.mock_calls, [
            call.press("KEY_ENTER"), call.release("KEY_ENTER"), call.press("Я"), call.release("Я"),
        ])
        self.assertEqual(self.wait.call_args_list, [call(100), call(100)])

    def test_release_when_press_or_hold_raises(self):
        self.wait.side_effect = OSError("hold failed")
        with self.assertRaisesRegex(OSError, "hold failed"):
            self.backend.perform(Action("key", key="enter"), TARGET, self.allowed, self.wait)
        self.backend._keyboard.release.assert_called_once_with("KEY_ENTER")
        self.backend._keyboard.reset_mock()
        self.backend._keyboard.press.side_effect = OSError("press failed")
        with self.assertRaisesRegex(OSError, "press failed"):
            self.backend.perform(Action("key", key="enter"), TARGET, self.allowed, self.wait)
        self.backend._keyboard.release.assert_called_once_with("KEY_ENTER")

    def test_worker_applies_move_delay_hold_and_post_action_delay(self):
        times = []

        def mark():
            times.append(monotonic())
            return True

        self.backend._set_cursor.side_effect = lambda _x, _y: mark()
        self.backend._mouse.press.side_effect = lambda _button: mark()
        self.backend._mouse.release.side_effect = lambda _button: mark()
        self.backend._keyboard.press.side_effect = lambda _key: mark()
        click = Action("left", x=-30, y=45, move_delay_ms=35, hold_ms=45, after_ms=30)
        key = Action("key", key="enter", hold_ms=0)
        self.playback.start(Settings((click, key), repeat_count=1), TARGET)
        self.playback.join(2)
        self.assertEqual(len(times), 4)
        for earlier, later, minimum in zip(times, times[1:], (0.035, 0.045, 0.030)):
            self.assertGreaterEqual(later - earlier, minimum - 0.001)
        self.assertEqual(self.playback.snapshot().cycles, 1)

    def test_f9_before_mouse_press(self):
        moved = Event()
        self.backend._set_cursor.side_effect = lambda _x, _y: moved.set() or True
        action = Action("left", x=-30, y=45, move_delay_ms=60_000)
        self.playback.start(Settings((action,), repeat_count=1), TARGET)
        self.assertTrue(moved.wait(1))
        self.send_f9()
        self.playback.join(1)
        self.assertFalse(self.playback.is_active())
        self.assertEqual(self.backend._mouse.mock_calls, [])

    def test_f9_releases_held_mouse_buttons_and_key(self):
        for kind, controller, control in (
            ("left", self.backend._mouse, "L"),
            ("right", self.backend._mouse, "R"),
            ("key", self.backend._keyboard, "KEY_ENTER"),
        ):
            with self.subTest(kind=kind):
                controller.reset_mock()
                pressed = Event()
                controller.press.side_effect = lambda _control: pressed.set()
                action = Action(kind, x=-30, y=45, key="enter", move_delay_ms=0, hold_ms=60_000)
                self.playback.start(Settings((action,), repeat_count=1), TARGET)
                self.assertTrue(pressed.wait(1))
                controller.release.assert_not_called()
                self.send_f9()
                self.playback.join(1)
                self.assertFalse(self.playback.is_active())
                self.assertEqual(controller.mock_calls, [call.press(control), call.release(control)])
                self.assertEqual(self.playback.snapshot().cycles, 0)

    def test_focus_loss_releases_and_does_not_repeat_the_key(self):
        keyboard = self.backend._keyboard
        released = Event()

        def lose_focus(_key):
            self.backend.foreground.return_value = 999

        keyboard.press.side_effect = lose_focus
        keyboard.release.side_effect = lambda _key: released.set()
        self.playback.start(Settings((Action("key", key="enter", hold_ms=60_000),), repeat_count=1), TARGET)
        self.assertTrue(released.wait(1))
        self.assertEqual(keyboard.mock_calls, [call.press("KEY_ENTER"), call.release("KEY_ENTER")])
        self.assertTrue(self.playback.is_active())
        self.backend.foreground.return_value = TARGET.hwnd
        self.playback.join(1)
        keyboard.press.assert_called_once()
        self.assertEqual(self.playback.snapshot().cycles, 1)

    def test_closed_target_releases_held_mouse_button(self):
        def close_window(_button):
            self.backend._is_window.return_value = False

        self.backend._mouse.press.side_effect = close_window
        action = Action("left", x=-30, y=45, move_delay_ms=0, hold_ms=60_000)
        self.playback.start(Settings((action,), repeat_count=1), TARGET)
        self.playback.join(1)
        self.backend._mouse.release.assert_called_once_with("L")
        self.assertEqual(self.playback.snapshot().status, Status.STOPPED)
        self.assertIn("закрыто", self.playback.snapshot().detail)

    def send_f9(self):
        hotkeys = GlobalHotkeys(Mock(), self.playback.stop)
        hotkeys._filter(0x100, SimpleNamespace(vkCode=0x78, flags=0))


class HotkeyTests(unittest.TestCase):
    def test_capture_target_and_immediate_stop(self):
        backend = Mock()
        backend.cursor.return_value = (-10, 20)
        backend.foreground.return_value = 40
        stop = Mock()
        keys = GlobalHotkeys(backend, stop)

        def send(key, message=0x100, flags=0):
            return keys._filter(message, SimpleNamespace(vkCode=0x6F + key, flags=flags))

        self.assertFalse(send(6))
        self.assertFalse(send(7))
        self.assertFalse(send(8))
        self.assertFalse(send(9, flags=0x10))
        stop.assert_not_called()
        self.assertFalse(send(9))
        stop.assert_called_once()
        send(9)
        stop.assert_called_once()
        self.assertEqual(keys.events.get_nowait(), ("capture", (-10, 20)))
        self.assertEqual(keys.events.get_nowait(), ("target", 40))
        self.assertEqual(keys.events.get_nowait(), ("toggle", 0))
        self.assertEqual(keys.events.get_nowait(), ("stop", 1))
        send(9, message=0x101)
        send(9)
        self.assertEqual(keys.events.get_nowait(), ("stop", 2))
