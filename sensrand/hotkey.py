"""A system-wide hotkey through Win32 RegisterHotKey."""
import sys
import threading

MODIFIERS = {"alt": 1, "ctrl": 2, "shift": 4, "win": 8}
MOD_NOREPEAT = 0x4000
WM_HOTKEY = 0x0312


def parse_hotkey(text):
    """'ctrl+alt+f9' -> (modifier flags, virtual-key code)"""
    *mods, key = [part.strip().lower() for part in text.split("+")]
    flags = 0
    for mod in mods:
        if mod not in MODIFIERS:
            raise ValueError(f"unknown modifier {mod!r} in hotkey {text!r}")
        flags |= MODIFIERS[mod]
    if len(key) == 1 and key.isascii() and key.isalnum():
        if not flags:
            raise ValueError("a letter or digit hotkey needs ctrl, alt, shift or win")
        return flags, ord(key.upper())
    if key[:1] == "f" and key[1:].isdecimal() and 1 <= int(key[1:]) <= 24:
        return flags, 0x6F + int(key[1:])
    raise ValueError(f"unknown key {key!r} in hotkey {text!r}")


def listen(text, callback):
    """Call callback on each press. Returns an error message, or '' if active."""
    try:
        flags, vk = parse_hotkey(text)
    except ValueError as e:
        return f"Hotkey off: {e}"
    if sys.platform != "win32":
        return "Hotkey off: only works on Windows"
    import ctypes
    from ctypes import wintypes
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    ready, problem = threading.Event(), []

    def pump():
        # The messages go to the thread that registered, so do both here.
        if not user32.RegisterHotKey(None, 1, flags | MOD_NOREPEAT, vk):
            problem.append(f"Hotkey off: {text} is already used by another program")
        ready.set()
        msg = wintypes.MSG()
        while not problem and user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            if msg.message == WM_HOTKEY:
                callback()

    threading.Thread(target=pump, name="hotkey", daemon=True).start()
    ready.wait(5)
    return problem[0] if problem else ""
