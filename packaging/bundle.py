"""Packs sensrand/ into the one file that the installer carries and the site hands out.
Usage: UPDATE_KEY=<private key, PEM> python packaging/bundle.py <version> <file> [<folder>]
The folder gets updates for smoke.py to try, so that it doesn't need the key."""
import io
import json
import os
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import launcher


def pack(version, key, runtime=launcher.RUNTIME, replace=()):
    """`replace` maps file names to other contents, for tests."""
    files = {f"sensrand/{p.name}": p.read_bytes() for p in sorted((ROOT / "sensrand").glob("*.py"))}
    files["about.json"] = json.dumps({"version": version, "runtime": runtime}).encode()
    files.update(replace)
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in files.items():
            z.writestr(zipfile.ZipInfo(name), data, zipfile.ZIP_DEFLATED)
    return sign(out.getvalue(), key) + out.getvalue()


def sign(data, key):
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "key.pem"
        path.touch(0o600)
        path.write_text(key)
        return subprocess.run(["openssl", "dgst", "-sha256", "-sign", str(path)],
                              input=data, stdout=subprocess.PIPE, check=True).stdout


def test_updates(version, key, folder):
    folder.mkdir()
    (folder / "good.bin").write_bytes(pack(version + 1, key))
    (folder / "broken.bin").write_bytes(pack(version + 2, key, replace={
        "sensrand/window.py": b"raise ImportError('broken on purpose')"}))
    forged = bytearray(pack(version + 3, key))
    forged[100] ^= 1
    (folder / "forged.bin").write_bytes(forged)
    (folder / "newer.bin").write_bytes(pack(version + 4, key))


if __name__ == "__main__":
    data = pack(int(sys.argv[1]), os.environ["UPDATE_KEY"])
    launcher.check_signature(data)  # the key must be the one installed apps expect
    Path(sys.argv[2]).write_bytes(data)
    if len(sys.argv) > 3:
        test_updates(int(sys.argv[1]), os.environ["UPDATE_KEY"], Path(sys.argv[3]))
    print(f"Version {sys.argv[1]}, {len(data)} bytes")
