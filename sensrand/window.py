"""The app's window: your speed, the lobby, and the host's controls.

One idea carries it: every player is drawn on the same sensitivity scale, with
1.00x in the middle, a band for their range and a needle for their speed now.
The host drags the ends of a player's band to set their range.
"""
import logging
import math
import queue
import threading
import time
import tkinter as tk
import webbrowser
from tkinter import filedialog, font, messagebox

from . import hotkey
from .core import RandomizerError
from .scale import move, position, step, stop_at

log = logging.getLogger("sensrand")
FELT, RAISED, LINE = "#12382a", "#1b4a38", "#3b715b"
INK, SOFT, YELLOW, CORAL = "#f2f5ec", "#b3ccbd", "#ffd84d", "#ff9b7d"
STATES = {"normal": ("Normal speed", SOFT), "starting": ("Starting", SOFT), "running": ("Randomizing", YELLOW),
          "paused": ("Paused", INK), "error": ("Has a problem", CORAL),
          "lost": ("Lost contact", CORAL), "stopped": ("App closed", CORAL)}


def describe(client):
    """(tray color key, headline, detail) for the window and the tray tooltip."""
    s = client.runner.status
    if s.state == "restore_failed":
        return "error", "Not restored", "Press the hotkey to retry, or run Restore mouse speed."
    if not client.token:
        return "normal", "Not in a lobby", client.message or s.error or "Your mouse is at its normal speed."
    if client.paused:
        return "paused", "Paused", "You're at your normal speed. Everyone in the lobby can see this."
    if s.error:
        return "error", "Problem", s.error
    if not client.connected:
        return "error", "Connecting", client.message
    if s.state == "running":
        return "running", "Randomizing", ("The host has hidden everyone's speed." if client.hidden
                                          else "The host sets your range.")
    if client.starting:
        return "normal", "Starting", "Your first speed is on its way."
    return "normal", "Normal speed", "The host hasn't turned you on yet."


