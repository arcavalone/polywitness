"""Local stdio launcher. No listener or background collection."""

import argparse
import os
import re
import sys
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--node", type=Path, required=True, help="Absolute path to Node.js 22.18+"
    )
    parser.add_argument("--home", type=Path, help="Absolute Polywitness data directory")
    parser.add_argument(
        "--recording",
        action="append",
        default=[],
        metavar="NAME=PATH",
        help="Owner-configured local recording. Repeat for more directories.",
    )
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[2]
    sys.path[:0] = [str(root / "src"), str(root / "apps")]
    from polywitness.mcp import server
    from polywitness.paths import home
    from research_mcp.catalog import TOOLS
    from research_mcp.engine import Engine
    from research_mcp.service import Research

    data = args.home or home()
    if not data.is_absolute():
        parser.error("Expected an absolute Polywitness data directory.")
    # The existing read-only replay-index lookup also calls paths.home(). Keep
    # that lookup under the same owner-selected root in a minimal stdio host.
    os.environ["POLYWITNESS_HOME"] = str(data)
    paths = {}
    for item in args.recording:
        alias, _, raw = item.partition("=")
        if (
            not re.fullmatch(r"[A-Za-z0-9_-]{1,48}", alias)
            or alias in paths
            or not Path(raw).is_absolute()
        ):
            parser.error("Expected a unique recording alias and absolute path.")
        paths[alias] = Path(raw)
    if len(set(paths) | {"default"}) > 8:
        parser.error("Specify at most eight recordings including the default.")
    service = Research(data, Engine(args.node), paths)
    sys.stdout.reconfigure(encoding="utf-8", newline="\n")
    # The CLI server owns a process-local catalog. Do not modify the packaged CLI.
    server.TOOLS = TOOLS
    return server.run(service)


if __name__ == "__main__":
    raise SystemExit(main())
