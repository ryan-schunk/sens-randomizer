"""Restores the original settings if the app dies without doing it.

Holds the read end of a pipe whose other end only the app has. When the app goes
away for any reason the pipe closes; if this session's marker is still there,
the app did not restore, so this does. Then it tells the lobby, if there is one.
"""
import logging
import subprocess
import sys
import time
from pathlib import Path

from .client import report_killed
from .core import Store, restore, writer_for_restore

GRACE_SECONDS = 3  # lets a write that was under way when the app died finish


def spawn(store, session):
    if getattr(sys, "frozen", False):  # installed: a console twin of the app
        command = [str(Path(sys.executable).with_name("SensRandGuard.exe"))]
        return _popen(command + [str(store.dir), session], Path(sys.executable).parent)
    python = Path(sys.executable)
    if python.name.lower() == "pythonw.exe":  # it may start without a usable stdin
        python = python.with_name("python.exe")
    return _popen([str(python), "-m", "sensrand.guardian", str(store.dir), session],
                  Path(__file__).resolve().parent.parent)


def _popen(command, cwd):
    return subprocess.Popen(
        command, cwd=cwd, stdin=subprocess.PIPE,
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def main():
    store, session = Store(sys.argv[1]), sys.argv[2]
    logging.basicConfig(filename=store.dir / "guardian.log", level=logging.INFO,
                        format="%(asctime)s %(message)s")
    sys.stdin.buffer.read()
    restore_if_needed(store, session)
    try:
        report_killed(store, session)
    except Exception:
        logging.exception("could not tell the lobby")


def restore_if_needed(store, session):
    if store.read_marker() is None:
        return
    time.sleep(GRACE_SECONDS)
    if (store.read_marker() or {}).get("session") != session:
        return
    logging.info("app ended without restoring; restoring now")
    try:
        restore(store, writer_for_restore(store), attempts=3)
        logging.info("restored")
    except Exception:
        logging.exception("restore failed")


if __name__ == "__main__":
    main()
