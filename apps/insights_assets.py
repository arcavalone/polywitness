"""Allow only the current local Expo web entry, its script and its app icon."""

import re
from pathlib import Path

DIST = Path(__file__).resolve().parent / "mobile/dist"
SCRIPT = re.compile(
    rb'<script\s+src="(/_expo/static/js/web/index-[0-9a-f]{32}\.js)" defer></script>'
)
ICON = re.compile(r"icon\.[0-9a-f]{32}\.png")


def export_files(root):
    """Map fixed browser routes to (source, media type, bounded snapshot)."""
    assets = {}

    def read(route, path, mime, limit):
        if not path.is_file() or path.resolve() != path.absolute():
            raise ValueError("Build the local mobile web export before using --insights.")
        with path.open("rb") as file:
            body = file.read(limit + 1)
        if not 0 < len(body) <= limit:
            raise ValueError("Unexpected file size in the mobile web export.")
        assets[route] = path, mime, body
        return body

    html = read("/insights", root / "index.html", "text/html", 64 * 1024)
    scripts = SCRIPT.findall(html)
    if len(scripts) != 1 or html.lower().count(b"<script") != 1:
        raise ValueError("Expected a single local Expo web script in index.html.")
    route = scripts[0].decode("ascii")
    read(route, root / route[1:], "text/javascript", 8 * 1024 * 1024)
    icons = root / "assets/assets"
    if icons.is_dir():
        if icons.resolve() != icons.absolute():
            raise ValueError("Unexpected icon directory in the mobile web export.")
        for path in icons.iterdir():
            if ICON.fullmatch(path.name):
                if len(assets) > 2:
                    raise ValueError("Rebuild the mobile web export with a single app icon.")
                read("/assets/assets/" + path.name, path, "image/png", 256 * 1024)
    return assets
