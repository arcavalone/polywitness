"""Scan the working tree, packaged contents and staged bytes."""

import os
import re
import subprocess
import tarfile
import unittest
import zipfile
from pathlib import Path
from urllib.parse import urlsplit

from tests import FLAGS

ROOT = Path(__file__).resolve().parents[1]
LEAD = {"SPEC.md", "STATUS.md"}
LOCAL = "." + "scrub-private.txt"
MARKER = "deployed" + ".sha256"
HOSTS = set(
    [
        "external-api-read.kalshi.com",
        "polymarket.com",
        "clob.polymarket.com",
        "gamma-api.polymarket.com",
        "data-api.polymarket.com",
        "ws-subscriptions-clob.polymarket.com",
        "docs.polymarket.com",
        "polymarket-upload.s3.us-east-2.amazonaws.com",
        "api.hyperliquid.xyz",
        "api.mainnet-beta.solana.com",
        "github.com",
        "www.w3.org",
        "127.0.0.1",
        "localhost",
        "tape",
    ]
)
# Hosts that a document may link to. No code may name them.
LINKS = {"app.hyperliquid.xyz"}
FILES = re.compile(r"(?i)(?:^|/)\.env[^/]*$|\.(sqlite|db|pem|key|log)$")
PATTERNS = {
    "number": r"\d{20,}",
    "path": r"(?i)(?:[a-z]:)?[\\/]users[\\/]|/(?:home/[\w.-]+|root/|opt/)",
    "tag": r"\b[A-Z]{2,6}-[A-Z]{1,3}-\d+-[A-Z]+\b",
}
SOURCE = {
    "library": r"(?i)\b(?:from|import)\s+(?:py_clob_client|eth_account|web3|ccxt|py_order_utils|eth_keys|polymarket_client)",
    "credential": r"(?i)(?:private_?key|api_?secret|passphrase)",
    "endpoint": r"(?i)/(?:(?:cancel|order)s?(?:[-_/]|[?'\x22]|\b))",
    "verb": r"""(?i)['"](put|delete|patch|post|head|options|trace|connect)['"]""",
}

# The phone page sends everything through this one line.
PHONE_FETCH = "return fetch(path, {method: 'POST', ...options});"


def git(*args, data=None):
    # On Windows, restoring patch.dict(os.environ, ...) can remove empty
    # values from the native process environment. Git needs them, including
    # deliberately empty GIT_CONFIG_VALUE entries. Pass the full mapping.
    return subprocess.check_output(
        ["git", *args], cwd=ROOT, input=data, creationflags=FLAGS, env=os.environ.copy()
    )


def entries():
    if (ROOT / ".git").exists():
        return git("ls-files", "-co", "--exclude-standard", "-z").decode().split("\0")[:-1]
    return [
        p.relative_to(ROOT).as_posix()
        for p in ROOT.rglob("*")
        if p.is_file()
        and not set(p.parts)
        & {".git", ".venv", "__pycache__", ".ruff_cache", ".scratch", "dist", LOCAL}
    ]


def violations(name, raw, extra=()):
    if MARKER in name.lower() or FILES.search(name) or Path(name).name == LOCAL:
        yield "filename"
        return
    text = name + "\n" + raw.decode("utf8", "replace")
    if MARKER in text.lower():
        yield "marker"
    for match in re.finditer(
        r"(?i)(?<![a-f\d])(?:0x)?([a-f\d]{64}|[a-f\d]{40})(?![a-f\d])", text
    ):
        if any(c != "0" for c in match[1][:-4]):
            yield "hex"
    text = re.sub(r"(?i)(?<![a-f\d])0x(?:0{60}|0{36})[a-f\d]{4}(?![a-f\d])", "", text)
    for label, pattern in PATTERNS.items():
        if re.search(pattern, text):
            yield label
    for ip in re.findall(r"(?<!\d)(?:\d{1,3}\.){3}\d{1,3}(?!\d)", text):
        if ip not in ("127.0.0.1", "0.0.0.0"):
            yield "ip"
    for link in re.findall(r"""(?i)\b[a-z][\w+.-]*://[^\s'"<>]+""", text):
        host = urlsplit(link).hostname
        if host not in HOSTS and not (name.endswith(".md") and host in LINKS):
            yield "host"
    if name.startswith("src/") or "/polywitness/" in "/" + name:
        for label, pattern in SOURCE.items():
            if label == "verb":
                lines = text.splitlines()
                if name.endswith("polywitness/web/static/phone.js"):
                    sent = [i for i, line in enumerate(lines) if line.strip() == PHONE_FETCH]
                    if sent:
                        del lines[sent[0]]
                for line in lines:
                    if re.search(pattern, line) and not (
                        re.search(r"""['"]POST['"]""", line)
                        and ("url in POSTS" in line or "startsWith('collect/')" in line)
                    ):
                        yield label
            elif re.search(pattern, text):
                yield label
    for pattern in extra:
        if re.search(pattern, text):
            yield "private"


def own_text(name, raw, readme):
    """Drop the description a build copies from README.md, which is scanned as itself."""
    lines = raw.replace(b"\r\n", b"\n")
    head, _, body = lines.partition(b"\n\n")
    built = name.endswith((".dist-info/METADATA", "/PKG-INFO"))
    return head if built and body.strip() == readme.strip() else raw


