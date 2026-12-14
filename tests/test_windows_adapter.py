from types import SimpleNamespace
import unittest
from unittest.mock import Mock

from horde_clicker.config import Action, Target
from horde_clicker.engine import WindowState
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
        click = Action("right", x=-30, y=45)
        self.assertTrue(self.backend.perform(click, TARGET, self.allowed))
        self.backend._set_cursor.assert_called_once_with(-30, 45)
        self.backend._mouse.click.assert_called_once_with("R")
        self.assertEqual(self.backend._window_at.call_count, 2)

    def test_click_outside_target_rejected_before_moving(self):
        self.backend._window_at.return_value = 999
        with self.assertRaisesRegex(ValueError, "вне видимой области"):
            self.backend.perform(Action("left"), TARGET, self.allowed)
        self.backend._set_cursor.assert_not_called()
        self.backend._mouse.click.assert_not_called()

    def test_focus_change_after_moving_prevents_click(self):
        self.backend.foreground.side_effect = [TARGET.hwnd, TARGET.hwnd, 999]
        self.assertFalse(self.backend.perform(Action("left", x=-30, y=45), TARGET, self.allowed))
        self.backend._set_cursor.assert_called_once()
        self.backend._mouse.click.assert_not_called()

    def test_stop_between_checks_prevents_key(self):
        self.allowed.side_effect = [True, False]
        self.assertFalse(self.backend.perform(Action("key", key="enter"), TARGET, self.allowed))
        self.backend._keyboard.tap.assert_not_called()

    def test_named_and_character_keys(self):
        for key in ("enter", "Я"):
            self.assertTrue(self.backend.perform(Action("key", key=key), TARGET, self.allowed))
        self.assertEqual([call.args for call in self.backend._keyboard.tap.call_args_list], [("KEY_ENTER",), ("Я",)])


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
