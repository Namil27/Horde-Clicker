import sys


def main():
    if sys.platform != "win32":
        print("Horde Clicker поддерживает выполнение действий только на Windows 10/11.")
        print("Автоматические тесты можно запустить на Linux: python -m unittest discover -s tests")
        return 1

    import tkinter as tk
    from tkinter import messagebox

    from horde_clicker.config import config_path
    from horde_clicker.engine import Playback
    from horde_clicker.ui import HordeClicker
    from horde_clicker.windows import GlobalHotkeys, WindowsBackend

    startup_check = sys.argv[1:] == ["--startup-check"]
    try:
        backend = WindowsBackend()
        root = tk.Tk()
    except Exception as exc:
        if startup_check:
            return 1
        root = tk.Tk()
        root.withdraw()
        messagebox.showerror("Horde Clicker", f"Ошибка запуска\n{exc}", parent=root)
        root.destroy()
        return 1

    if startup_check:
        # Used by CI to verify the frozen imports and the Tcl/Tk bundle.
        root.destroy()
        return 0
    playback = Playback(backend)
    hotkeys = GlobalHotkeys(backend, playback.stop)
    HordeClicker(root, backend, playback, hotkeys, config_path())
    root.mainloop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
