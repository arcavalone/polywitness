import hashlib
import os
from pathlib import Path


def home(env=None):
    env = os.environ if env is None else env
    if env.get("POLYWITNESS_HOME"):
        return Path(env["POLYWITNESS_HOME"]).expanduser()
    root = env.get("LOCALAPPDATA") if os.name == "nt" else None
    return (
        Path(root or env.get("XDG_DATA_HOME") or Path.home() / ".local" / "share")
        / "polywitness"
    )


def replay_cache(recording, configured=None):
    if configured:
        return Path(configured)
    # Separate recordings can contain different data for the same UTC hour.
    canonical = os.path.normcase(Path(recording).resolve())
    key = hashlib.sha256(os.fsencode(canonical)).hexdigest()
    return home() / "replay-index" / key
