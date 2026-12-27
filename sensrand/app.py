"""The window. All writing happens in core.Runner; this only shows and asks."""
import logging
import queue
import sys
import time
import tkinter as tk
from tkinter import filedialog, messagebox

from . import guardian, hotkey
from .core import AppLock, Config, RandomizerError, Runner, Store, default_state_dir

log = logging.getLogger("sensrand")
COLORS = {"running": "#1b7f3b", "restore_failed": "#b3261e"}


class App:
    def __init__(self, root, store, runner):
        self.root, self.store, self.runner = root, store, runner
        self.config = Config.load(store.config)
        self.presses = queue.SimpleQueue()  # tkinter is not thread-safe
        self.closing = False
        self.input_error = ""

        # A broken window would leave the timer running with no way to stop it.
        root.report_callback_exception = self.crash
        root.title("Sensitivity Randomizer")
        root.attributes("-topmost", True)
        root.resizable(False, False)
        root.protocol("WM_DELETE_WINDOW", self.close)
        box = tk.Frame(root, padx=16, pady=12)
        box.pack()
        self.big = tk.Label(box, text="1.00x", font=("Segoe UI", 44, "bold"))
        self.big.grid(row=0, column=0, columnspan=3)
        self.state = tk.Label(box, font=("Segoe UI", 11))
        self.state.grid(row=1, column=0, columnspan=3, pady=(0, 8))

        self.vars = {}
        for row, (name, label) in enumerate([
                ("min_multiplier", "Min multiplier"), ("max_multiplier", "Max multiplier"),
                ("interval_seconds", "Change every (seconds)")], start=2):
            tk.Label(box, text=label).grid(row=row, column=0, sticky="w")
            self.vars[name] = tk.StringVar(value=f"{getattr(self.config, name):g}")
            tk.Entry(box, textvariable=self.vars[name], width=8).grid(
                row=row, column=1, columnspan=2, sticky="e", pady=2)
        tk.Label(box, text="Raw Accel folder").grid(row=5, column=0, sticky="w")
        self.folder = tk.Label(box, fg="#555", wraplength=200)
        self.folder.grid(row=5, column=1)
        tk.Button(box, text="Choose...", command=self.choose).grid(row=5, column=2, sticky="e")
        self.button = tk.Button(box, command=self.toggle, width=24)
        self.button.grid(row=6, column=0, columnspan=3, pady=(10, 4))
        self.note = tk.Label(box, fg="#b3261e", wraplength=340, justify="left")
        self.note.grid(row=7, column=0, columnspan=3)

        self.hotkey_error = hotkey.listen(self.config.hotkey, lambda: self.presses.put(1))
        self.refresh()

    def choose(self):
        picked = filedialog.askdirectory(title="Folder containing writer.exe")
        if picked:
            self.config.rawaccel_dir = picked
            self.config.save(self.store.config)

    def toggle(self):
        self.input_error = ""
        if self.closing:
            return
        if self.runner.wants_running or self.runner.status.state == "restore_failed":
            self.runner.pause()
            return
        try:
            try:
                for name, var in self.vars.items():
                    setattr(self.config, name, float(var.get()))
            except ValueError:
                raise RandomizerError("Min, max and interval must be numbers.")
            self.runner.start(self.config)
            self.config.save(self.store.config)
        except RandomizerError as e:
            self.input_error = str(e)

    def crash(self, *exc_info):
        log.error("window error; restoring and exiting", exc_info=exc_info)
        self.root.quit()

    def close(self):
        if not self.closing:
            self.closing = True
            self.runner.shutdown()

    def refresh(self):
        while not self.presses.empty():
            self.presses.get()
            self.toggle()
        s = self.runner.status
        if self.closing and self.runner.join(0):
            if s.state == "restore_failed":
                messagebox.showerror("Not restored", s.error + "\n\nRun restore.bat.")
            self.root.destroy()
            return
        text = {"paused": "Paused: your normal sensitivity", "starting": "Starting...",
                "restoring": "Restoring your settings...",
                "restore_failed": "NOT RESTORED: press Retry or run restore.bat"}.get(s.state)
        if s.state == "running":
            text = f"Next change in {max(0, s.next_change - time.monotonic()):.0f}s"
        self.big.config(text=f"{s.multiplier:.2f}x", fg=COLORS.get(s.state, "#333"))
        self.state.config(text=text)
        action = ("Retry restore" if s.state == "restore_failed"
                  else "Pause" if self.runner.wants_running else "Start")
        self.button.config(text=f"{action} ({self.config.hotkey})")
        self.folder.config(text=self.config.rawaccel_dir or "not set")
        self.note.config(text="\n".join(
            filter(None, [self.input_error, s.error, self.hotkey_error])))
        self.root.after(100, self.refresh)


def main():
    store = Store(default_state_dir())
    logging.basicConfig(filename=store.dir / "app.log", level=logging.INFO,
                        format="%(asctime)s %(message)s")
    root = tk.Tk()
    lock = AppLock(store.lock)
    if not lock.acquire():
        root.withdraw()
        messagebox.showinfo("Sensitivity Randomizer", "It is already running.")
        return 1
    runner = Runner(store)
    watcher = guardian.spawn(store, runner.session)
    runner.launch()
    try:
        App(root, store, runner)
        root.mainloop()
    finally:
        # Also reached when the window code raises.
        runner.shutdown()
        runner.join(60)
        watcher.stdin.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
