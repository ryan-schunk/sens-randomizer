"""Stands in for Raw Accel's writer.exe: one argument, exit 0 or 1.

driver.json plays the driver's memory, writes.log its history and times.log when each
write took effect. A file named mode makes it fail, hang, or wait like the real driver.
"""
import json
import sys
import time
from pathlib import Path

here = Path(__file__).parent
mode = (here / "mode").read_text() if (here / "mode").exists() else ""
if mode == "hang":
    time.sleep(60)
if mode == "fail" or len(sys.argv) != 2:
    sys.exit(1)
text = Path(sys.argv[1]).read_text(encoding="utf-8-sig")
settings = json.loads(text)
if any(p["Output DPI"] == 0 for p in settings["profiles"]):
    sys.exit(1)
time.sleep(1 if mode == "wait" else 0.05)
now = time.time()
(here / "driver.json").write_text(text, encoding="utf-8")
with open(here / "writes.log", "a") as f:
    f.write(f"{settings['profiles'][0]['Output DPI']}\n")
with open(here / "times.log", "a") as f:
    f.write(f"{now}\n")
