"""Validation and storage shared by the interface and the execution engine."""

from dataclasses import asdict, dataclass, fields
import json
import os
from pathlib import Path
import tempfile


ACTION_NAMES = {
    "left": "Нажатие ЛКМ",
    "right": "Нажатие ПКМ",
    "key": "Нажатие клавиши",
    "wait": "Ожидание",
}
HOTKEYS = {"capture": "F6", "target": "F7", "toggle": "F8", "stop": "F9"}
SPECIAL_KEYS = (
    "enter", "space", "tab", "esc", "backspace", "delete", "insert", "home",
    "end", "page_up", "page_down", "up", "down", "left", "right",
    *(f"f{number}" for number in range(1, 21)),
)
MAX_VALUE = 2_147_483_647
DEFAULT_MOVE_DELAY_MS = 100
DEFAULT_HOLD_MS = 100


def integer(value, label, minimum=0):
    try:
        if type(value) not in (int, str):
            raise ValueError
        result = int(value)
    except ValueError:
        raise ValueError(f"{label} — введите целое число.") from None
    if not minimum <= result <= MAX_VALUE:
        raise ValueError(f"{label} — допустимый диапазон от {minimum} до {MAX_VALUE}.")
    return result


@dataclass(frozen=True)
class Action:
    kind: str
    after_ms: int = 0
    x: int = 0
    y: int = 0
    key: str = ""
    wait_ms: int = 0
    move_delay_ms: int = DEFAULT_MOVE_DELAY_MS
    hold_ms: int = DEFAULT_HOLD_MS

    def __post_init__(self):
        if self.kind not in ACTION_NAMES:
            raise ValueError("Неизвестный тип действия.")
        object.__setattr__(self, "after_ms", integer(self.after_ms, "Задержка после действия, мс"))
        object.__setattr__(self, "move_delay_ms", integer(self.move_delay_ms, "Задержка перед нажатием, мс"))
        object.__setattr__(self, "hold_ms", integer(self.hold_ms, "Удержание, мс"))
        if self.kind in ("left", "right"):
            for name in ("x", "y"):
                value = integer(getattr(self, name), name.upper(), -MAX_VALUE - 1)
                object.__setattr__(self, name, value)
        elif self.kind == "wait":
            object.__setattr__(self, "wait_ms", integer(self.wait_ms, "Ожидание, мс"))
        else:
            if not isinstance(self.key, str):
                raise ValueError("Введите один символ или название клавиши.")
            key = self.key.strip()
            if key.lower() in SPECIAL_KEYS:
                key = key.lower()
            elif len(key) != 1 or not key.isprintable() or ord(key) > 0xFFFF:
                raise ValueError("Введите один символ или выберите клавишу из списка.")
            object.__setattr__(self, "key", key)

    def description(self):
        if self.kind in ("left", "right"):
            return f"X {self.x}, Y {self.y}"
        if self.kind == "wait":
            return f"{self.wait_ms} мс"
        return self.key


@dataclass(frozen=True)
class Target:
    hwnd: int
    title: str
    pid: int
    thread_id: int
    process: str
    created: int | None

    def __post_init__(self):
        for name in ("hwnd", "pid", "thread_id"):
            value = getattr(self, name)
            if type(value) is not int or value <= 0:
                raise ValueError("Некорректный идентификатор целевого окна.")
        if not isinstance(self.title, str) or not isinstance(self.process, str):
            raise ValueError("Некорректное описание целевого окна.")
        if self.created is not None and (type(self.created) is not int or self.created <= 0):
            raise ValueError("Некорректное время запуска процесса.")


@dataclass(frozen=True)
class Settings:
    actions: tuple[Action, ...] = ()
    cycle_ms: int = 5000
    repeat_count: int | None = None
    target: Target | None = None

    def __post_init__(self):
        object.__setattr__(self, "cycle_ms", integer(self.cycle_ms, "Задержка между циклами, мс"))
        if self.repeat_count is not None:
            count = integer(self.repeat_count, "Количество циклов", 1)
            object.__setattr__(self, "repeat_count", count)


def _record(cls, value):
    if not isinstance(value, dict):
        raise ValueError("Некорректная запись в файле настроек.")
    return cls(**{field.name: value[field.name] for field in fields(cls) if field.name in value})


def config_path():
    root = os.environ.get("APPDATA")
    if os.name == "nt":
        return (Path(root) if root else Path.home() / "AppData" / "Roaming") / "HordeClicker" / "config.json"
    return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "HordeClicker" / "config.json"


def load_settings(path):
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return Settings()
    if not isinstance(data, dict) or data.get("version") != 1:
        raise ValueError("Неподдерживаемый формат настроек.")
    actions = data.get("actions", [])
    if not isinstance(actions, list):
        raise ValueError("Некорректный список действий.")
    target = data.get("target")
    try:
        return Settings(
            actions=tuple(_record(Action, action) for action in actions),
            cycle_ms=data.get("cycle_ms", 5000),
            repeat_count=data.get("repeat_count"),
            target=_record(Target, target) if target is not None else None,
        )
    except TypeError as exc:
        raise ValueError("Не заполнены обязательные поля настроек.") from exc


def save_settings(path, settings):
    data = {"version": 1, **asdict(settings), "hotkeys": HOTKEYS}
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=path.parent, delete=False
        ) as file:
            temporary = Path(file.name)
            json.dump(data, file, ensure_ascii=False, indent=2)
            file.write("\n")
        os.replace(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
