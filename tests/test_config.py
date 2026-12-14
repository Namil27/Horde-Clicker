import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from horde_clicker.config import Action, HOTKEYS, Settings, Target, load_settings, save_settings


class ConfigTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "nested" / "config.json"

    def test_defaults_when_missing(self):
        self.assertEqual(load_settings(self.path), Settings())
        self.assertEqual(load_settings(self.path).cycle_ms, 5000)

    def test_round_trip(self):
        settings = Settings(
            actions=(Action("left", 25, -250, 400, move_delay_ms=75, hold_ms=320),
                     Action("right", 50, 0, -180, move_delay_ms=0, hold_ms=0),
                     Action("key", 100, key="Я", hold_ms=115), Action("wait", wait_ms=200)),
            cycle_ms=300,
            repeat_count=8,
            target=Target(123, "Тестовое окно", 42, 101, r"C:\App\test.exe", 1000),
        )
        save_settings(self.path, settings)
        self.assertEqual(load_settings(self.path), settings)
        self.assertEqual(json.loads(self.path.read_text(encoding="utf-8"))["hotkeys"], HOTKEYS)
        save_settings(self.path, Settings())
        self.assertEqual(load_settings(self.path), Settings())

    def test_existing_config_gains_input_timing_defaults(self):
        self.path.parent.mkdir()
        config = {
            "version": 1,
            "actions": [
                {"kind": "right", "x": -75, "y": 61, "after_ms": 200},
                {"kind": "key", "key": "space", "after_ms": 40},
            ],
        }
        self.path.write_text(json.dumps(config), encoding="utf-8")
        mouse, keyboard = load_settings(self.path).actions
        self.assertEqual((mouse.x, mouse.y, mouse.after_ms), (-75, 61, 200))
        self.assertEqual((mouse.move_delay_ms, mouse.hold_ms, keyboard.hold_ms), (100, 100, 100))
        self.assertEqual((keyboard.key, keyboard.after_ms), ("space", 40))

    def test_atomic_save_preserves_previous_config_on_failure(self):
        original = Settings(cycle_ms=42)
        save_settings(self.path, original)
        with patch("horde_clicker.config.os.replace", side_effect=OSError("disk error")):
            with self.assertRaises(OSError):
                save_settings(self.path, Settings())
        self.assertEqual(load_settings(self.path), original)
        self.assertEqual(list(self.path.parent.iterdir()), [self.path])

    def test_invalid_config(self):
        self.path.parent.mkdir()
        for source in (
            "{", "[]", '{"version": 2}', '{"version": 1, "actions": {}}',
            '{"version": 1, "actions": [{}]}',
            '{"version": 1, "actions": [{"kind": "key", "key": "ctrl+a"}]}',
            '{"version": 1, "cycle_ms": true}', '{"version": 1, "repeat_count": 0}',
            '{"version": 1, "target": {"hwnd": 10}}',
        ):
            with self.subTest(source=source):
                self.path.write_text(source, encoding="utf-8")
                with self.assertRaises(ValueError):
                    load_settings(self.path)

    def test_validate_action_and_numeric_parameters(self):
        for kind, values in (
            ("other", {}), ("key", {"key": ""}), ("key", {"key": "🙂"}),
            ("left", {"x": ""}), ("left", {"y": 2.5}), ("right", {"x": 2**31}),
            ("wait", {"wait_ms": -1}), ("wait", {"after_ms": "x"}), ("key", {"after_ms": -1, "key": "a"}),
            ("left", {"move_delay_ms": -1}), ("right", {"hold_ms": "no"}),
            ("key", {"key": "a", "hold_ms": 2**31}),
        ):
            with self.subTest(kind=kind, values=values):
                with self.assertRaises(ValueError):
                    Action(kind, **values)
        self.assertEqual(Action("left", x="-100", y="-200").description(), "X -100, Y -200")
        self.assertEqual(Action("key", key=" PAGE_UP ").key, "page_up")
        with self.assertRaises(ValueError):
            Settings(cycle_ms=-1)
        with self.assertRaises(ValueError):
            Settings(repeat_count="0")
