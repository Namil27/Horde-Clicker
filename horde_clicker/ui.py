"""Tkinter interface. Only the Tk thread interacts with widgets."""

from dataclasses import replace
import ntpath
import os
from queue import Empty
import tkinter as tk
from tkinter import messagebox, ttk

from .config import ACTION_NAMES, HOTKEYS, Settings, integer, load_settings, save_settings
from .dialogs import BACKGROUND, ActionEditor, TestWindow
from .engine import Status, WindowState


INFINITE = "Бесконечно"
FINITE = "Заданное число раз"


class HordeClicker:
    def __init__(self, root, backend, playback, hotkeys, path):
        self.root = root
        self.backend = backend
        self.playback = playback
        self.hotkeys = hotkeys
        self.path = path
        self.target = None  # The saved HWND is never a live selection.
        self.selecting_target = False
        self.resetting = False
        self.closing = False
        self.editor = None
        self.test_window = None
        self.last_detail = ""
        self.notice = tk.StringVar()
        try:
            self.settings = load_settings(path)
        except (ValueError, OSError) as exc:
            self.settings = Settings()
            self.notice.set(f"Ошибка загрузки настроек. {exc}")

        root.title("Horde Clicker")
        root.minsize(690, 540)
        root.geometry("800x590")
        root.configure(background=BACKGROUND)
        root.protocol("WM_DELETE_WINDOW", self._close)
        self._style()

        self.cycle_ms = tk.StringVar()
        self.repeat = tk.StringVar()
        self.count = tk.StringVar()
        self.target_text = tk.StringVar()
        self.settings_error = tk.StringVar()
        self.status_text = tk.StringVar()
        self.metrics = tk.StringVar()
        self._build()
        self._show_settings()
        for variable in (self.cycle_ms, self.repeat, self.count):
            variable.trace_add("write", self._update_timing)
        hotkeys.start()
        self._poll()

    def _style(self):
        foreground, field, border, accent = "#ebeff6", "#242c38", "#3c485b", "#3966a0"
        style = ttk.Style(self.root)
        style.theme_use("clam")
        style.configure(".", background=BACKGROUND, foreground=foreground,
                        fieldbackground=field, bordercolor=border, insertcolor=foreground)
        style.configure("TLabelFrame", bordercolor=border, lightcolor=border, darkcolor=border)
        style.configure("TButton", background=field, padding=(9, 5), lightcolor=field, darkcolor=field)
        style.map("TButton", background=[("pressed", accent), ("active", border)],
                  foreground=[("disabled", "#8390a3")])
        style.configure("TEntry", lightcolor=field, darkcolor=field)
        style.configure("TCombobox", arrowcolor=foreground, lightcolor=field, darkcolor=field)
        style.map("TCombobox", fieldbackground=[("readonly", field)], selectbackground=[("readonly", field)])
        self.root.option_add("*TCombobox*Listbox.background", field)
        self.root.option_add("*TCombobox*Listbox.foreground", foreground)
        self.root.option_add("*TCombobox*Listbox.selectBackground", accent)
        style.configure("Treeview", background=field, rowheight=27, relief="flat")
        style.configure("Treeview.Heading", background=BACKGROUND, padding=(6, 5))
        style.map("Treeview", background=[("selected", accent)], foreground=[("selected", "#ffffff")])
        style.configure("Muted.TLabel", foreground="#b7c3d4")
        style.configure("Error.TLabel", foreground="#ffb5a7")
        style.configure("Status.TLabel", font=("TkDefaultFont", 11, "bold"))
        style.configure("Test.TLabel", background=field, padding=20)

    def _build(self):
        body = ttk.Frame(self.root, padding=14)
        body.pack(fill="both", expand=True)
        body.columnconfigure(0, weight=1)
        body.rowconfigure(0, weight=1)

        table = ttk.Frame(body)
        table.grid(row=0, column=0, sticky="nsew")
        table.rowconfigure(0, weight=1)
        table.columnconfigure(0, weight=1)
        self.tree = ttk.Treeview(table, columns=("type", "details", "delay"), show="headings", selectmode="browse")
        for column, title, size in (
            ("type", "Действие", 185), ("details", "Координаты / клавиша / ожидание", 270),
            ("delay", "Задержка после, мс", 150),
        ):
            self.tree.heading(column, text=title, anchor="w")
            self.tree.column(column, width=size, minwidth=size, stretch=column == "details")
        scroll = ttk.Scrollbar(table, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=scroll.set)
        self.tree.grid(sticky="nsew")
        scroll.grid(row=0, column=1, sticky="ns")
        self.tree.bind("<<TreeviewSelect>>", lambda _event: self._controls())
        self.tree.bind("<Double-1>", self._edit_row)

        toolbar = ttk.Frame(body)
        toolbar.grid(row=1, column=0, sticky="ew", pady=(8, 12))
        self.add = self._button(toolbar, "Добавить", lambda: self._open_editor())
        self.edit = self._button(toolbar, "Редактировать", self._edit)
        self.delete = self._button(toolbar, "Удалить", self._delete)
        self.up = self._button(toolbar, "Вверх", lambda: self._move(-1))
        self.down = self._button(toolbar, "Вниз", lambda: self._move(1))

        recording = ttk.LabelFrame(body, text="Повторение", padding=(9, 5))
        recording.grid(row=2, column=0, sticky="ew", pady=(0, 8))
        ttk.Label(recording, text="Между циклами, мс").pack(side="left")
        self.cycle_entry = ttk.Entry(recording, textvariable=self.cycle_ms, width=9)
        self.cycle_entry.pack(side="left", padx=(6, 14))
        self.repeat_combo = ttk.Combobox(
            recording, textvariable=self.repeat, values=(INFINITE, FINITE), state="readonly", width=20
        )
        self.repeat_combo.pack(side="left")
        ttk.Label(recording, text="Циклов").pack(side="left", padx=(12, 6))
        self.count_entry = ttk.Entry(recording, textvariable=self.count, width=7)
        self.count_entry.pack(side="left")
        ttk.Label(body, textvariable=self.settings_error, style="Error.TLabel").grid(row=3, column=0, sticky="w")

        target = ttk.LabelFrame(body, text="Целевое окно", padding=(9, 5))
        target.grid(row=4, column=0, sticky="ew", pady=(2, 8))
        target.columnconfigure(1, weight=1)
        self.choose = ttk.Button(target, text="Выбрать окно", command=self._arm_target)
        self.choose.grid(row=0, column=0, sticky="w", padx=(0, 10))
        self.target_label = ttk.Label(target, textvariable=self.target_text, wraplength=505)
        self.target_label.grid(row=0, column=1, sticky="w")

        runbar = ttk.Frame(body)
        runbar.grid(row=5, column=0, sticky="ew", pady=(0, 8))
        self.start_button = self._button(runbar, "Запуск", self._start)
        self.pause_button = self._button(runbar, "Пауза", self.playback.pause)
        self.stop_button = self._button(runbar, "Стоп", self.playback.stop)
        ttk.Button(runbar, text="Тестовое окно", command=self._open_test).pack(side="left", padx=(12, 5))
        self.reset = ttk.Button(runbar, text="Сбросить настройки", command=self._reset)
        self.reset.pack(side="right")

        footer = ttk.Frame(body)
        footer.grid(row=6, column=0, sticky="ew")
        footer.columnconfigure(0, weight=1)
        ttk.Label(footer, textvariable=self.status_text, style="Status.TLabel").grid(row=0, column=0, sticky="w")
        ttk.Label(footer, textvariable=self.metrics).grid(row=0, column=1, sticky="e")
        label = ttk.Label(footer, textvariable=self.notice, style="Muted.TLabel", wraplength=650)
        label.grid(row=1, column=0, columnspan=2, sticky="w", pady=(2, 3))
        keys = (
            f"{HOTKEYS['capture']} Координаты   ·   {HOTKEYS['target']} Выбор окна   ·   "
            f"{HOTKEYS['toggle']} Запуск / пауза   ·   {HOTKEYS['stop']} Стоп"
        )
        ttk.Label(footer, text=keys, style="Muted.TLabel").grid(row=2, column=0, columnspan=2, sticky="w")

    @staticmethod
    def _button(parent, title, command):
        button = ttk.Button(parent, text=title, command=command)
        button.pack(side="left", padx=(0, 5))
        return button

    def _show_settings(self):
        self.updating = True
        self.cycle_ms.set(str(self.settings.cycle_ms))
        self.repeat.set(INFINITE if self.settings.repeat_count is None else FINITE)
        self.count.set(str(self.settings.repeat_count or 1))
        self.settings_error.set("")
        self.updating = False
        self._draw()
        self._show_target()
        self._controls()

    def _draw(self, selected=None):
        self.tree.delete(*self.tree.get_children())
        for index, action in enumerate(self.settings.actions):
            self.tree.insert("", "end", iid=str(index), values=(
                ACTION_NAMES[action.kind], action.description(), action.after_ms,
            ))
        if selected is not None and 0 <= selected < len(self.settings.actions):
            iid = str(selected)
            self.tree.selection_set(iid)
            self.tree.focus(iid)
            self.tree.see(iid)
        self._controls()

    def _timing(self):
        cycle = integer(self.cycle_ms.get(), "Задержка между циклами, мс")
        count = integer(self.count.get(), "Количество циклов", 1) if self.repeat.get() == FINITE else None
        return cycle, count

    def _update_timing(self, *_):
        if self.updating:
            return
        try:
            cycle, count = self._timing()
        except ValueError as exc:
            self.settings_error.set(str(exc))
        else:
            self.settings_error.set("")
            if (cycle, count) != (self.settings.cycle_ms, self.settings.repeat_count):
                self.settings = replace(self.settings, cycle_ms=cycle, repeat_count=count)
                self._save()
        self._controls()

    def _save(self):
        try:
            save_settings(self.path, self.settings)
        except OSError as exc:
            self.notice.set(f"Ошибка сохранения настроек. {exc}")
            return False
        return True

    def _selected(self):
        selected = self.tree.selection()
        return int(selected[0]) if selected else None

    def _editable(self):
        return not (self.editor or self.resetting or self.playback.is_active())

    @staticmethod
    def _enabled(widget, enabled):
        widget.state(("!disabled",) if enabled else ("disabled",))

    def _controls(self):
        active = self.playback.is_active()
        editable = self._editable()
        selected = self._selected()
        self._enabled(self.add, editable)
        for button in (self.edit, self.delete):
            self._enabled(button, editable and selected is not None)
        self._enabled(self.up, editable and selected is not None and selected > 0)
        self._enabled(self.down, editable and selected is not None and selected < len(self.settings.actions) - 1)
        for widget in (self.cycle_entry, self.repeat_combo, self.reset, self.choose):
            self._enabled(widget, editable)
        self._enabled(self.count_entry, editable and self.repeat.get() == FINITE)
        self._enabled(self.start_button, active or (editable and not self.selecting_target))
        self._enabled(self.pause_button, active)
        self._enabled(self.stop_button, active)

    def _open_editor(self, index=None):
        if not self._editable():
            return
        if self.selecting_target:
            self._arm_target()
        action = self.settings.actions[index] if index is not None else None
        self.editor = ActionEditor(
            self.root, action, lambda result: self._save_action(index, result), self._close_editor
        )
        self._controls()

    def _edit(self):
        index = self._selected()
        if index is not None:
            self._open_editor(index)

    def _edit_row(self, event):
        row = self.tree.identify_row(event.y)
        if row:
            self._open_editor(int(row))

    def _close_editor(self):
        if self.editor is not None:
            self.editor.destroy()
            self.editor = None
        self._controls()

    def _save_action(self, index, action):
        actions = list(self.settings.actions)
        if index is None:
            index = len(actions)
            actions.append(action)
        else:
            actions[index] = action
        self._close_editor()
        self._save_actions(actions, index)

    def _delete(self):
        index = self._selected()
        if index is not None and self._editable():
            actions = list(self.settings.actions)
            del actions[index]
            self._save_actions(actions, min(index, len(actions) - 1))

    def _move(self, offset):
        index = self._selected()
        if index is None or not self._editable():
            return
        other = index + offset
        actions = list(self.settings.actions)
        if 0 <= other < len(actions):
            actions[index], actions[other] = actions[other], actions[index]
            self._save_actions(actions, other)

    def _save_actions(self, actions, selected):
        self.settings = replace(self.settings, actions=tuple(actions))
        self.notice.set("")
        self._save()
        self._draw(selected)

    def _show_target(self):
        target = self.target or self.settings.target
        if self.selecting_target:
            self.target_text.set(f"Переключитесь в нужное окно и нажмите {HOTKEYS['target']}.")
        elif target:
            name = ntpath.basename(target.process)
            process = f"{name}, PID {target.pid}" if name else f"PID {target.pid}"
            tag = "" if self.target else "Последнее окно. Выберите заново. "
            title = target.title if len(target.title) <= 150 else target.title[:147] + "…"
            self.target_text.set(f"{tag}{title} ({process})")
        else:
            self.target_text.set("Окно не выбрано.")
        self.choose.configure(text="Отменить выбор" if self.selecting_target else "Выбрать окно")

    def _arm_target(self):
        if self._editable():
            self.selecting_target = not self.selecting_target
            self.notice.set("")
            self._show_target()
            self._controls()

    def _pick_target(self, hwnd):
        if not self.selecting_target:
            return
        try:
            target = self.backend.describe(hwnd)
            if target.pid == os.getpid():
                test = self.test_window
                if test is None or not test.winfo_exists() or self.backend.root_window(test.winfo_id()) != target.hwnd:
                    raise ValueError("Выберите другое приложение или тестовое окно Horde Clicker.")
            if self.backend.window_state(target) is WindowState.CLOSED:
                raise ValueError("Окно уже закрыто. Повторите выбор.")
        except (OSError, ValueError) as exc:
            self.notice.set(str(exc))
            return
        self.target = target
        self.selecting_target = False
        self.settings = replace(self.settings, target=target)
        self.notice.set("")
        self._save()
        self._show_target()
        self._controls()

    def _start(self, epoch=None):
        from_hotkey = epoch is not None
        if not from_hotkey:
            epoch = self.hotkeys.stop_epoch
        if epoch != self.hotkeys.stop_epoch:
            return
        if self.playback.is_active():
            if from_hotkey:
                self.playback.toggle_pause()
            else:
                self.playback.resume()
            return
        if not self._editable() or self.selecting_target:
            return
        try:
            if not self.hotkeys.is_alive():
                raise ValueError("Глобальные клавиши недоступны. Перезапустите Horde Clicker.")
            if self.target is None:
                raise ValueError("Выберите целевое окно.")
            if self.backend.window_state(self.target) is WindowState.CLOSED:
                self.target = None
                self._show_target()
                raise ValueError("Целевое окно закрыто. Выберите окно заново.")
            cycle, count = self._timing()
            settings = replace(self.settings, cycle_ms=cycle, repeat_count=count)
            if self.playback.start(settings, self.target, lambda: epoch == self.hotkeys.stop_epoch):
                self.notice.set("")
                self.last_detail = ""
        except (OSError, ValueError) as exc:
            self.notice.set(str(exc))
        self._controls()

    def _open_test(self):
        if self.test_window is not None and self.test_window.winfo_exists():
            self.test_window.deiconify()
            self.test_window.lift()
            return
        self.test_window = TestWindow(self.root)

    def _reset(self):
        if not self._editable():
            return
        self.resetting = True
        confirmed = messagebox.askyesno(
            "Сброс настроек", "Удалить текущую последовательность и вернуть настройки по умолчанию?",
            parent=self.root,
        )
        self.resetting = False
        if confirmed and not self.closing:
            self.target = None
            self.selecting_target = False
            self.settings = Settings()
            self.notice.set("")
            self._save()
            self._show_settings()

    def _poll(self):
        if self.closing:
            return
        while not self.closing:
            try:
                command, payload = self.hotkeys.events.get_nowait()
            except Empty:
                break
            if command == "capture" and self.editor:
                self.editor.capture(payload)
            elif command == "target":
                self._pick_target(payload)
            elif command == "toggle":
                self._start(payload)
        hotkeys_alive = self.hotkeys.is_alive()
        if not hotkeys_alive:
            self.playback.stop()
            self.notice.set("Глобальные клавиши недоступны. Перезапустите Horde Clicker.")
        state = self.playback.snapshot()
        elapsed = int(state.seconds)
        hours, remainder = divmod(elapsed, 3600)
        minutes, seconds = divmod(remainder, 60)
        self.metrics.set(f"Циклов {state.cycles}   |   Время {hours:02}:{minutes:02}:{seconds:02}")
        if state.detail and state.detail != self.last_detail and hotkeys_alive:
            self.notice.set(state.detail)
        self.last_detail = state.detail
        self.status_text.set(state.status.value if hotkeys_alive else Status.ERROR.value)
        self._controls()
        self.poll_id = self.root.after(40, self._poll)

    def _close(self):
        self.closing = True
        self.playback.stop()
        self.root.after_cancel(self.poll_id)
        try:
            self.hotkeys.close()
        finally:
            self.playback.join()
            self.root.destroy()
