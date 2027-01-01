import os
import posixpath
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import tomllib
import unittest
import zipfile
from importlib.resources import files
from pathlib import Path
from urllib.parse import unquote, urlsplit

from tests import FLAGS
from tests.test_hygiene import LOCAL, ROOT


def content(name):
    return (ROOT / name).read_text(encoding="utf8")


def links(markdown):
    for wrapped, bare in re.findall(
        r"(?:\]\(|^ {0,3}\[[^\]\n]+\]:)\s*(?:<([^>\n]+)>|([^\s)]+))",
        markdown,
        re.MULTILINE,
    ):
        yield wrapped or bare
    for link in re.findall(
        r"""<(?:a|img)\b[^>]*?\s(?:href|src)\s*=\s*("[^"]*"|'[^']*'|[^\s>]+)""",
        markdown,
        re.IGNORECASE,
    ):
        yield link.strip("\"'")


class Package(unittest.TestCase):
    def test_auto_index_warning_in_readme(self):
        title = "### Faster replay of live and closed hours"
        self.assertIn(title, content("README.md"))
        section = content("README.md").split(title, 1)[1]
        for phrase in (
            "processor time and disk space",
            "separately at low priority",
            "cache has a size limit",
            "oldest index files are removed",
            "Recordings are never removed",
            "--replay-index-mode manual",
            "--replay-index-mode off",
        ):
            self.assertIn(phrase, section)

    def test_wallet_diagnostics(self):
        doc = content("docs/ARCHITECTURE.md")
        self.assertIn("Walk 5 pins", doc)
        self.assertIn("conversion releases", doc)
        self.assertNotIn("Measurement placeholder", content("README.md"))

    def check_page(self, name, script, passed):
        result = subprocess.run(
            ["node", str(ROOT / "tests" / script)],
            input=content("src/polywitness/web/static/" + name).encode("utf8"),
            capture_output=True,
            timeout=60,
            creationflags=FLAGS,
        )
        if result.returncode and b"AssertionError [ERR_ASSERTION]" not in result.stderr:
            raise RuntimeError(result.stderr.decode("utf8", "replace"))
        self.assertEqual(result.returncode, 0, result.stderr.decode("utf8", "replace"))
        self.assertIn(passed, result.stdout)

    @unittest.skipUnless(shutil.which("node"), "Dashboard behavior checks use Node.js")
    def test_dashboard_order(self):
        self.check_page("index.html", "dashboard.cjs", b"Dashboard behavior passed")

    @unittest.skipUnless(shutil.which("node"), "Overview behavior checks use Node.js")
    def test_overview_order(self):
        self.check_page("overview.html", "overview.cjs", b"Overview behavior passed")

    @unittest.skipUnless(shutil.which("node"), "Kalshi behavior checks use Node.js")
    def test_kalshi_order(self):
        self.check_page("kalshi.html", "kalshi.cjs", b"Kalshi page behavior passed")

    def test_dashboard_design(self):
        design = content("docs/DESIGN.md")
        for phrase in (
            "quiet, local, read-only tool",
            "Energy, rhythm and motion are each 1 of 3",
            "Blue marks the desktop action and cash-flow line",
            "side by side when there is room to compare",
            "System sans-serif keeps labels legible and loads locally",
            "Marked net leads a local audit because it includes open shares",
            "wide eye mark",
            "stepped bid and ask",
        ):
            self.assertIn(phrase, design)

    def test_independence_notice(self):
        readme = content("README.md")
        notice = (
            "\n\n> Polywitness is an independent, open-source project for analyzing public "
            "Polymarket data. It is not affiliated with, endorsed by, or sponsored by "
            "Polymarket.\n\n[![CI]"
        )
        title, found, _ = readme.partition(notice)
        self.assertTrue(found, "The notice belongs between the header and the CI badge")
        self.assertRegex(
            title, r"\A# !\[Polywitness\. [^\]]+\]\(\S+/docs/images/header\.png\)\Z"
        )
        self.assertTrue((ROOT / "docs/images/header.png").is_file())
        page = content("src/polywitness/web/static/index.html")
        footer = page.partition("<footer>")[2].partition("</footer>")[0]
        self.assertIn("Cash floor assigns no value to open shares.", footer)
        self.assertTrue(
            footer.endswith(
                "<br>Independent open-source project. "
                "Not affiliated with or endorsed by Polymarket."
            )
        )

    def test_accounting_coverage(self):
        doc = content("README.md")
        self.assertNotIn("cannot model `CONVERSION`", doc)
        for term in (
            "walk 5",
            "combo_activity.json",
            "combo_positions.json",
            "events.json",
            "event_limit",
            "position_pnl",
            "C1",
            "C9",
        ):
            self.assertIn(term, doc)

    def test_claim_check_documentation(self):
        for name in ("README.md", "docs/ARCHITECTURE.md"):
            with self.subTest(document=name):
                self.assertIn(
                    "The dashboard, command line and MCP server accept a claim.", content(name)
                )

    def test_readme_file_links_are_absolute(self):
        for link in links(content("README.md")):
            with self.subTest(link=link):
                self.assertTrue(
                    link.startswith("#") or urlsplit(link).scheme,
                    f"Relative README link {link!r}",
                )

    def check_archive_links(self, members, read_text):
        for name in sorted(members):
            if not name.lower().endswith(".md"):
                continue
            for link in links(read_text(name)):
                url = urlsplit(link)
                if url.scheme or url.netloc or not url.path:
                    continue
                target = posixpath.normpath(
                    posixpath.join(posixpath.dirname(name), unquote(url.path))
                )
                with self.subTest(document=name, link=link):
                    self.assertTrue(target in members, f"{name} links to missing {target}")

    def test_source_archive_documents(self):
        documents = {"CHANGELOG.md", "SECURITY.md", "CONTRIBUTING.md"}
        self.assertTrue((ROOT / "MANIFEST.in").is_file())
        manifest = content("MANIFEST.in")
        included = {
            name
            for line in re.findall(r"^include[ \t]+(.+)$", manifest, re.MULTILINE)
            for name in line.split()
        }
        self.assertEqual(documents - included, set())
        self.assertIn("graft docs", manifest.splitlines())
        guide = content("docs/VERIFICATION.md")
        for target in ("tests/redgreen.py", ".github/workflows/ci.yml"):
            self.assertIn(
                "https://github.com/arcavalone/polywitness/blob/main/" + target, guide
            )

        documents.update(
            path.relative_to(ROOT).as_posix()
            for path in (ROOT / "docs").rglob("*")
            if path.is_file()
        )
        # Model the manifest even when the source distribution hasn't been built.
        self.assertIn("recursive-include tests *.py *.cjs", manifest.splitlines())
        self.assertFalse({"Dockerfile", "compose.yaml", ".github/workflows/ci.yml"} - included)
        expected = (
            included | documents | {"README.md", "LICENSE", "pyproject.toml", "MANIFEST.in"}
        )
        for pattern in (
            "src/polywitness/**/*.py",
            "src/polywitness/web/static/*",
            "tests/**/*.py",
            "tests/**/*.cjs",
        ):
            expected.update(
                path.relative_to(ROOT).as_posix()
                for path in ROOT.glob(pattern)
                if path.is_file()
            )
        self.check_archive_links(expected, content)
        for path in sorted((ROOT / "dist").glob("*.tar.gz")):
            with self.subTest(archive=path.name), tarfile.open(path, "r:gz") as archive:
                members = {
                    member.name.partition("/")[2]: member
                    for member in archive
                    if member.isfile()
                }
                self.assertEqual(expected - members.keys(), set())
                self.check_archive_links(
                    members,
                    lambda name: archive.extractfile(members[name]).read().decode("utf8"),
                )

    def test_historical_fee_documentation(self):
        doc = content("docs/ARCHITECTURE.md")
        self.assertIn(
            "The audit does not assume every Sports v2 fill moved on that date, "
            "so both coefficients are considered until the November change.",
            doc,
        )
        self.assertIn("and the [fee formula](https://docs.polymarket.com/trading/fees).", doc)

    def test_wallet_walk_documentation(self):
        doc = content("docs/ARCHITECTURE.md")
        with self.subTest(rule="closed positions"):
            self.assertIn("Both OPEN and CLOSED require a nonempty string `token_id`.", doc)
        with self.subTest(rule="sibling count after restart"):
            self.assertIn(
                "The restart subtracts that second's sibling count before replaying it.", doc
            )

    def test_conversion_limits_documentation(self):
        doc = content("README.md").split("**What the position rows cannot detect**", 1)[-1]
        self.assertIn("The conservation checks use per-question and per-event totals.", doc)
        self.assertIn("Offsetting errors across individual conversions can pass.", doc)

    def test_metadata(self):
        spec = tomllib.loads(content("pyproject.toml"))
        project = spec["project"]
        self.assertEqual(project["name"], "polywitness")
        self.assertEqual(project["license"], "MIT")
        self.assertEqual(project["license-files"], ["LICENSE"])
        self.assertIn("MIT License", content("LICENSE"))
        self.assertIn("Permission is hereby granted", content("LICENSE"))
        self.assertEqual(project["requires-python"], ">=3.14")
        self.assertIn("Programming Language :: Python :: 3.14", project["classifiers"])
        for classifier in project["classifiers"]:
            self.assertFalse(classifier.startswith("License ::"), classifier)
        self.assertNotRegex(" ".join(project["classifiers"]), r"Python :: 3\.1[23]\b")
        self.assertIn("read-only", project["keywords"])
        repo = "https://github.com/arcavalone/polywitness"
        self.assertEqual(
            project["urls"], dict(Homepage=repo, Repository=repo, Issues=repo + "/issues")
        )
        self.assertEqual(project["dependencies"], ["websockets>=15.0.1,<16"])
        connect = "cryptography>=45"
        self.assertEqual(
            project["optional-dependencies"],
            {"connect": [connect], "dev": ["ruff==0.17.0", "build", connect]},
        )
        self.assertEqual(project["scripts"], {"polywitness": "polywitness.cli:main"})
        self.assertEqual(spec["build-system"]["requires"], ["setuptools>=77"])
        self.assertEqual(spec["build-system"]["build-backend"], "setuptools.build_meta")
        self.assertEqual(spec["tool"]["ruff"]["target-version"], "py314")
        self.assertIn("web/static/*", spec["tool"]["setuptools"]["package-data"]["polywitness"])
        for name in (
            "index.html",
            "overview.html",
            "kalshi.html",
            "phone.js",
            "phone.css",
            "saved.js",
            "icon.png",
        ):
            self.assertTrue(files("polywitness.web").joinpath("static", name).is_file())
        for path in (ROOT / "dist").glob("*.whl"):
            with zipfile.ZipFile(path) as wheel:
                self.assertIn("polywitness/web/static/index.html", wheel.namelist())
                self.assertIn("polywitness/web/static/overview.html", wheel.namelist())
                self.assertIn("polywitness/web/static/kalshi.html", wheel.namelist())
                self.assertIn("polywitness/web/static/phone.js", wheel.namelist())
                self.assertIn("polywitness/web/static/phone.css", wheel.namelist())
                self.assertIn("polywitness/web/static/saved.js", wheel.namelist())
                self.assertIn("polywitness/web/static/icon.png", wheel.namelist())
                for name in wheel.namelist():
                    self.assertNotIn(LOCAL, name)
                    self.assertNotIn("tests", name.split("/"))

    def test_docker(self):
        docker = content("Dockerfile")
        for part in (
            "FROM python:3.14-slim",
            "pip install .",
            "-u 10001",
            "USER 10001",
            "ENV POLYWITNESS_CONTAINER=1 POLYWITNESS_HOME=/data",
            'CMD ["polywitness","tape","run","--bind","0.0.0.0"]',
        ):
            self.assertIn(part, docker)
        self.assertNotRegex(docker, r"(?im)^ARG\b|secret")
        compose = content("compose.yaml")
        for part in (
            "  tape:",
            "  dash:",
            "--tape-url",
            "http://tape:8711",
            "polywitness-data:/data",
        ):
            self.assertIn(part, compose)
        for part in (
            "read_only: true",
            "tmpfs: [/tmp]",
            "cap_drop: [ALL]",
            "security_opt: [no-new-privileges:true]",
        ):
            self.assertEqual(compose.count(part), 2)
        self.assertNotIn("env_file", compose)
        self.assertEqual(
            re.findall(r"ports:\s*\[(.*?)\]", compose),
            ['"127.0.0.1:8711:8711"', '"127.0.0.1:8710:8710"'],
        )
        self.assertEqual(compose.count("ports:"), 2)

    def test_scrub_documentation(self):
        guide = content("CONTRIBUTING.md")
        self.assertNotIn("planning files", guide)
        self.assertIn("POLYWITNESS_RELEASE=1", guide)
        self.assertIn("POLYWITNESS_SCRUB_EXTRA", guide)

    def test_workflow(self):
        ci = content(".github/workflows/ci.yml")
        guide = content("CONTRIBUTING.md")
        commands = re.findall(
            r"^-? *(?:python -m (?:unittest discover|tests.redgreen)|ruff ).*$", guide, re.M
        )
        self.assertEqual([c.strip() for c in commands], re.findall(r"- run: (.*)", ci)[1:5])
        self.assertEqual(len(commands), 4)
        for part in (
            "ubuntu-latest",
            "windows-latest",
            'python: ["3.14"]',
            "permissions:\n  contents: read",
            "pip install -e .[dev]",
            "python -m build",
            "actions/checkout@v",
            "actions/setup-python@v",
        ):
            self.assertIn(part, ci)
        self.assertNotRegex(ci, r"(?i)secret|publish")
        self.assertTrue(
            all(
                re.fullmatch(r"actions/[\w-]+@v\d+", action)
                for action in re.findall("uses: (.*)", ci)
            )
        )

    def test_demo_commands(self):
        doc = content("README.md")
        fence = chr(96) * 3
        commands = re.findall("<!-- demo -->\\s*" + fence + "sh\\n(.*?)\\n" + fence, doc)
        self.assertEqual(
            commands,
            [
                "polywitness dash --demo",
                "polywitness wallet verify --demo",
                "polywitness tape analyze --demo",
            ],
        )
        for phrase in (
            "pip install https://github.com/arcavalone/polywitness/archive/refs/heads/main.zip",
            "Python 3.14 or newer",
            "pip install .",
            "Claude Desktop",
            "Claude Code",
            "Codex",
            "1013",
            "13 subscriptions split across two connections",
            "one 1013 close and recorded one gap",
            "six accounting traps",
        ):
            self.assertIn(phrase.lower(), doc.lower())
        for command in commands:
            with self.subTest(command=command), tempfile.TemporaryDirectory() as tmp:
                args = command.split()[1:]
                if args[0] == "dash":
                    args.extend(["--port", "0", "--exit-after-ready"])
                env = dict(
                    os.environ,
                    POLYWITNESS_OFFLINE="1",
                    POLYWITNESS_HOME=tmp,
                    PYTHONPATH=str(ROOT / "src"),
                )
                start = time.monotonic()
                result = subprocess.run(
                    [sys.executable, "-m", "polywitness", *args],
                    cwd=tmp,
                    creationflags=FLAGS,
                    stdin=subprocess.DEVNULL,
                    timeout=15,
                    env=env,
                    capture_output=True,
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertLess(time.monotonic() - start, 15)
                self.assertTrue(result.stdout)
                if args[0] == "tape":
                    self.assertTrue((Path(tmp) / "validation_report.md").is_file())