class Track(tk.Canvas):
    """Shows a range and speed. Once `editable`, its ends can be dragged, or moved
    with the arrow keys (Up and Down pick which end)."""

    def __init__(self, parent, width, px, face, large=False, on_edit=None, on_save=None):
        self.px, self.large, self.face = px, large, face
        self.w, self.h = px(width), px(76 if large else 30)
        self.edge = px(26 if large else 9)
        super().__init__(parent, width=self.w, height=self.h, bg=parent["bg"],
                         highlightthickness=0, takefocus=0)
        self.shown = None
        self.view = (None, None, None, True)  # low, high, now, on
        self.on_edit, self.on_save = on_edit, on_save
        self.editable = False
        self.edited = None    # (low, high) from the first move until the site has it
        self.handle = "min"
        self.dragging = self.timer = None

    def allow_editing(self):
        self.editable = True
        self.configure(takefocus=1, cursor="sb_h_double_arrow")
        for event, does in (("<Button-1>", self.press), ("<B1-Motion>", self.drag),
                            ("<ButtonRelease-1>", self.release),
                            ("<Left>", lambda _: self.nudge(-1)), ("<Right>", lambda _: self.nudge(1)),
                            ("<Up>", lambda _: self.pick("max")), ("<Down>", lambda _: self.pick("min")),
                            ("<FocusIn>", lambda _: self.draw()), ("<FocusOut>", lambda _: self.draw())):
            self.bind(event, does)

    def show(self, low=None, high=None, now=None, on=True):
        self.view = (low, high, now, on)
        self.draw()

    def range(self):
        return self.edited or self.view[:2]

    # --- moving an end ---

    def at(self, event):
        return (event.x - self.edge) / (self.w - 2 * self.edge)

    def press(self, event):
        self.focus_set()
        low, high = self.range()
        where = self.at(event)
        near = abs(where - position(low)), abs(where - position(high))
        if near[0] == near[1]:  # both ends together: the side clicked decides
            self.handle = "min" if where < position(low) else "max"
        else:
            self.handle = "min" if near[0] < near[1] else "max"
        self.dragging = where
        self.draw()

    def drag(self, event):
        # A click alone picks an end without moving it.
        if self.dragging is not None and abs(self.at(event) - self.dragging) * self.w > self.px(2):
            self.dragging = math.inf
            self.edit(stop_at(self.at(event)))

    def release(self, _event):
        moved, self.dragging = self.dragging == math.inf, None
        if moved:
            self.save()

    def pick(self, handle):
        self.handle = handle
        self.draw()

    def nudge(self, by):
        self.edit(step(self.range()[self.handle == "max"], by))
        if self.timer:
            self.after_cancel(self.timer)
        self.timer = self.after(500, self.save)

    def edit(self, value):
        self.edited = move(*self.range(), self.handle, value)
        self.draw()
        self.on_edit(*self.edited)

    def save(self):
        self.timer = None
        if self.edited:
            self.on_save(*self.edited)

    def settle(self, sent):
        """The site has answered; stop holding `sent` unless it was moved again."""
        if self.edited == sent and self.dragging is None and not self.timer:
            self.edited = None

    # --- drawing ---

    def draw(self):
        (low, high), (_, _, now, on) = self.range(), self.view
        focus = self.editable and self.focus_get() == self
        state = (low, high, now, on, self.editable, focus and self.handle)
        if state == self.shown:
            return
        self.shown = state
        self.delete("all")
        px, edge = self.px, self.edge
        x = lambda v: edge + position(v) * (self.w - 2 * edge)
        y, thick = (px(44), px(12)) if self.large else (self.h // 2, px(6))
        self.create_rectangle(edge, y - 1, self.w - edge, y + 1, fill=LINE, outline="")
        if low:
            self.create_rectangle(x(low) - px(1), y - thick // 2, x(high) + px(1), y + thick // 2,
                                  fill=SOFT if on else LINE, outline="")
        self.create_line(x(1), y - thick, x(1), y + thick, fill=INK, width=px(1))
        if self.large:
            for at, side, text in ((edge, "nw", "Slower"), (self.w - edge, "ne", "Faster")):
                self.create_text(at, y + thick - px(2), text=text, anchor=side, fill=SOFT,
                                 font=("Segoe UI", 9))
        if low and self.editable:
            for handle, value, out in (("min", low, -1), ("max", high, 1)):
                # They sit outside the band, so two ends on one value don't overlap.
                near, far = x(value), x(value) + out * px(8)
                self.create_rectangle(min(near, far), y - px(9), max(near, far), y + px(9),
                                      fill=INK, outline=YELLOW if focus and self.handle == handle
                                      else FELT, width=px(2))
        if now:
            self.create_rectangle(x(now) - px(2), y - thick, x(now) + px(2), y + thick,
                                  fill=YELLOW, outline=FELT)
            if self.large:
                self.create_text(x(now), y - thick - px(2), text=f"{now:.2f}x", anchor="s",
                                 fill=YELLOW, font=(self.face, 18, "bold"))


class Window:
    def __init__(self, root, client, make_tray, launcher=None):
        self.root, self.client = root, client
        self.actions = queue.SimpleQueue()
        self.closing = None
        self.needs_installer = bool(launcher and launcher.needs_installer)
        self.gave_up = bool(launcher and launcher.gave_up)
        self.failed = False
        self.jobs = queue.SimpleQueue()
        self.busy = 0
        self.problem = ""
        self.rows = {}
        self.sure = 0
        scale = root.winfo_fpixels("1i") / 96
        self.px = lambda n: max(1, round(n * scale))
        self.face = "Bahnschrift" if "Bahnschrift" in font.families(root) else "Segoe UI"
        root.report_callback_exception = self.crash
        root.title("Sensitivity Randomizer")
        root.configure(bg=FELT)
        root.resizable(False, False)
        root.protocol("WM_DELETE_WINDOW", root.withdraw)  # stays in the tray
        self.hotkey_error = hotkey.listen(client.config.hotkey, lambda: self.actions.put("toggle"))
        self.build()
        self.tray = make_tray(self.actions)
        threading.Thread(target=self.work_through, daemon=True).start()
        self.refresh()

    # --- parts ---

    def label(self, parent, text="", size=10, color=INK, bold=False, display=False, **kw):
        return tk.Label(parent, text=text, bg=parent["bg"], fg=color, justify="left", anchor="w",
                        font=(self.face if display else "Segoe UI", size, "bold" if bold else "normal"),
                        **kw)

    def button(self, parent, text, command, main=False, quiet=False):
        back = YELLOW if main else parent["bg"] if quiet else LINE
        ink = FELT if main else INK
        return tk.Button(parent, text=text, command=command, bg=back, fg=ink, relief="flat", bd=0,
                         activebackground=INK, activeforeground=FELT, disabledforeground=SOFT,
                         highlightthickness=2, highlightbackground=parent["bg"], highlightcolor=INK,
                         padx=self.px(4 if quiet else 12), pady=self.px(2 if quiet else 5),
                         cursor="hand2", font=("Segoe UI", 10, "bold" if main else "normal"))

    def entry(self, parent, value="", width=18, size=11):
        var = tk.StringVar(value=value)
        box = tk.Entry(parent, textvariable=var, width=width, bg=RAISED, fg=INK, relief="flat",
                       insertbackground=YELLOW, selectbackground=YELLOW, selectforeground=FELT,
                       highlightthickness=2, highlightbackground=LINE, highlightcolor=YELLOW,
                       font=("Segoe UI", size))
        box.var = var
        return box

    # --- layout ---

    def build(self):
        px = self.px
        page = tk.Frame(self.root, bg=FELT, padx=px(24), pady=px(18))
        page.pack(fill="both")
        self.wide = 640
        tk.Frame(page, bg=FELT, width=px(self.wide)).pack()

        top = tk.Frame(page, bg=FELT)
        top.pack(fill="x")
        self.pause = self.button(top, "", self.client.toggle)
        self.pause.pack(side="right", anchor="n")
        words = tk.Frame(top, bg=FELT)
        words.pack(side="left", fill="x")
        self.headline = self.label(words, size=20, bold=True, display=True)
        self.headline.pack(anchor="w")
        self.detail = self.label(words, color=SOFT, wraplength=px(380))
        self.detail.pack(anchor="w")
        self.mine = Track(page, self.wide, px, self.face, large=True)
        self.mine.pack(pady=(px(6), px(14)))

        self.home = tk.Frame(page, bg=FELT)
        self.build_home(self.home)
        self.lobby = tk.Frame(page, bg=FELT)
        self.build_lobby(self.lobby)

        self.note = self.label(page, color=CORAL, wraplength=px(self.wide))
        self.foot = foot = tk.Frame(page, bg=FELT)
        foot.pack(side="bottom", fill="x", pady=(px(14), 0))
        self.button(foot, "Quit", self.quit, quiet=True).pack(side="right")
        self.button(foot, "Settings", self.show_settings, quiet=True).pack(side="left")
        self.version = self.label(foot, size=9, color=SOFT)
        self.version.pack(side="left", padx=px(8))
        self.get = self.button(foot, "Get the new installer", lambda: webbrowser.open(
            self.client.config.site), main=True)
        self.settings = tk.Frame(page, bg=RAISED, padx=px(14), pady=px(12))
        self.build_settings(self.settings)

    def build_home(self, home):
        px = self.px
        self.label(home, "Your name").grid(row=0, column=0, columnspan=2, sticky="w")
        self.name = self.entry(home, self.client.config.name, 28)
        self.name.grid(row=1, column=0, columnspan=2, sticky="w", pady=(px(2), px(16)))
        self.label(home, "Join code").grid(row=2, column=0, columnspan=2, sticky="w")
        self.code = self.entry(home, self.client.config.code, 12)
        self.code.grid(row=3, column=0, sticky="w", pady=(px(2), 0))
        self.code.bind("<Return>", lambda _: self.join())
        self.join_button = self.button(home, "Join lobby", self.join, main=True)
        self.join_button.grid(row=3, column=1, sticky="w", padx=px(8))
        home.columnconfigure(2, weight=1)
        side = tk.Frame(home, bg=FELT)
        side.grid(row=0, column=3, rowspan=4, sticky="nsew")
        self.label(side, "Hosting?", 13, bold=True, display=True).pack(anchor="w")
        self.label(side, "Create a lobby to get a code to share.\nYou set everyone's range, and yours.",
                   color=SOFT).pack(anchor="w", pady=(px(2), px(8)))
        self.create_button = self.button(side, "Create lobby", self.create)
        self.create_button.pack(anchor="w")

    def build_lobby(self, lobby):
        px = self.px
        head = tk.Frame(lobby, bg=FELT)
        head.pack(fill="x", pady=(0, px(8)))
        self.label(head, "Join code", color=SOFT).pack(side="left", padx=(0, px(8)))
        self.code_shown = self.label(head, size=18, bold=True, display=True)
        self.code_shown.pack(side="left")
        self.copy_button = self.button(head, "Copy", self.copy, quiet=True)
        self.copy_button.pack(side="left", padx=px(6))
        self.leave_button = self.button(head, "", self.leave, quiet=True)
        self.leave_button.pack(side="right")
        self.host_bar = tk.Frame(lobby, bg=FELT)
        self.button(self.host_bar, "Start all", lambda: self.change(action="all", enabled=True),
                    main=True).pack(side="left")
        self.button(self.host_bar, "Stop all", lambda: self.change(action="all", enabled=False)
                    ).pack(side="left", padx=px(4))
        self.hide_button = self.button(self.host_bar, "", lambda: self.change(
            action="hidden", hidden=not self.client.hidden), quiet=True)
        self.hide_button.pack(side="right")

        self.pace = tk.Frame(lobby, bg=FELT)
        self.pace.pack(fill="x", pady=(0, px(6)))
        self.pace_text = self.label(self.pace, color=SOFT)
        self.pace_text.pack(side="left")
        self.seconds = self.entry(self.pace, width=5, size=10)
        self.seconds.bind("<Return>", lambda _: self.save_pace())
        self.seconds_after = self.label(self.pace, "seconds, for everyone", color=SOFT)
        self.seconds_save = self.button(self.pace, "Save", self.save_pace, main=True)
        self.pace_shown = None

        self.frame = tk.Frame(lobby, bg=FELT)
        self.frame.pack(fill="x")
        self.view = tk.Canvas(self.frame, bg=FELT, highlightthickness=0,
                              width=px(self.wide - 20))
        self.bar = tk.Scrollbar(self.frame, command=self.view.yview)
        self.view.configure(yscrollcommand=self.bar.set)
        self.view.pack(side="left")
        self.list = tk.Frame(self.view, bg=FELT)
        self.view.create_window(0, 0, anchor="nw", window=self.list, width=px(self.wide - 20))
        self.list.bind("<Configure>", self.fit)
        self.root.bind("<MouseWheel>", self.wheel)
        self.waiting = self.label(lobby, color=SOFT, wraplength=px(self.wide))
        self.waiting.pack(anchor="w", pady=(px(8), 0))
        self.events = self.label(lobby, color=SOFT, size=9, wraplength=px(self.wide))
        self.events.pack(anchor="w", pady=(px(8), 0))

    def build_settings(self, box):
        px = self.px
        self.label(box, "Server address").grid(row=0, column=0, sticky="w", padx=(0, px(10)))
        self.site = self.entry(box, self.client.config.site, 40, 10)
        self.site.grid(row=0, column=1, sticky="w")
        self.site.bind("<Return>", lambda _: self.save_site())
        self.button(box, "Save", self.save_site).grid(row=0, column=2, padx=px(6))
        self.site_note = self.label(box, color=SOFT, size=9)
        self.site_note.grid(row=1, column=1, columnspan=2, sticky="w")
        self.label(box, "Raw Accel folder").grid(row=2, column=0, sticky="w", pady=(px(8), 0))
        self.folder = self.label(box, color=SOFT, size=9, wraplength=px(330))
        self.folder.grid(row=2, column=1, sticky="w", pady=(px(8), 0))
        self.button(box, "Change", self.choose).grid(row=2, column=2, padx=px(6), pady=(px(8), 0))

    def fit(self, _event=None):
        tall = self.list.winfo_reqheight()
        limit = self.px(330)
        self.view.configure(height=min(tall, limit), scrollregion=(0, 0, 1, tall))
        if tall > limit:
            self.bar.pack(side="right", fill="y")
        else:
            self.bar.pack_forget()
            self.view.yview_moveto(0)

    def wheel(self, event):
        if self.list.winfo_reqheight() > self.px(330):
            self.view.yview_scroll(-1 if event.delta > 0 else 1, "units")

    # --- one player ---

    def add_row(self, pid):
        px = self.px
        row = tk.Frame(self.list, bg=FELT)
        row.pack(fill="x", pady=(0, px(2)))
        line = tk.Frame(row, bg=FELT)
        line.pack(fill="x", pady=px(5))
        who = tk.Frame(line, bg=FELT, width=px(150), height=px(42))
        who.pack_propagate(False)
        who.pack(side="left")
        row.name = self.label(who, size=12, bold=True, display=True)
        row.name.pack(anchor="w")
        row.state = self.label(who, size=9)
        row.state.pack(anchor="w")
        row.range = self.label(line, size=10, color=SOFT)
        row.track = Track(
            line, 214, px, self.face,
            on_edit=lambda low, high: row.range.config(text=self.span(low, high)),
            on_save=lambda *ends: self.change(
                action="set", id=pid, min=ends[0], max=ends[1],
                then=lambda: self.actions.put(("settle", pid, ends))))
        row.track.pack(side="left")
        row.now = self.label(line, size=12, color=YELLOW, bold=True, display=True, width=6)
        row.now.config(anchor="e")
        row.now.pack(side="left", padx=(0, px(10)))
        row.range.pack(side="left")
        row.toggle = self.button(line, "", lambda: self.change(
            action="set", id=pid, enabled=not row.player["enabled"]))
        row.toggle.config(width=7)
        row.remove = self.button(line, "Remove", lambda: self.remove(pid), quiet=True)
        row.sure = 0
        self.rows[pid] = row
        return row

    def show_row(self, p, host):
        row = self.rows.get(p["id"]) or self.add_row(p["id"])
        row.player = p
        speed, state = self.client.speed_of(p), p["state"]
        if state == "normal" and p["enabled"]:
            state = "running" if speed != p["applied"] else "starting"
        text, color = STATES.get(state, (state, SOFT))
        if p["outdated"] and not p["you"]:  # yours is said at the bottom of the window
            text += ", old version"
        tags = [t for t, yes in (("you", p["you"]), ("host", p["host"])) if yes]
        name = p["name"] if len(p["name"]) < 17 else p["name"][:16] + "…"
        row.name.config(text=name)
        row.state.config(text=text + (f" ({', '.join(tags)})" if tags else ""), fg=color)
        row.now.config(text=f"{speed:.2f}x" if speed and state == "running" else "")
        row.track.show(p["min"], p["max"], speed, p["enabled"])
        row.range.config(text=self.span(*row.track.range()))
        if host and not row.toggle.winfo_manager():
            row.toggle.pack(side="right")
            row.track.allow_editing()
            if not p["you"]:
                row.remove.pack(side="right")
        row.remove.config(text="Sure?" if time.monotonic() < row.sure else "Remove")
        row.toggle.config(text="Turn off" if p["enabled"] else "Turn on")

    @staticmethod
    def span(low, high):
        return f"{low:.2f}x\nto {high:.2f}x"

    def remove(self, pid):
        row = self.rows[pid]
        if time.monotonic() > row.sure:
            row.sure = time.monotonic() + 4
            return
        self.change(action="remove", id=pid)

    def save_pace(self):
        try:
            seconds = float(self.seconds.var.get().replace(",", "."))
            if not math.isfinite(seconds):
                raise ValueError
        except ValueError:
            self.problem = "Seconds must be a number."
            return
        self.change(action="interval", interval=seconds,
                    then=lambda: self.actions.put(("paced", seconds)))

    # --- actions ---

    def work(self, job, then=None):
        """The site may be slow to answer, so not on the window's thread. In order,
        so a second change made while the first is on its way isn't lost."""
        self.busy, self.problem = self.busy + 1, ""
        self.jobs.put((job, then))

    def work_through(self):
        while True:
            job, then = self.jobs.get()
            try:
                job()
            except RandomizerError as e:
                self.problem = str(e)
            except Exception:
                log.exception("action failed")
                self.problem = "Something went wrong. See app.log."
            if then:
                then()
            self.actions.put("done")

    def join(self):
        name, code = self.name.var.get().strip(), self.code.var.get().strip()
        self.work(lambda: self.client.join(name, code))

    def create(self):
        name = self.name.var.get().strip()
        self.work(lambda: self.client.create(name))

    def change(self, then=None, **what):
        self.work(lambda: self.client.change(**what), then)

    def leave(self):
        if self.client.key and time.monotonic() > self.sure:
            self.sure = time.monotonic() + 4  # ending it affects everyone, so ask once
            return
        self.sure = 0
        self.work(self.client.leave)

    def copy(self):
        self.root.clipboard_clear()
        self.root.clipboard_append(self.code_shown["text"])
        self.copy_button.config(text="Copied")
        self.root.after(1500, lambda: self.copy_button.config(text="Copy"))

    def show_settings(self):
        if self.settings.winfo_manager():
            self.settings.pack_forget()
        else:
            self.settings.pack(side="bottom", fill="x", pady=(self.px(12), 0))

    def save_site(self):
        try:
            self.client.set_site(self.site.var.get())
            self.site.var.set(self.client.config.site)
            self.site_note.config(text="Saved.")
            self.problem = ""
        except RandomizerError as e:
            self.problem = str(e)

    def choose(self):
        picked = filedialog.askdirectory(title="Folder containing writer.exe")
        if picked:
            self.client.config.rawaccel_dir = picked
            self.client.config.save(self.client.store.config)

    def crash(self, *exc_info):
        log.error("window error; restoring and exiting", exc_info=exc_info)
        self.failed = True
        self.root.quit()

    def quit(self):
        if not self.closing:
            self.closing = threading.Thread(target=self.client.quit, daemon=True)
            self.closing.start()

    # --- keeping it current ---

    def refresh(self):
        while not self.actions.empty():
            action = self.actions.get()
            if action == "open":
                self.root.deiconify()
                self.root.lift()
            elif action == "toggle":
                self.client.toggle()
            elif action == "quit":
                self.quit()
            elif action == "done":
                self.busy -= 1
            elif action[0] == "settle":
                # Hold the new range until the next check-in shows it.
                _, pid, ends = action
                self.root.after(1500, lambda: pid in self.rows and self.rows[pid].track.settle(ends))
            elif action[0] == "paced":
                self.pace_shown = None if self.problem else action[1]
                if self.pace_shown and self.client.lobby:
                    self.client.lobby["interval"] = action[1]
                    self.seconds.var.set(f"{action[1]:g}")
        if self.closing and not self.closing.is_alive() and self.client.runner.join(0):
            s = self.client.runner.status
            if s.state == "restore_failed":
                messagebox.showerror("Not restored", s.error + "\n\nRun Restore mouse speed "
                                     "from the Start menu, or restart the PC.")
            self.root.destroy()
            return
        self.show()
        self.root.after(100, self.refresh)

    def show(self):
        client, lobby = self.client, self.client.lobby
        in_lobby, host = bool(client.token), bool(client.key)
        key, headline, detail = describe(client)
        color = {"error": CORAL, "running": YELLOW}.get(key, INK)
        self.headline.config(text="Closing" if self.closing else headline, fg=color)
        self.detail.config(text="Restoring your normal speed." if self.closing else detail)
        self.pause.config(text=f"{'Resume' if client.paused else 'Pause'} ({client.config.hotkey.title()})",
                          state="normal" if in_lobby else "disabled")
        self.swap(self.home, not in_lobby)
        self.swap(self.lobby, in_lobby)
        for b in (self.join_button, self.create_button):
            b.config(state="disabled" if self.busy else "normal")
        players = lobby["players"] if lobby else []
        me = next((p for p in players if p["you"]), None)
        speed = client.runner.status.multiplier
        if in_lobby and client.hidden:
            speed = None
        elif me and client.runner.status.state == "running":
            speed = client.speed_of(me) or speed
        self.mine.show(me and me["min"], me and me["max"], speed, bool(me and me["enabled"]))
        if in_lobby:
            self.show_lobby(lobby, players, host)
        elif self.rows:
            self.clear_rows(set())
        self.folder.config(text=client.config.rawaccel_dir or "Not set")
        self.show_version()
        problem = "\n".join(filter(None, [self.problem, self.hotkey_error]))
        self.note.config(text=problem)
        self.swap(self.note, bool(problem), anchor="w", pady=(self.px(10), 0))
        self.tray.show(key, f"Sensitivity Randomizer: {headline}")

    def show_version(self):
        mine = self.client.version
        text = f"Version {mine}" if mine else ""
        if self.needs_installer:
            text = "This version can't update itself any further."
        elif self.gave_up:
            text += ". The newest one wouldn't start on this PC, so this is the one before it."
        elif mine and self.client.newest > mine:
            text += ". A newer one is out: quit and open the app again to get it."
        self.version.config(text=text)
        self.swap(self.get, self.needs_installer, side="left")

    def show_lobby(self, lobby, players, host):
        self.code_shown.config(text=lobby["code"] if lobby else self.client.config.code.upper())
        self.leave_button.config(text="Leave lobby" if not host else "End it for everyone?"
                                 if time.monotonic() < self.sure else "End lobby")
        if host and not self.host_bar.winfo_manager():
            self.host_bar.pack(fill="x", pady=(0, self.px(8)), before=self.pace)
        elif not host:
            self.host_bar.pack_forget()
        self.hide_button.config(text="Show speeds to players" if self.client.hidden
                                else "Hide speeds from players")
        self.show_pace(lobby["interval"] if lobby else None, host)
        self.clear_rows({p["id"] for p in players})
        for p in players:
            self.show_row(p, host)
        waiting = ("Getting the lobby…" if not lobby else
                   "Share the join code. Players appear here as they join." if len(players) < 2 else "")
        self.waiting.config(text=waiting)
        self.swap(self.waiting, bool(waiting), anchor="w", pady=(self.px(8), 0), before=self.events)
        self.events.config(text="\n".join(
            f"{time.strftime('%H:%M', time.localtime(at))}  {name} {what}"
            for at, name, what in (lobby["events"][:4] if lobby else [])))

    def show_pace(self, seconds, host):
        self.swap(self.seconds, host, side="left", padx=self.px(6))
        self.swap(self.seconds_after, host, side="left")
        if not host:
            self.swap(self.seconds_save, False)
            self.pace_text.config(text=f"Speeds change every {seconds:g} seconds." if seconds else "")
            return
        self.pace_text.config(text="New speeds every")
        if seconds and self.pace_shown != seconds and not self.busy:
            if self.pace_shown is None or self.seconds.var.get() == f"{self.pace_shown:g}":
                self.seconds.var.set(f"{seconds:g}")  # not over something half typed
            self.pace_shown = seconds
        typed = self.seconds.var.get().strip()
        self.swap(self.seconds_save, self.pace_shown is not None and typed != f"{self.pace_shown:g}",
                  side="left", padx=self.px(8))

    def clear_rows(self, keep):
        for pid in set(self.rows) - keep:
            self.rows.pop(pid).destroy()

    @staticmethod
    def swap(widget, wanted, **pack):
        if wanted and not widget.winfo_manager():
            widget.pack(**(pack or {"fill": "x"}))
        elif not wanted and widget.winfo_manager():
            widget.pack_forget()
