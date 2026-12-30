"""Run the shipped Insights calculations. Never evaluate interpolated input."""

import json
import os
import subprocess
from pathlib import Path

from polywitness.http import time_left

from .catalog import Problem

SCRIPT = Path(__file__).with_name("calc.mjs").resolve()


class Engine:
    def __init__(self, node):
        node = Path(node)
        if not node.is_absolute() or not node.is_file():
            raise ValueError("Supply an absolute path to Node.js 22.18+.")
        self.node = node.resolve()

    def __call__(self, method, **data):
        payload = json.dumps(
            dict(method=method, **data), allow_nan=False, separators=(",", ":")
        ).encode()
        if len(payload) > 4000000:
            raise Problem("Too much input for a single calculation.")
        try:
            proc = subprocess.run(
                [str(self.node), "--no-warnings", "--experimental-strip-types", str(SCRIPT)],
                input=payload,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                check=True,
                timeout=time_left(8),
                cwd=SCRIPT.parent,
                env={k: os.environ[k] for k in ("SYSTEMROOT", "WINDIR") if k in os.environ},
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            result = json.loads(proc.stdout)
        except (TimeoutError, subprocess.TimeoutExpired) as exc:
            raise TimeoutError from exc
        except (OSError, subprocess.SubprocessError, ValueError) as exc:
            raise Problem(
                "The local Insights engine failed. Check Node.js 22.18+ and the packaged app modules."
            ) from exc
        if "error" in result:
            raise Problem(result["error"])
        return result["ok"]
