"""One-step restore, for when the app is gone: run restore.bat."""
import sys

from .core import AppLock, RandomizerError, Store, default_state_dir, restore, writer_for_restore


def main(store=None):
    store = store or Store(default_state_dir())
    lock = AppLock(store.lock)
    app_open = not lock.acquire()
    try:
        # A running app still needs its marker, so leave that in place.
        restore(store, writer_for_restore(store), clear=not app_open)
    except RandomizerError as e:
        print(f"NOT restored: {e}")
        print("Fallback: open Raw Accel and click Apply, or restart the PC.")
        return 1
    finally:
        lock.close()
    print("Original Raw Accel settings restored.")
    if app_open:
        print("The randomizer is still open and may change them again. Close it.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
