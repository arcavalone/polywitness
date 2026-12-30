"""Build an unpack-and-run directory on the target OS."""

import argparse
import hashlib
import shutil
import struct
import subprocess
import sys
from importlib.metadata import distribution
from pathlib import Path

import insights_assets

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


def insights_data(root):
    """Ship only the exact files served by the desktop handler."""
    files = insights_assets.export_files(root)
    notice = root / "THIRD-PARTY-NOTICES.txt"
    if (
        not notice.is_file()
        or notice.resolve() != notice.absolute()
        or not notice.stat().st_size
        or notice.stat().st_size > 4 * 1024 * 1024
    ):
        raise RuntimeError("Include THIRD-PARTY-NOTICES.txt in the mobile web export.")
    script = next(body for _, mime, body in files.values() if mime == "text/javascript")
    expected = "Script SHA-256 " + hashlib.sha256(script).hexdigest()
    if expected not in notice.read_text(encoding="utf-8").splitlines()[:2]:
        raise RuntimeError("Rebuild the web export and its matching notices.")
    args = []
    for path, _, _ in files.values():
        destination = Path("mobile/dist") / path.parent.relative_to(root)
        args.extend(["--add-data", f"{path}:{destination.as_posix()}"])
    return args, notice


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--insights", action="store_true", help="include the local mobile web export"
    )
    args = parser.parse_args()
    assets, notice_file = insights_data(insights_assets.DIST) if args.insights else ([], None)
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
            *assets,
            "apps/desktop.py",
        ],
        check=True,
        cwd=ROOT,
    )
    out = ROOT / "dist"
    notices = out / "Polywitness" / "licenses"
    notices.mkdir(exist_ok=True)
    if notice_file is not None:
        shutil.copyfile(notice_file, notices / "THIRD-PARTY-NOTICES.txt")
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
        launchers = [("Demo", "--demo"), ("Start with update check", "--check-updates")]
        if args.insights:
            launchers.extend(
                [
                    ("Insights demo", "--insights --demo"),
                    ("Insights workspace demo", "--insights --demo --workspace"),
                    ("Insights", "--insights"),
                ]
            )
        for name, flag in launchers:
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
