"""Single-worker playback, independent of Tk and Windows."""

from dataclasses import dataclass
from enum import Enum
from functools import partial
from threading import Event, Lock, Thread
from time import monotonic
from typing import Callable, Protocol

from .config import Action, Settings, Target


class Status(Enum):
    STOPPED = "Остановлено"
    RUNNING = "Выполняется"
    PAUSED = "Пауза"
    WAITING = "Ожидание целевого окна"
    ERROR = "Ошибка"


class WindowState(Enum):
    CLOSED = "closed"
    AWAY = "away"
    ACTIVE = "active"


class Backend(Protocol):
    def window_state(self, target: Target) -> WindowState: ...

    def perform(
        self, action: Action, target: Target, allowed: Callable[[], bool], wait: Callable[[int], bool],
    ) -> bool: ...


@dataclass(frozen=True)
class Snapshot:
    status: Status
    cycles: int
    seconds: float
    detail: str


class Playback:
    POLL_SECONDS = 0.025

    def __init__(self, backend: Backend):
        self.backend = backend
        self._lock = Lock()
        self._stop = Event()
        self._pause = Event()
        self._thread = None
        self._status = Status.STOPPED
        self._cycles = 0
        self._elapsed = 0.0
        self._active_since = None
        self._detail = ""

    def start(self, settings: Settings, target: Target, permitted=lambda: True):
        if not settings.actions:
            raise ValueError("Добавьте хотя бы одно действие.")
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return False
            self._stop = Event()
            if not permitted():
                return False
            self._pause.clear()
            self._cycles = 0
            self._elapsed = 0.0
            self._detail = ""
            self._status = Status.WAITING
            self._thread = Thread(target=self._run, args=(settings, target), daemon=True)
            self._thread.start()
        return True

    def is_active(self):
        with self._lock:
            return self._thread is not None and self._thread.is_alive()

    def pause(self):
        self._pause.set()

    def resume(self):
        self._pause.clear()

    def toggle_pause(self):
        if self._pause.is_set():
            self.resume()
        else:
            self.pause()

    def stop(self):
        self._stop.set()

    def join(self, timeout=None):
        with self._lock:
            thread = self._thread
        if thread is not None:
            thread.join(timeout)

    def snapshot(self):
        with self._lock:
            return Snapshot(self._status, self._cycles, self._elapsed_now(), self._detail)

    def _elapsed_now(self):
        if self._active_since is None:
            return self._elapsed
        return self._elapsed + monotonic() - self._active_since

    def _set_status(self, status, detail=""):
        with self._lock:
            if status is not self._status:
                self._elapsed = self._elapsed_now()
                self._active_since = monotonic() if status is Status.RUNNING else None
                self._status = status
            self._detail = detail

    def _can_send(self):
        return not (self._stop.is_set() or self._pause.is_set())

    def _gate(self, target):
        while not self._stop.is_set():
            window = self.backend.window_state(target)
            if window is WindowState.CLOSED:
                raise TargetClosed
            if self._pause.is_set():
                self._set_status(Status.PAUSED)
            elif window is WindowState.AWAY:
                self._set_status(Status.WAITING)
            else:
                self._set_status(Status.RUNNING)
                return not self._stop.is_set()
            self._stop.wait(self.POLL_SECONDS)
        return False

    def _delay(self, milliseconds, target):
        if not milliseconds:
            return not self._stop.is_set()
        deadline = self.snapshot().seconds + milliseconds / 1000
        while self._gate(target):
            remaining = deadline - self.snapshot().seconds
            if remaining <= 0:
                return True
            self._stop.wait(min(remaining, self.POLL_SECONDS))
        return False

    def _input_wait(self, target, milliseconds):
        """Interrupt preparation or holding on pause, stop or loss of focus."""
        deadline = monotonic() + milliseconds / 1000
        while self._can_send():
            window = self.backend.window_state(target)
            if window is WindowState.CLOSED:
                raise TargetClosed
            if window is WindowState.AWAY:
                return False
            remaining = deadline - monotonic()
            if remaining <= 0:
                return self._can_send()
            self._stop.wait(min(remaining, self.POLL_SECONDS))
        return False

    def _action(self, action, target):
        wait = partial(self._input_wait, target)
        while self._gate(target):
            if action.kind == "wait":
                return self._delay(action.wait_ms, target)
            if self.backend.perform(action, target, self._can_send, wait):
                return self._gate(target)
        return False

    def _run(self, settings, target):
        status, detail = Status.STOPPED, ""
        try:
            while not self._stop.is_set():
                for action in settings.actions:
                    if not self._action(action, target) or not self._delay(action.after_ms, target):
                        return
                with self._lock:
                    self._cycles += 1
                    complete = self._cycles == settings.repeat_count
                if complete or not self._delay(settings.cycle_ms, target):
                    return
                if not settings.cycle_ms:
                    self._stop.wait(0.001)
        except TargetClosed:
            detail = "Целевое окно закрыто. Выберите окно заново."
        except Exception as exc:
            status, detail = Status.ERROR, str(exc) or type(exc).__name__
        finally:
            self._set_status(status, detail)


class TargetClosed(Exception):
    pass
