"""The app's window: your speed, the lobby, and the host's controls.

Made to sit in a corner of the screen during a game. One meter carries it: a segment for
each step of the sensitivity scale, with 1.00x in the middle, the range everyone plays in
lit up, and your speed now in yellow. The host drags the ends of that range. Below it a
bar drains until the next change, but nothing says what the next speed will be.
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
from .scale import LAST, STOPS, move, position, step, stop_at

log = logging.getLogger("sensrand")
# The lobby site's colors.
FELT, PANEL, WELL, RAISED, LINE = "#0f2e1e", "#173d29", "#0a2216", "#24573b", "#33664a"
INK, SOFT, YELLOW, GREEN, CORAL = "#f2f7ef", "#a9c4b2", "#ffd84d", "#7fe0a5", "#ffa79f"
# Text, color, and a shape, so that the color isn't needed to tell them apart.
STATES = {"normal": ("Normal speed", SOFT, "ring"), "starting": ("Starting", SOFT, "ring"),
          "running": ("Randomizing", GREEN, "dot"), "paused": ("Paused", YELLOW, "square"),
          "error": ("Has a problem", CORAL, "diamond"), "lost": ("Lost contact", CORAL, "diamond"),
          "stopped": ("App closed", CORAL, "diamond")}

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
                                          else "")
    if client.starting:
        return "normal", "Starting", "Your first speed is on its way."
    return "normal", "Normal speed", "The host hasn't turned you on yet."


class Meter(tk.Canvas):
    """Shows a range and a speed. Once `editable`, the range's ends can be dragged, or
    moved with the arrow keys (Up and Down pick which end)."""

    def __init__(self, parent, width, px, on_edit, on_save):
        self.px = px
        self.w, self.h, self.edge = px(width), px(58), px(16)
        super().__init__(parent, width=self.w, height=self.h, bg=parent["bg"],
                         highlightthickness=0, takefocus=0)
        self.shown = None
        self.view = (None, None, None)  # low, high, now
        self.on_edit, self.on_save = on_edit, on_save
        self.editable = False
        self.edited = None    # (low, high) from the first move until the site has it
        self.handle = "min"
        self.dragging = self.timer = None

    def allow_editing(self, allowed):
        if allowed == self.editable:
            return
        self.editable = allowed
        self.configure(takefocus=int(allowed), cursor="sb_h_double_arrow" if allowed else "")
        if not allowed:
            self.edited = self.dragging = None
        for event, does in (("<Button-1>", self.press), ("<B1-Motion>", self.drag),
                            ("<ButtonRelease-1>", self.release),
                            ("<Left>", lambda _: self.nudge(-1)), ("<Right>", lambda _: self.nudge(1)),
                            ("<Up>", lambda _: self.pick("max")), ("<Down>", lambda _: self.pick("min")),
                            ("<FocusIn>", lambda _: self.draw()), ("<FocusOut>", lambda _: self.draw())):
            if allowed:
                self.bind(event, does)
            else:
                self.unbind(event)

    def show(self, low=None, high=None, now=None):
        self.view = (low, high, now)
        self.draw()

    def range(self):
        return self.edited or self.view[:2]

    # --- moving an end ---

    def at(self, event):
        return (event.x - self.edge) / (self.w - 2 * self.edge)

    def press(self, event):
        self.focus_set()
        low, high = self.range()
        if not low:
            return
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
        if not self.range()[0]:
            return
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
        if self.edited and self.editable:
            self.on_save(*self.edited)

    def settle(self, sent):
        """The site has answered; stop holding `sent` unless it was moved again."""
        if self.edited == sent and self.dragging is None and not self.timer:
            self.edited = None

    # --- drawing ---

    def draw(self):
        (low, high), now = self.range(), self.view[2]
        focus = self.editable and self.focus_get() == self
        state = (low, high, now, self.editable, focus and self.handle)
        if state == self.shown:
            return
        self.shown = state
        self.delete("all")
        px = self.px
        x = lambda where: self.edge + where * (self.w - 2 * self.edge)
        base, half = px(38), (x(1 / LAST) - x(0)) / 2 - px(1)
        segment = lambda value: round(position(value) * LAST)
        lit = range(segment(low), segment(high) + 1) if low else ()
        for i in range(LAST + 1):
            tall, color = (22, SOFT) if i in lit else (12, RAISED)
            if STOPS[i] == 1:
                tall, color = 28, INK
            if now and i == segment(now):
                tall, color = 36, YELLOW
            self.create_rectangle(x(i / LAST) - half, base - px(tall), x(i / LAST) + half, base,
                                  fill=color, outline="")
        for i, side in ((0, "nw"), (STOPS.index(1), "n"), (LAST, "ne")):
            at = {"nw": x(0) - half, "n": x(i / LAST), "ne": x(1) + half}[side]
            self.create_text(at, base + px(4), text=f"{STOPS[i]:.2f}x", anchor=side, fill=SOFT,
                             font=("Segoe UI", 8))
        if low and self.editable:
            for handle, value, out in (("min", low, -1), ("max", high, 1)):
                # They sit outside the range, so two ends on one value don't overlap.
                near = x(position(value)) + out * half
                far = near + out * px(8)
                self.create_rectangle(min(near, far), base - px(28), max(near, far), base + px(3),
                                      fill=INK, outline=YELLOW if focus and self.handle == handle
                                      else FELT, width=px(2))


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
        self.tools_open = True
        self.mini_shown = False
        scale = root.winfo_fpixels("1i") / 96
        self.px = lambda n: max(1, round(n * scale))
        self.face = "Bahnschrift" if "Bahnschrift" in font.families(root) else "Segoe UI"
        # Five players, or fewer on a small screen; the rest scroll.
        self.rows_high = min(max(root.winfo_screenheight() - self.px(620), self.px(88)), self.px(220))
        root.report_callback_exception = self.crash
        root.title("Sensitivity Randomizer")
        root.configure(bg=FELT)
        root.resizable(False, False)
        root.protocol("WM_DELETE_WINDOW", root.withdraw)  # stays in the tray
        self.hotkey_error = hotkey.listen(client.config.hotkey, lambda: self.actions.put("toggle"))
        self.build()
        self.pin(client.config.on_top)
        if client.config.mini and client.token:
            self.set_mini(True)
        self.tray = make_tray(self.actions)
        threading.Thread(target=self.work_through, daemon=True).start()
        self.refresh()

    # --- parts ---

    def label(self, parent, text="", size=10, color=INK, bold=False, display=False, **kw):
        return tk.Label(parent, text=text, bg=parent["bg"], fg=color, justify="left", anchor="w",
                        font=(self.face if display else "Segoe UI", size, "bold" if bold else "normal"),
                        **kw)

    def button(self, parent, text, command, main=False, quiet=False):
        back = YELLOW if main else parent["bg"] if quiet else RAISED
        ink = FELT if main else INK
        return tk.Button(parent, text=text, command=command, bg=back, fg=SOFT if quiet else ink, relief="flat", bd=0,
                         activebackground=INK, activeforeground=FELT, disabledforeground=SOFT,
                         highlightthickness=2, highlightbackground=parent["bg"], highlightcolor=INK,
                         padx=self.px(4 if quiet else 12), pady=self.px(2 if quiet else 5),
                         cursor="hand2", font=("Segoe UI", 10, "bold" if main else "normal"))

    def entry(self, parent, value="", width=18, size=11):
        var = tk.StringVar(value=value)
        box = tk.Entry(parent, textvariable=var, width=width, bg=WELL, fg=INK, relief="flat",
                       insertbackground=YELLOW, selectbackground=YELLOW, selectforeground=FELT,
                       highlightthickness=2, highlightbackground=LINE, highlightcolor=YELLOW,
                       font=("Segoe UI", size))
        box.var = var
        return box

    # --- layout ---

    def build(self):
        px = self.px
        self.wide = 400
        self.page = page = tk.Frame(self.root, bg=FELT, padx=px(20), pady=px(14))
        page.pack(fill="both")
        tk.Frame(page, bg=FELT, width=px(self.wide)).pack()

        top = tk.Frame(page, bg=FELT, height=px(78))
        top.pack_propagate(False)  # or it would jump when the number is swapped for a word
        top.pack(fill="x")
        self.big = self.label(top, size=52, bold=True, display=True)
        self.big.pack(side="left")
        words = tk.Frame(top, bg=FELT)
        words.pack(side="right")
        self.headline = self.label(words, size=15, bold=True, display=True)
        self.headline.pack(anchor="e")
        self.left = self.label(words, color=SOFT)
        self.left.pack(anchor="e")
        self.detail = self.label(page, color=SOFT, wraplength=px(self.wide))
        self.drain = self.build_drain(page, self.wide)
        self.drain.pack(pady=(px(6), px(8)))

        self.meter = Meter(page, self.wide, px, on_edit=self.show_range, on_save=lambda *ends: self.change(
            action="range", min=ends[0], max=ends[1], then=lambda: self.actions.put(("settle", ends))))
        self.meter.pack()
        self.limits = tk.Frame(page, bg=FELT)
        self.limits_text = self.label(self.limits, color=SOFT)
        self.limits_text.pack(side="left")
        self.limits_shown = self.label(self.limits, size=12, bold=True, display=True)
        self.limits_shown.pack(side="right")

        self.acts = acts = tk.Frame(page, bg=FELT)
        acts.pack(fill="x", pady=px(10))
        self.button(acts, "Mini", lambda: self.set_mini(True)).pack(side="right")
        self.pin_button = self.button(acts, "", lambda: self.pin(not self.client.config.on_top))
        self.pin_button.pack(side="right", padx=px(4))
        self.pause = self.button(acts, "", self.client.toggle)
        self.pause.pack(side="left", fill="x", expand=True)

        self.home = tk.Frame(page, bg=FELT)
        self.build_home(self.home)
        self.lobby = tk.Frame(page, bg=FELT)
        self.build_lobby(self.lobby)

        self.note = self.label(page, color=CORAL, wraplength=px(self.wide))
        self.foot = foot = tk.Frame(page, bg=FELT)
        foot.pack(side="bottom", fill="x", pady=(px(8), 0))
        self.button(foot, "Quit", self.quit, quiet=True).pack(side="right")
        self.button(foot, "Settings", self.show_settings, quiet=True).pack(side="right")
        self.version = self.label(foot, size=9, color=SOFT, wraplength=px(260))
        self.version.pack(side="left")
        self.get = self.button(page, "Get the new installer", lambda: webbrowser.open(
            self.client.config.site), main=True)
        self.settings = tk.Frame(page, bg=PANEL, padx=px(12), pady=px(10))
        self.build_settings(self.settings)
        self.build_mini()

    def build_drain(self, parent, wide):
        """A bar that empties until the next change."""
        wide, tall = self.px(wide), self.px(6)
        bar = tk.Canvas(parent, width=wide, height=tall, bg=WELL, highlightthickness=0)
        fill = bar.create_rectangle(0, 0, 0, tall, fill=YELLOW, outline="")
        bar.show = lambda share: bar.coords(fill, 0, 0, round(wide * share), tall)
        return bar

    def build_mini(self):
        """Just the number, with no title bar: drag it anywhere to move it."""
        px = self.px
        self.small = small = tk.Frame(self.root, bg=FELT, padx=px(12), pady=px(8),
                                      highlightthickness=1, highlightbackground=LINE)
        line = tk.Frame(small, bg=FELT, width=px(216), height=px(54))
        line.pack_propagate(False)
        line.pack()
        self.small_big = self.label(line, size=32, bold=True, display=True)
        self.small_big.pack(side="left")
        side = tk.Frame(line, bg=FELT)
        side.pack(side="right")
        self.button(side, "Full", lambda: self.set_mini(False), quiet=True).pack(anchor="e")
        self.small_left = self.label(side, size=9, color=SOFT)
        self.small_left.pack(anchor="e")
        self.small_drain = self.build_drain(small, 216)
        self.small_drain.pack(pady=(px(4), 0))
        for part in (small, line, side, self.small_big, self.small_left, self.small_drain):
            part.configure(cursor="fleur")
            part.bind("<Button-1>", self.grab)
            part.bind("<B1-Motion>", self.move)

    def grab(self, event):
        self.grabbed = event.x_root - self.root.winfo_x(), event.y_root - self.root.winfo_y()

    def move(self, event):
        self.root.geometry(f"+{event.x_root - self.grabbed[0]}+{event.y_root - self.grabbed[1]}")

    def set_mini(self, mini):
        self.mini_shown = self.client.config.mini = mini
        self.save_config()
        self.root.withdraw()  # Windows only adds or drops the title bar while it is hidden
        self.root.overrideredirect(mini)
        self.swap(self.page, not mini, fill="both")
        self.swap(self.small, mini)
        self.root.attributes("-topmost", mini or self.client.config.on_top)
        self.root.deiconify()

    def pin(self, on_top):
        if on_top != self.client.config.on_top:
            self.client.config.on_top = on_top
            self.save_config()
        self.root.attributes("-topmost", on_top)
        self.pin_button.config(text="Unpin" if on_top else "Pin on top")

    def save_config(self):
        try:
            self.client.config.save(self.client.store.config)
        except OSError:
            log.exception("could not save the settings")

    def build_home(self, home):
        px = self.px
        self.label(home, "Your name").pack(anchor="w")
        self.name = self.entry(home, self.client.config.name)
        self.name.pack(fill="x", pady=(px(2), px(8)))
        self.label(home, "Join code").pack(anchor="w")
        line = tk.Frame(home, bg=FELT)
        line.pack(fill="x", pady=(px(2), px(14)))
        self.join_button = self.button(line, "Join lobby", self.join, main=True)
        self.join_button.pack(side="right", padx=(px(6), 0))
        self.code = self.entry(line, self.client.config.code, 10)
        self.code.pack(side="left", fill="x", expand=True)
        self.code.bind("<Return>", lambda _: self.join())
        side = tk.Frame(home, bg=PANEL, padx=px(14), pady=px(12))
        side.pack(fill="x")
        self.create_button = self.button(side, "Create lobby", self.create)
        self.create_button.pack(side="right")
        self.label(side, "Hosting?", 13, bold=True, display=True).pack(anchor="w")
        self.label(side, "Create a lobby to get a code to share.\nYou set the range for everyone.",
                   color=SOFT, size=9).pack(anchor="w")

    def build_lobby(self, lobby):
        px = self.px
        self.tools = tools = tk.Frame(lobby, bg=PANEL, padx=px(12), pady=px(10))
        tools.pack(fill="x")
        head = tk.Frame(tools, bg=PANEL)
        head.pack(fill="x")
        self.tiles = []
        for _ in range(6):
            tile = tk.Label(head, bg=WELL, fg=YELLOW, width=2, font=("Consolas", 18, "bold"))
            tile.pack(side="left", padx=(0, px(3)))
            self.tiles.append(tile)
        self.copy_button = self.button(head, "Copy", self.copy)
        self.copy_button.pack(side="left", padx=px(3))
        self.leave_button = self.button(head, "", self.leave, quiet=True)
        self.leave_button.pack(side="right")

        self.pace = tk.Frame(tools, bg=PANEL)
        self.pace.pack(fill="x", pady=(px(8), 0))
        self.pace_text = self.label(self.pace, color=SOFT)
        self.pace_text.pack(side="left")
        self.seconds = self.entry(self.pace, width=5, size=10)
        self.seconds.bind("<Return>", lambda _: self.save_pace())
        self.seconds_after = self.label(self.pace, "seconds, for everyone", color=SOFT)
        self.seconds_save = self.button(self.pace, "Save", self.save_pace, main=True)
        self.pace_shown = None

        self.host_bar = tk.Frame(tools, bg=PANEL)
        self.button(self.host_bar, "Start all", lambda: self.change(action="all", enabled=True),
                    main=True).pack(side="left")
        self.button(self.host_bar, "Stop all", lambda: self.change(action="all", enabled=False)
                    ).pack(side="left", padx=px(4))
        self.hide_button = self.button(self.host_bar, "", lambda: self.change(
            action="hidden", hidden=not self.client.hidden), quiet=True)
        self.hide_button.pack(side="right")

        self.players_head = head = tk.Frame(lobby, bg=FELT)
        head.pack(fill="x", pady=(px(8), px(2)))
        self.count = self.label(head, size=12, bold=True, display=True)
        self.count.pack(side="left")
        self.fold = self.button(head, "", self.fold_tools, quiet=True)
        self.frame = tk.Frame(lobby, bg=FELT)
        self.frame.pack(fill="x")
        self.view = tk.Canvas(self.frame, bg=FELT, highlightthickness=0, width=px(self.wide - 18))
        self.bar = tk.Scrollbar(self.frame, command=self.view.yview)
        self.view.configure(yscrollcommand=self.bar.set)
        self.view.pack(side="left")
        self.list = tk.Frame(self.view, bg=FELT)
        self.view.create_window(0, 0, anchor="nw", window=self.list, width=px(self.wide - 18))
        self.list.bind("<Configure>", self.fit)
        self.root.bind("<MouseWheel>", self.wheel)
        self.waiting = self.label(lobby, color=SOFT, wraplength=px(self.wide))
        self.waiting.pack(anchor="w", pady=(px(6), 0))
        self.events = self.label(lobby, color=SOFT, size=9, wraplength=px(self.wide))
        self.events.pack(anchor="w", pady=(px(6), 0))

    def fold_tools(self):
        self.tools_open = not self.tools_open

    def build_settings(self, box):
        px = self.px
        box.columnconfigure(0, weight=1)
        self.label(box, "Server address").grid(row=0, column=0, sticky="w")
        self.site = self.entry(box, self.client.config.site, 30, 10)
        self.site.grid(row=1, column=0, sticky="ew")
        self.site.bind("<Return>", lambda _: self.save_site())
        self.button(box, "Save", self.save_site).grid(row=1, column=1, padx=(px(6), 0), sticky="ew")
        self.site_note = self.label(box, color=SOFT, size=9)
        self.site_note.grid(row=2, column=0, sticky="w")
        self.label(box, "Raw Accel folder").grid(row=3, column=0, sticky="w")
        self.folder = self.label(box, color=SOFT, size=9, wraplength=px(290))
        self.folder.grid(row=4, column=0, sticky="w")
        self.button(box, "Change", self.choose).grid(row=4, column=1, padx=(px(6), 0))

    def fit(self, _event=None):
        tall = self.list.winfo_reqheight()
        limit = self.rows_high
        self.view.configure(height=min(tall, limit), scrollregion=(0, 0, 1, tall))
        if tall > limit:
            self.bar.pack(side="right", fill="y")
        else:
            self.bar.pack_forget()
            self.view.yview_moveto(0)

    def wheel(self, event):
        if self.list.winfo_reqheight() > self.rows_high:
            self.view.yview_scroll(-1 if event.delta > 0 else 1, "units")

    # --- one player ---

    def add_row(self, pid):
        px = self.px
        row = tk.Frame(self.list, bg=FELT)
        row.pack(fill="x")
        line = tk.Frame(row, bg=FELT)
        line.pack(fill="x", pady=px(2))
        tk.Frame(row, bg=PANEL, height=1).pack(fill="x")
        row.pip = tk.Canvas(line, width=px(18), height=px(38), bg=FELT, highlightthickness=0)
        row.pip.shown = None
        row.pip.pack(side="left")
        row.toggle = self.button(line, "", lambda: self.change(
            action="set", id=pid, enabled=not row.player["enabled"]))
        row.toggle.config(width=7, font=("Segoe UI", 9), padx=px(4))
        row.remove = self.button(line, "", lambda: self.remove(pid), quiet=True)
        row.remove.config(width=7, font=("Segoe UI", 9))
        row.now = self.label(line, size=15, color=YELLOW, bold=True, display=True)
        row.now.pack(side="right", padx=(px(4), px(6)))
        who = tk.Frame(line, bg=FELT, height=px(38))
        who.pack_propagate(False)
        who.pack(side="left", fill="x", expand=True)
        row.name = self.label(who, size=12, bold=True, display=True, pady=0)
        row.name.pack(anchor="w")
        row.state = self.label(who, size=9, pady=0)
        row.state.pack(anchor="w")
        row.sure = 0
        self.rows[pid] = row
        return row

    def show_row(self, p, host):
        row = self.rows.get(p["id"]) or self.add_row(p["id"])
        row.player = p
        speed, state = self.client.speed_of(p), p["state"]
        if state == "normal" and p["enabled"]:
            state = "running" if speed != p["applied"] else "starting"
        text, color, shape = STATES.get(state, (state, SOFT, "ring"))
        self.draw_pip(row.pip, color, shape)
        if p["outdated"] and not p["you"]:  # yours is said at the bottom of the window
            text += ", old version"
        tags = [t for t, yes in (("you", p["you"]), ("host", p["host"])) if yes]
        name = p["name"] if len(p["name"]) < 17 else p["name"][:16] + "…"
        row.name.config(text=name)
        row.state.config(text=text + (f" ({', '.join(tags)})" if tags else ""), fg=color)
        row.now.config(text=f"{speed:.2f}x" if speed and state == "running" else "")
        if host and not row.toggle.winfo_manager():
            row.toggle.pack(side="right", before=row.now)
            row.remove.pack(side="right", before=row.toggle)
        # The space is kept beside your own name, so the speeds line up.
        row.remove.config(text="" if p["you"] else "Sure?" if time.monotonic() < row.sure else "Remove",
                          state="disabled" if p["you"] else "normal")
        row.toggle.config(text="Turn off" if p["enabled"] else "Turn on")

    def draw_pip(self, pip, color, shape):
        if pip.shown == (color, shape):
            return
        pip.shown = color, shape
        pip.delete("all")
        r, x, y = self.px(4), self.px(6), self.px(19)
        if shape == "diamond":
            r = self.px(5)
            pip.create_polygon(x, y - r, x + r, y, x, y + r, x - r, y, fill=color)
        elif shape == "square":
            pip.create_rectangle(x - r, y - r, x + r, y + r, fill=color, outline="")
        else:
            pip.create_oval(x - r, y - r, x + r, y + r, outline=color, width=self.px(2),
                            fill=color if shape == "dot" else FELT)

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
        self.root.clipboard_append(self.code_shown)
        self.copy_button.config(text="Copied")
        self.root.after(1500, lambda: self.copy_button.config(text="Copy"))

    def show_settings(self):
        if self.settings.winfo_manager():
            self.settings.pack_forget()
        else:
            self.settings.pack(side="bottom", fill="x", pady=(self.px(8), 0))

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
                self.root.after(1500, self.meter.settle, action[1])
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
        color = {"error": CORAL, "running": GREEN, "paused": YELLOW}.get(key, INK)
        self.headline.config(text="Closing" if self.closing else headline, fg=color)
        detail = "Restoring your normal speed." if self.closing else detail
        self.detail.config(text=detail)
        self.swap(self.detail, bool(detail), anchor="w", before=self.drain)
        self.pause.config(text=f"{'Resume' if client.paused else 'Pause'} ({client.config.hotkey.title()})",
                          state="normal" if in_lobby else "disabled",
                          bg=YELLOW if client.paused else RAISED, fg=FELT if client.paused else INK)
        self.swap(self.home, not in_lobby)
        self.swap(self.lobby, in_lobby)
        for b in (self.join_button, self.create_button):
            b.config(state="disabled" if self.busy else "normal")
        players = lobby["players"] if lobby else []
        me = next((p for p in players if p["you"]), None)
        running = client.runner.status.state == "running"
        speed = client.runner.status.multiplier
        if me and running:
            speed = client.speed_of(me) or speed
        secret = in_lobby and client.hidden and running
        self.show_speed(None if secret else speed, running, headline, color,
                        client.countdown() if key in ("running", "normal") and not self.closing else None)
        self.meter.allow_editing(host and bool(lobby))
        self.meter.show(lobby and lobby["min"], lobby and lobby["max"], None if secret else speed)
        self.swap(self.limits, bool(lobby), fill="x", after=self.meter)
        if lobby:
            self.limits_text.config(text="Range for everyone" + (". Drag the ends to change it." if host else ""))
            self.show_range(*self.meter.range())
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

    def show_range(self, low, high):
        self.limits_shown.config(text=f"{low:.2f}x to {high:.2f}x")

    def show_speed(self, speed, running, headline, color, countdown):
        """The number and the countdown, in the window and the mini one."""
        text = f"{speed:.2f}x" if speed else "Hidden"
        for label, size in ((self.big, 52), (self.small_big, 32)):
            label.config(text=text, fg=SOFT if not speed else YELLOW if running else INK,
                         font=(self.face, size if speed else size // 2, "bold"))
        left, share = countdown or (0, 0)
        seconds = f"{math.ceil(left)} s" if countdown else ""
        self.left.config(text=f"Changes in {seconds}" if countdown else "")
        self.small_left.config(text=seconds or headline, fg=SOFT if countdown else color)
        for bar in (self.drain, self.small_drain):
            bar.show(share)

    def show_version(self):
        mine = self.client.version
        text = f"Version {mine}" if mine else ""
        if self.needs_installer:
            text = "This version can't update itself any further."
        elif self.gave_up:
            text += ". The newest one wouldn't start on this PC, so this is the one before it."
        elif mine and self.client.newest > mine:
            text += ". A newer one is out: quit and open the app to get it."
        self.version.config(text=text)
        self.swap(self.get, self.needs_installer, side="bottom", pady=(self.px(8), 0))

    def show_lobby(self, lobby, players, host):
        self.code_shown = lobby["code"] if lobby else self.client.config.code.upper()
        for tile, letter in zip(self.tiles, self.code_shown.ljust(6)):
            tile.config(text=letter)
        self.leave_button.config(text="Leave lobby" if not host else "End for all?"
                                 if time.monotonic() < self.sure else "End lobby")
        self.swap(self.host_bar, host, fill="x", pady=(self.px(8), 0))
        self.swap(self.fold, host, side="right")
        self.fold.config(text="Hide host tools" if self.tools_open else "Host tools")
        self.swap(self.tools, self.tools_open or not host, fill="x", before=self.players_head)
        self.count.config(text=f"{len(players)} player{'s' if len(players) != 1 else ''}" if lobby else "")
        self.hide_button.config(text="Show speeds" if self.client.hidden else "Hide speeds")
        self.show_pace(lobby["interval"] if lobby else None, host)
        self.clear_rows({p["id"] for p in players})
        for p in players:
            self.show_row(p, host)
        waiting = ("Getting the lobby…" if not lobby else
                   "Share the join code. Players appear here as they join." if len(players) < 2 else "")
        self.waiting.config(text=waiting)
        self.swap(self.waiting, bool(waiting), anchor="w", pady=(self.px(6), 0), before=self.events)
        self.events.config(text="\n".join(
            f"{time.strftime('%H:%M', time.localtime(at))}  {name} {what}"
            for at, name, what in (lobby["events"][:3] if lobby else [])))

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