def scan(release=False):
    private = Path(os.getenv("POLYWITNESS_SCRUB_EXTRA", ROOT / LOCAL))
    extra = []
    if private.exists():
        extra = [
            s
            for s in private.read_text(encoding="utf8").splitlines()
            if s and not s.startswith("#")
        ]
    else:
        print("PRIVATE TERMS NOT CHECKED")
    problems = {}
    readme = (ROOT / "README.md").read_bytes().replace(b"\r\n", b"\n")

    def check(name, data):
        errors = set(violations(name, own_text(name, data, readme), extra))
        if errors:
            problems[name] = sorted(errors)

    for name in entries():
        if release or name not in LEAD:
            check(name, b"" if FILES.search(name) else (ROOT / name).read_bytes())
    for archive in (ROOT / "dist").glob("*"):
        if archive.suffix == ".whl":
            with zipfile.ZipFile(archive) as wheel:
                for name in wheel.namelist():
                    check(name, b"" if FILES.search(name) else wheel.read(name))
        elif archive.name.endswith(".tar.gz"):
            with tarfile.open(archive) as dist:
                for item in dist:
                    if item.isfile():
                        check(
                            item.name,
                            b"" if FILES.search(item.name) else dist.extractfile(item).read(),
                        )
    return problems


class Hygiene(unittest.TestCase):
    @unittest.skipUnless((ROOT / ".git").exists(), "source export")
    def test_git_keeps_explicit_empty_overrides(self):
        from unittest.mock import patch

        index = int(os.environ.get("GIT_CONFIG_COUNT", "0"))
        values = {
            "GIT_CONFIG_COUNT": str(index + 1),
            f"GIT_CONFIG_KEY_{index}": "test.empty",
            f"GIT_CONFIG_VALUE_{index}": "",
        }
        with patch.dict(os.environ, values):
            self.assertEqual(git("config", "--get", "test.empty").strip(), b"")

    def test_era_once(self):
        self.assertEqual(
            sum(
                p.read_text(encoding="utf8").count("1777377600")
                for p in (ROOT / "src").rglob("*.py")
            ),
            1,
        )

    def test_tree(self):
        self.assertEqual(scan(os.getenv("POLYWITNESS_RELEASE") == "1"), {})

    @unittest.skipUnless((ROOT / ".git").exists(), "source export")
    def test_release_control(self):
        self.assertTrue(git("check-ignore", LOCAL))
        self.assertNotIn(LOCAL, entries())
        self.assertEqual(set(scan(True)), LEAD.intersection(entries()))

    @unittest.skipUnless((ROOT / ".git").exists(), "source export")
    def test_index(self):
        names = git("ls-files", "-z").decode().split("\0")[:-1]
        names = [n for n in names if not FILES.search(n)]
        blobs = git("cat-file", "--batch", data="".join(":" + n + "\n" for n in names).encode())
        for name in names:
            header, _, rest = blobs.partition(b"\n")
            length = int(header.split()[-1])
            body, blobs = rest[:length], rest[length + 1 :]
            if b"\0" not in body:
                self.assertNotIn(b"\r", body, name)

    def test_controls(self):
        for value in [
            "a" * 40,
            "f" * 64,
            "1" * 20,
            "1.2." + "3.4",
            "/ho" + "me/guest",
            MARKER,
            "https" + "://outside.invalid",
            "AB-" + "CD-1-E",
            "/or" + "der",
            "'PUT'",
        ]:
            self.assertTrue(list(violations("src/a.py", value.encode())), value)
        script = "src/polywitness/web/static/phone.js"
        for name in (script, "polywitness/web/static/phone.js"):
            self.assertFalse(list(violations(name, PHONE_FETCH.encode())))
        for name, line in (
            (script, PHONE_FETCH + "\n" + PHONE_FETCH),
            (script, PHONE_FETCH.replace("POST", "PUT")),
            (script, PHONE_FETCH.replace("path", "'other'")),
            ("src/polywitness/web/static/other.js", PHONE_FETCH),
        ):
            self.assertIn("verb", list(violations(name, line.encode())), line)
        terms = ("https" + "://app.hyperliquid.xyz/terms").encode()
        self.assertFalse(list(violations("README.md", terms)))
        for name in ("src/a.py", "src/a.html", "tests/a.py"):
            self.assertEqual(list(violations(name, terms)), ["host"])
        for name in ("a-1.dist-info/METADATA", "a-1/PKG-INFO", "a-1/src/a.egg-info/PKG-INFO"):
            built = b"Name: a\n\n" + terms + b"\n"
            for raw in (built, built.replace(b"\n", b"\r\n")):
                self.assertEqual(own_text(name, raw, terms), b"Name: a")
            for raw in (terms + b"\n\n" + terms, built + b"more", b"Name: a\n" + terms):
                self.assertIn("host", violations(name, own_text(name, raw, terms)))
        self.assertEqual(own_text("a-1/src/a.py", built, terms), built)
        self.assertFalse(list(violations("file", ("0x" + "0" * 60 + "aa11").encode())))
