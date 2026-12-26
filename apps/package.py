"""Build an unpack-and-run directory on the target OS."""

import hashlib
import shutil
import struct
import subprocess
import sys
from importlib.metadata import distribution
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def windows_icon():
    """Wrap the existing app PNG without resampling it."""
    png = (ROOT / "apps/phone/192.png").read_bytes()
    size = struct.unpack(">II", png[16:24])
    if size != (192, 192):
        raise ValueError("Unexpected icon dimensions")
    icon = ROOT / "build/Polywitness.ico"
    icon.parent.mkdir(exist_ok=True)
    icon.write_bytes(
        struct.pack("<HHHBBBBHHII", 0, 1, 1, *size, 0, 0, 1, 32, len(png), 22) + png
    )
    return icon


def main():
    icon = ["--icon", str(windows_icon())] if sys.platform == "win32" else []
    subprocess.run(
        [
            sys.executable,
            "-m",
            "PyInstaller",
            "--noconfirm",
            "--onedir",
            *icon,
            "--specpath",
            "build",
            "--name",
            "Polywitness",
            "--paths",
            str(ROOT / "src"),
            "--add-data",
            f"{ROOT / 'src/polywitness/web/static'}:polywitness/web/static",
            "--add-data",
            f"{ROOT / 'LICENSE'}:.",
            "--add-data",
            f"{ROOT / 'apps/phone/192.png'}:phone",
            "--add-data",
            f"{ROOT / 'apps/phone/512.png'}:phone",
            "apps/desktop.py",
        ],
        check=True,
        cwd=ROOT,
    )
    out = ROOT / "dist"
    notices = out / "Polywitness" / "licenses"
    notices.mkdir(exist_ok=True)
    python = Path(sys.base_prefix)
    candidates = [
        python / "LICENSE.txt",
        python / "lib" / "python3.14" / "LICENSE.txt",
        python / "LICENSE",
    ]
    source = next((f for f in candidates if f.is_file()), None)
    if source is None:
        raise RuntimeError("Cannot package without the Python license")
    shutil.copyfile(source, notices / "Python.txt")
    for name, suffix in [
        ("websockets", "dist-info/LICENSE"),
        ("pyinstaller", "licenses/COPYING.txt"),
    ]:
        dist = distribution(name)
        notice = next(f for f in dist.files if str(f).endswith(suffix))
        shutil.copyfile(dist.locate_file(notice), notices / (name + ".txt"))
    bundle = out / "Polywitness"
    shutil.copyfile(ROOT / "docs/INSTALL-APPS.md", bundle / "Getting started.txt")
    if sys.platform == "win32":
        for name, flag in [("Demo", "--demo"), ("Start with update check", "--check-updates")]:
            (bundle / (name + ".cmd")).write_text(
                '@echo off\n"%~dp0Polywitness.exe" ' + flag + "\nif errorlevel 1 pause\n",
                encoding="ascii",
            )
    archive = Path(shutil.make_archive(str(out / "Polywitness"), "zip", out, "Polywitness"))
    with archive.open("rb") as handle:
        digest = hashlib.file_digest(handle, "sha256").hexdigest()
    archive.with_suffix(".sha256").write_text(f"{digest}  {archive.name}\n", encoding="ascii")


if __name__ == "__main__":
    main()
