"""One-time setup for a trusted source checkout, then run the local app."""

import os
import subprocess
import sys
import venv
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ENV = ROOT / ".scratch" / "venv"


SOCKETS = "15.0.1"


def main():
    if sys.version_info < (3, 14):
        sys.exit("Polywitness requires Python 3.14 or newer.")
    exe = ENV / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    if not exe.exists():
        venv.create(ENV, with_pip=True)
    if subprocess.run(
        [exe, "-I", "-m", "pip", "--version"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    ).returncode:
        sys.exit(
            "Setup incomplete. Rename .scratch/venv in this checkout and start again with Python 3.14 including pip."
        )
    if subprocess.run(
        [
            exe,
            "-I",
            "-c",
            f"import importlib.metadata as m; exit(int(m.version('websockets') != '{SOCKETS}'))",
        ],
        stderr=subprocess.DEVNULL,
    ).returncode:
        print(f"Installing websockets {SOCKETS} in the app environment.")
        subprocess.run(
            [
                exe,
                "-I",
                "-m",
                "pip",
                "install",
                "--only-binary=:all:",
                f"websockets=={SOCKETS}",
            ],
            check=True,
        )
    os.environ["PYTHONPATH"] = str(ROOT / "src")
    os.environ["PYTHONNOUSERSITE"] = "1"
    command = [str(exe), str(ROOT / "apps" / "desktop.py"), *sys.argv[1:]]
    if os.name != "nt":
        os.execv(exe, command)
    try:
        return subprocess.call(command)
    except KeyboardInterrupt:
        return 0


if __name__ == "__main__":
    sys.exit(main())
