# pyinstaller packaging/sensrand.spec  (run from the repo root, on Windows)
# A plain folder, never one self-unpacking file, and no UPX: antivirus dislikes both.
import importlib.util
import os
import sys
from PyInstaller.utils.hooks import collect_submodules
from PyInstaller.utils.win32.versioninfo import (
    FixedFileInfo, StringFileInfo, StringStruct, StringTable, VarFileInfo, VarStruct, VSVersionInfo)
root = os.path.dirname(SPECPATH)


def exe(analysis, name, about, console):
    details = {"CompanyName": "ryanschunk.com", "FileDescription": about, "FileVersion": "1.0.0.0",
               "InternalName": name, "OriginalFilename": name + ".exe",
               "ProductName": "Sensitivity Randomizer", "ProductVersion": "1.0.0.0"}
    version = VSVersionInfo(
        ffi=FixedFileInfo(filevers=(1, 0, 0, 0), prodvers=(1, 0, 0, 0)),
        kids=[StringFileInfo([StringTable("040904B0", [StringStruct(*d) for d in details.items()])]),
              VarFileInfo([VarStruct("Translation", [1033, 1200])])])
    return EXE(PYZ(analysis.pure), analysis.scripts, exclude_binaries=True, name=name,
               console=console, upx=False, icon=os.path.join(SPECPATH, "icon.ico"), version=version)


# sensrand/ goes in as one signed file (see launcher.py), the same as an update. It is
# still analysed, for what it imports. The rest of Python's library goes in too, so an
# update can use a module today's version doesn't.
SKIP = {"antigravity", "ensurepip", "idlelib", "lib2to3", "test", "this", "turtle", "turtledemo", "venv"}
library = []
for name in sorted(sys.stdlib_module_names - SKIP):
    if not name.startswith("_") and importlib.util.find_spec(name):
        library += collect_submodules(name, filter=lambda m: ".test" not in m) or [name]


def analyse(script, *parts):
    a = Analysis([script], pathex=[root], hiddenimports=[*library, *parts],
                 datas=[(os.path.join(root, "build", "builtin.app"), ".")])
    a.pure = [m for m in a.pure if m[0].split(".")[0] != "sensrand"]
    return a


app = analyse("app_main.py", "sensrand.tray", "pystray._win32")
guard = analyse("guard_main.py", "sensrand.guardian", "sensrand.restore")
COLLECT(exe(app, "SensRand", "Sensitivity Randomizer", False),
        exe(guard, "SensRandGuard", "Sensitivity Randomizer: restores mouse speed", True),
        app.binaries, app.datas, guard.binaries, guard.datas, upx=False, name="SensRand")
