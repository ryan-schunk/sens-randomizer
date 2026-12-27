"""The installed app: starts everything and owns the tray icon."""
import logging
import os
import sys
import tkinter as tk
from pathlib import Path
from tkinter import messagebox

from . import guardian
from .client import Client
from .core import AppLock, Config, Runner, Store, default_state_dir
from .window import Window

log = logging.getLogger("sensrand")
COLORS = {"running": "#17693a", "paused": "#b87a00", "normal": "#6b746d", "error": "#b3261e"}


def bundled_rawaccel():
    """The Raw Accel folder the installer put beside the app, if any."""
    folder = Path(sys.executable).parent / "rawaccel"
    return str(folder) if (folder / "writer.exe").is_file() else ""


class Tray:
    """pystray runs its own thread, so it only ever puts names on the queue."""

    def __init__(self, actions):
        import pystray
        from PIL import Image, ImageDraw
        self.images = {}
        for key, color in COLORS.items():
            image = Image.new("RGBA", (64, 64))
            ImageDraw.Draw(image).ellipse((6, 6, 58, 58), fill=color, outline="white", width=4)
            self.images[key] = image
        item = lambda label, name, **kw: pystray.MenuItem(label, lambda *_: actions.put(name), **kw)
        self.icon = pystray.Icon("sensrand", self.images["normal"], "Sensitivity Randomizer",
                                 pystray.Menu(item("Open", "open", default=True),
                                              item("Pause or resume", "toggle"),
                                              item("Quit", "quit")))
        self.shown = None
        self.icon.run_detached()

    def show(self, key, tip):
        if (key, tip) != self.shown:
            self.shown = key, tip
            self.icon.icon = self.images[key]
            self.icon.title = tip[:120]

    def stop(self):
        self.icon.stop()


def main(launcher=None, make_tray=Tray, make_writer=None):
    """`launcher` is a launcher.Info when installed. Raising before launcher.running()
    makes the launcher go back to the version before this one."""
    store = Store(default_state_dir())
    logging.basicConfig(filename=store.dir / "app.log", level=logging.INFO,
                        format="%(asctime)s %(message)s")
    if os.name == "nt":  # lets the installer see that the app is open
        import ctypes
        ctypes.windll.kernel32.CreateMutexW(None, False, "SensitivityRandomizerRunning")
        ctypes.windll.shcore.SetProcessDpiAwareness(1)  # sharp text on scaled displays
    root = tk.Tk()
    if getattr(sys, "frozen", False) and os.name == "nt":
        root.iconbitmap(default=sys.executable)
    lock = AppLock(store.lock)
    if not lock.acquire():
        root.withdraw()
        messagebox.showinfo("Sensitivity Randomizer",
                            "It is already running. Look for its icon in the system tray.")
        return 1
    config = Config.load(store.config)
    config.rawaccel_dir = config.rawaccel_dir or bundled_rawaccel()
    runner = Runner(store, make_writer) if make_writer else Runner(store)
    client = Client(store, runner, config, version=launcher.version if launcher else 0)
    watcher = guardian.spawn(store, runner.session)
    runner.launch()
    window = None
    try:
        window = Window(root, client, make_tray, launcher)
        client.launch()
        if launcher:
            root.after(2000, launcher.running)
        root.mainloop()
    finally:
        client.quit()
        runner.join(60)
        if window:
            window.tray.stop()
        watcher.stdin.close()
    if window.failed:
        raise RuntimeError("The window crashed; see app.log.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
