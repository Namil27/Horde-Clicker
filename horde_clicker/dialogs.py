import tkinter as tk
from tkinter import ttk

from .config import ACTION_NAMES, DEFAULT_HOLD_MS, DEFAULT_MOVE_DELAY_MS, HOTKEYS, SPECIAL_KEYS, Action


BACKGROUND = "#171b22"


class ActionEditor(tk.Toplevel):
    def __init__(self, parent, action, on_save, on_close):
        super().__init__(parent)
        self.title("Редактирование действия" if action else "Добавление действия")
        self.transient(parent)
        self.configure(background=BACKGROUND)
        self.resizable(False, False)
        self.protocol("WM_DELETE_WINDOW", on_close)
        self.bind("<Escape>", lambda _event: on_close())
        self.on_save = on_save
        self.capturing = False

        self.kind = tk.StringVar(value=ACTION_NAMES[action.kind if action else "left"])
        self.x = tk.StringVar(value=str(action.x) if action and action.kind in ("left", "right") else "")
        self.y = tk.StringVar(value=str(action.y) if action and action.kind in ("left", "right") else "")
        self.key = tk.StringVar(value=action.key if action else "")
        self.wait = tk.StringVar(value=str(action.wait_ms) if action and action.kind == "wait" else "")
        self.after = tk.StringVar(value=str(action.after_ms) if action else "0")
        self.move_delay = tk.StringVar(value=str(action.move_delay_ms if action else DEFAULT_MOVE_DELAY_MS))
        self.hold = tk.StringVar(value=str(action.hold_ms if action else DEFAULT_HOLD_MS))
        self.note = tk.StringVar()

        form = ttk.Frame(self, padding=16)
        form.grid(sticky="nsew")
        form.columnconfigure(1, weight=1)
        ttk.Label(form, text="Тип действия").grid(row=0, column=0, sticky="w")
        types = ttk.Combobox(
            form, textvariable=self.kind, values=tuple(ACTION_NAMES.values()), state="readonly", width=23
        )
        types.grid(row=0, column=1, sticky="ew", padx=(12, 0), pady=4)
        types.bind("<<ComboboxSelected>>", self._show_fields)

        self.fields = ttk.Frame(form)
        self.fields.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(6, 0))
        self.fields.columnconfigure(1, weight=1)
        self.coordinates = ttk.Frame(self.fields)
        self.coordinates.columnconfigure(1, weight=1)
        self._entry(self.coordinates, 0, "X", self.x)
        self._entry(self.coordinates, 1, "Y", self.y)
        ttk.Button(self.coordinates, text="Захватить координаты", command=self._arm_capture).grid(
            row=2, column=0, columnspan=2, sticky="ew", pady=4
        )
        self._entry(self.coordinates, 3, "После перемещения курсора, мс", self.move_delay)
        self._entry(self.coordinates, 4, "Удержание кнопки, мс", self.hold)
        self.keyboard = ttk.Frame(self.fields)
        self.keyboard.columnconfigure(1, weight=1)
        ttk.Label(self.keyboard, text="Клавиша").grid(row=0, column=0, sticky="w")
        ttk.Combobox(self.keyboard, textvariable=self.key, values=SPECIAL_KEYS).grid(
            row=0, column=1, sticky="ew", padx=(12, 0), pady=4
        )
        self._entry(self.keyboard, 1, "Удержание клавиши, мс", self.hold)
        self.waiting = ttk.Frame(self.fields)
        self.waiting.columnconfigure(1, weight=1)
        self._entry(self.waiting, 0, "Ожидание, мс", self.wait)

        self._entry(form, 2, "Задержка после действия, мс", self.after)
        ttk.Label(form, textvariable=self.note, wraplength=355).grid(
            row=3, column=0, columnspan=2, sticky="w", pady=6
        )
        buttons = ttk.Frame(form)
        buttons.grid(row=4, column=0, columnspan=2, sticky="e")
        ttk.Button(buttons, text="Отмена", command=on_close).pack(side="left", padx=(0, 6))
        ttk.Button(buttons, text="Сохранить", command=self._save).pack(side="left")
        self._show_fields()
        types.focus_set()

    @staticmethod
    def _entry(parent, row, label, variable):
        ttk.Label(parent, text=label).grid(row=row, column=0, sticky="w")
        ttk.Entry(parent, textvariable=variable).grid(
            row=row, column=1, sticky="ew", padx=(12, 0), pady=4
        )

    def _kind(self):
        return next(key for key, name in ACTION_NAMES.items() if name == self.kind.get())

    def _show_fields(self, _event=None):
        self.capturing = False
        for frame in (self.coordinates, self.keyboard, self.waiting):
            frame.grid_remove()
        kind = self._kind()
        frame = {"key": self.keyboard, "wait": self.waiting}.get(kind, self.coordinates)
        frame.grid(row=0, column=0, columnspan=2, sticky="ew")
        self.note.set("Введите один символ или выберите клавишу." if kind == "key" else "")

    def _arm_capture(self):
        self.capturing = True
        self.note.set(f"Наведите курсор на нужную точку и нажмите {HOTKEYS['capture']}.")

    def capture(self, position):
        if not self.capturing:
            return
        if isinstance(position, Exception):
            self.note.set(str(position))
            return
        self.capturing = False
        self.x.set(str(position[0]))
        self.y.set(str(position[1]))
        self.note.set("Координаты захвачены. Сохраните действие.")

    def _save(self):
        kind = self._kind()
        values = {}
        if kind in ("left", "right"):
            values = {
                "x": self.x.get(), "y": self.y.get(),
                "move_delay_ms": self.move_delay.get(), "hold_ms": self.hold.get(),
            }
        elif kind == "key":
            values = {"key": self.key.get(), "hold_ms": self.hold.get()}
        elif kind == "wait":
            values = {"wait_ms": self.wait.get()}
        try:
            action = Action(kind, self.after.get(), **values)
        except ValueError as exc:
            self.note.set(str(exc))
            return
        self.on_save(action)


class TestWindow(tk.Toplevel):
    def __init__(self, parent):
        super().__init__(parent)
        self.title("Horde Clicker — тестовое окно")
        self.configure(background=BACKGROUND)
        self.minsize(390, 240)
        self._left = self._right = 0
        self._counts = tk.StringVar(value="ЛКМ 0   |   ПКМ 0")
        self._last_key = tk.StringVar(value="Последняя клавиша —")
        frame = ttk.Frame(self, padding=16)
        frame.pack(fill="both", expand=True)
        surface = ttk.Label(frame, text="Область для кликов ЛКМ и ПКМ", style="Test.TLabel", anchor="center")
        surface.pack(fill="both", expand=True)
        surface.bind("<Button-1>", self._click)
        surface.bind("<Button-3>", self._click)
        ttk.Label(frame, textvariable=self._counts).pack(anchor="w", pady=(6, 12))
        ttk.Label(frame, text="Поле для проверки клавиатуры").pack(anchor="w")
        entry = ttk.Entry(frame)
        entry.pack(fill="x", pady=4)
        self.bind("<KeyPress>", self._record_key, add="+")
        ttk.Label(frame, textvariable=self._last_key).pack(anchor="w")
        self._entry_field = entry
        entry.focus_set()

    def _click(self, event):
        if event.num == 1:
            self._left += 1
        else:
            self._right += 1
        self._counts.set(f"ЛКМ {self._left}   |   ПКМ {self._right}")
        self._entry_field.focus_set()

    def _record_key(self, event):
        if event.keysym.upper() not in HOTKEYS.values():
            self._last_key.set(f"Последняя клавиша — {event.keysym}")
