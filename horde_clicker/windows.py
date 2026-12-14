"""Win32 window identity, physical coordinates and pynput input."""

import ctypes
from ctypes import wintypes as wt
from queue import SimpleQueue

from .config import HOTKEYS, Target
from .engine import WindowState


def _function(dll, name, result, *args):
    function = getattr(dll, name)
    function.restype = result
    function.argtypes = args
    return function


class WindowsBackend:
    def __init__(self):
        user = ctypes.WinDLL("user32", use_last_error=True)
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        self._enable_dpi_awareness(user)
        self.foreground = _function(user, "GetForegroundWindow", wt.HWND)
        self._is_window = _function(user, "IsWindow", wt.BOOL, wt.HWND)
        self._window_ids = _function(
            user, "GetWindowThreadProcessId", wt.DWORD, wt.HWND, ctypes.POINTER(wt.DWORD)
        )
        self._title = _function(user, "GetWindowTextW", ctypes.c_int, wt.HWND, wt.LPWSTR, ctypes.c_int)
        self._get_ancestor = _function(user, "GetAncestor", wt.HWND, wt.HWND, wt.UINT)
        self._window_at = _function(user, "WindowFromPhysicalPoint", wt.HWND, wt.POINT)
        self._get_cursor = _function(user, "GetPhysicalCursorPos", wt.BOOL, ctypes.POINTER(wt.POINT))
        self._set_cursor = _function(user, "SetPhysicalCursorPos", wt.BOOL, ctypes.c_int, ctypes.c_int)
        self._open_process = _function(kernel, "OpenProcess", wt.HANDLE, wt.DWORD, wt.BOOL, wt.DWORD)
        self._close_handle = _function(kernel, "CloseHandle", wt.BOOL, wt.HANDLE)
        self._process_path = _function(
            kernel, "QueryFullProcessImageNameW", wt.BOOL,
            wt.HANDLE, wt.DWORD, wt.LPWSTR, ctypes.POINTER(wt.DWORD),
        )
        self._process_times = _function(
            kernel, "GetProcessTimes", wt.BOOL, wt.HANDLE, *([ctypes.POINTER(wt.FILETIME)] * 4)
        )

        from pynput import keyboard, mouse

        self.keyboard = keyboard
        self._keyboard = keyboard.Controller()
        self._mouse = mouse.Controller()
        self._buttons = {"left": mouse.Button.left, "right": mouse.Button.right}

    @staticmethod
    def _enable_dpi_awareness(user):
        try:
            set_context = _function(user, "SetProcessDpiAwarenessContext", wt.BOOL, wt.HANDLE)
            if set_context(ctypes.c_void_p(-4)):
                return
        except AttributeError:
            pass
        try:
            shcore = ctypes.WinDLL("shcore", use_last_error=True)
            set_awareness = _function(shcore, "SetProcessDpiAwareness", ctypes.c_long, ctypes.c_int)
            set_awareness(2)
        except (AttributeError, OSError):
            pass

    def root_window(self, hwnd):
        return self._get_ancestor(hwnd, 2) if hwnd else None  # GA_ROOT

    def cursor(self):
        point = wt.POINT()
        if not self._get_cursor(ctypes.byref(point)):
            raise OSError("Не удалось получить координаты курсора.")
        return point.x, point.y

    def _identity(self, hwnd):
        pid = wt.DWORD()
        thread_id = self._window_ids(hwnd, ctypes.byref(pid))
        return pid.value, thread_id

    def _process_info(self, pid, include_path=False):
        handle = self._open_process(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return "", None
        try:
            path = ""
            if include_path:
                buffer = ctypes.create_unicode_buffer(32768)
                size = wt.DWORD(len(buffer))
                if self._process_path(handle, 0, buffer, ctypes.byref(size)):
                    path = buffer.value
            times = [wt.FILETIME() for _ in range(4)]
            created = None
            if self._process_times(handle, *(ctypes.byref(time) for time in times)):
                created = (times[0].dwHighDateTime << 32) | times[0].dwLowDateTime
            return path, created
        finally:
            self._close_handle(handle)

    def describe(self, hwnd):
        if not hwnd or not self._is_window(hwnd):
            raise ValueError("Активное окно недоступно. Повторите выбор.")
        pid, thread_id = self._identity(hwnd)
        if not pid or not thread_id:
            raise ValueError("Не удалось определить процесс активного окна.")
        title = ctypes.create_unicode_buffer(4096)
        self._title(hwnd, title, len(title))
        path, created = self._process_info(pid, include_path=True)
        return Target(hwnd, title.value or "Окно без заголовка", pid, thread_id, path, created)

    def window_state(self, target):
        if not self._is_window(target.hwnd):
            return WindowState.CLOSED
        if self._identity(target.hwnd) != (target.pid, target.thread_id):
            return WindowState.CLOSED
        if target.created is not None and self._process_info(target.pid)[1] != target.created:
            return WindowState.CLOSED
        return WindowState.ACTIVE if self.foreground() == target.hwnd else WindowState.AWAY

    def perform(self, action, target, allowed, wait):
        if self.foreground() != target.hwnd or not allowed():
            return False
        if action.kind == "key":
            controller = self._keyboard
            control = getattr(self.keyboard.Key, action.key, action.key)
        else:
            if not self._prepare_click(action, target, allowed, wait):
                return False
            controller = self._mouse
            control = self._buttons[action.kind]
        if self.foreground() != target.hwnd or not allowed():
            return False
        try:
            controller.press(control)
            wait(action.hold_ms)
        finally:
            # Release belongs to this press, even if the foreground window changed.
            controller.release(control)
        return True

    def _prepare_click(self, action, target, allowed, wait):
        point = wt.POINT(action.x, action.y)
        if self.root_window(self._window_at(point)) != target.hwnd:
            if self.foreground() != target.hwnd or not allowed():
                return False
            raise ValueError(f"Точка ({action.x}, {action.y}) вне видимой области целевого окна.")
        if self.foreground() != target.hwnd or not allowed():
            return False
        if not self._set_cursor(action.x, action.y):
            raise OSError("Не удалось переместить курсор в заданную точку.")
        if not wait(action.move_delay_ms) or self.foreground() != target.hwnd or not allowed():
            return False
        if self.root_window(self._window_at(point)) != target.hwnd:
            if self.foreground() != target.hwnd or not allowed():
                return False
            raise ValueError("Точка клика перекрыта другим окном.")
        if self.cursor() != (action.x, action.y):
            if self.foreground() != target.hwnd or not allowed():
                return False
            raise ValueError("Курсор сместился. Проверьте координаты и повторите запуск.")
        return True


class GlobalHotkeys:
    def __init__(self, backend, stop):
        self.backend = backend
        self.events = SimpleQueue()
        self.stop_epoch = 0
        self._stop = stop
        self._down = set()
        self._keys = {0x6F + int(key[1:]): action for action, key in HOTKEYS.items()}
        self._listener = backend.keyboard.Listener(win32_event_filter=self._filter)

    def start(self):
        self._listener.start()
        self._listener.wait()

    def is_alive(self):
        return self._listener.is_alive()

    def close(self):
        self._listener.stop()
        self._listener.join()

    def _filter(self, message, data):
        # LLKHF_INJECTED. Synthetic actions never trigger these commands.
        if data.flags & 0x10:
            return False
        command = self._keys.get(data.vkCode)
        if command is None:
            return False
        if message in (0x101, 0x105):  # WM_KEYUP, WM_SYSKEYUP
            self._down.discard(command)
        if message not in (0x100, 0x104) or command in self._down:
            return False
        self._down.add(command)
        if command == "stop":
            self.stop_epoch += 1
            self._stop()
        try:
            payload = self.stop_epoch
            if command == "capture":
                payload = self.backend.cursor()
            elif command == "target":
                payload = self.backend.foreground()
        except OSError as exc:
            payload = exc
        self.events.put((command, payload))
        return False  # Skip pynput dispatch without consuming the key in Windows.
