"""Writes the settings.json that Raw Accel's own window would save on Apply:
no acceleration, normal speed. Usage: default_settings.py <file>"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from tests.helpers import make_settings

settings = make_settings()
del settings["profiles"][1:]
Path(sys.argv[1]).write_text(json.dumps(settings, indent=2), encoding="utf-8")
