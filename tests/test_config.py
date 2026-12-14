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
            actions=(Action("left", 25, -250, 400), Action("right", 50, 0, -180),
                     Action("key", 100, key="Я"), Action("wait", wait_ms=200)),
            cycle_ms=300,
            repeat_count=8,
            target=Target(123, "Тестовое окно", 42, 101, r"C:\App\test.exe", 1000),
        )
        save_settings(self.path, settings)
        self.assertEqual(load_settings(self.path), settings)
        self.assertEqual(json.loads(self.path.read_text(encoding="utf-8"))["hotkeys"], HOTKEYS)
        save_settings(self.path, Settings())
        self.assertEqual(load_settings(self.path), Settings())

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
