"""Synthetic pre-release journals, written independently of today's writer."""

import gzip
import hashlib
import io
import json
import os
import tempfile
import threading
import unittest
from contextlib import chdir, redirect_stderr, redirect_stdout
from itertools import count
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from polywitness.cli import main
from polywitness.config import load
from polywitness.http import Urllib
from polywitness.mcp.tools import Tools
from polywitness.tape import analyze as analyzer
from polywitness.tape import recorder, replay
from polywitness.tape.analyze import analyze, report
from polywitness.tape.api import API, Server
from polywitness.tape.book import Book
from polywitness.tape.client import Recording
from polywitness.tape.core import Tape
from polywitness.tape.recorder import HOUR, Recorder, archive_old, gap, gap_path, segment
from polywitness.tape.replay import Replay
from polywitness.web.server import Dashboard, Page

from .helpers import Capture, Clock, snapshot


def old_hour(root, t=0, *, archived=False, compressed=True, tick_only=False):
    path = segment(root / "archive" if archived else root, t, compressed)
    path.parent.mkdir(exist_ok=True, parents=True)
    rows = [dict(v=1, t=t + 200, type="watermark")]
    if not tick_only:
        book = Book("1", connected=True, synced=True, session="a", bids={0.4: 5}, asks={0.6: 3})
        rows[:0] = [
            dict(v=1, t=t, type="online", slot=0, session="a"),
            dict(v=1, t=t + 10, type="checkpoint", asset="1", book=book.snapshot(), state="ok"),
        ]
    data = b"".join((json.dumps(row, separators=(",", ":")) + "\n").encode() for row in rows)
    path.write_bytes(gzip.compress(data) if compressed else data)
    if archived:
        index = dict(
            source=recorder.stamp(path)[:3],
            sha256=hashlib.sha256(data).hexdigest(),
            gaps=[],
            gaps_sha256=hashlib.sha256(b"[]\n").hexdigest(),
        )
        gap_path(path).write_text(json.dumps(index), encoding="utf8")
    return path


def hashes(root):
    return {
        p.relative_to(root): (
            hashlib.sha256(p.read_bytes() if p.stat().st_size else b"").digest()
            if p.is_file()
            else None
        )
        for p in root.rglob("*")
    }


class Format(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "recording"
        self.cfg = load(env={})["tape"]
        self.rows = Capture()
        tape = Tape(self.cfg, self.rows)
        tape.up(0, 0, "a", ["1"])
        tape.frame(10, 0, "a", json.dumps(snapshot()))
        tape.checkpoint(20)
        tape.tick(200)

    def message(self, text):
        for phrase in ("format", "version 2", "unchanged", "new folder", "aside"):
            self.assertIn(phrase, text.lower())

    def refused(self, answer):
        self.assertEqual(answer.get("state"), "unavailable", answer)
        self.assertEqual(answer.get("reason"), "format_version")
        self.assertNotIn("bids", answer)
        self.message(answer.get("message", ""))

    def test_journal(self):
        self.assertEqual({r["v"] for r in self.rows}, {2})
        loss = gap(HOUR - 1, HOUR + 5, 1, "disk_floor")
        self.assertEqual(loss["v"], recorder.FORMAT_VERSION)
        writer = Recorder(self.root, self.cfg, free=lambda _: 10**12)
        self.addCleanup(writer.stop)
        writer.flush([*self.rows, loss])
        writer.flush([dict(self.rows[-1], t=HOUR + 10)])
        self.assertIsNone(writer.error)
        archive_old(self.root, 2 * HOUR, 0)
        path = segment(self.root / "archive", HOUR)
        index = json.loads(gap_path(path).read_bytes())
        self.assertEqual(index.get("v"), recorder.FORMAT_VERSION)
        self.assertEqual(index["gaps"], [loss])
        self.assertEqual(Replay(self.root).at("1", 100)["state"], "ok")
        writer.close()
        Recorder(self.root, self.cfg).close()

    def test_startup(self):
        for archived in (False, True):
            for compressed in (False, True):
                with self.subTest(archived=archived, compressed=compressed):
                    root = self.root / str(archived) / str(compressed)
                    recorder.append(segment(root, 0), self.rows)
                    old_hour(root, HOUR, archived=archived, compressed=compressed)
                    before = hashes(root)
                    with self.assertRaises(ValueError) as caught:
                        Recorder(root, self.cfg)
                    self.message(str(caught.exception))
                    self.assertEqual(hashes(root), before)

    def test_late_append(self):
        for existing in (False, True):
            with self.subTest(existing=existing):
                root = self.root / str(existing)
                writer = Recorder(root, self.cfg, free=lambda _: 10**12)
                self.addCleanup(writer.stop)
                if existing:
                    writer.flush(self.rows)
                old_hour(root)
                before = hashes(root)
                writer.flush(self.rows)
                self.assertEqual(hashes(root), before)
                self.message(writer.error or "")
                self.refused(Replay(root, writer=writer).at("1", 100))

    def test_append_rejects_an_older_hour(self):
        path = old_hour(self.root)
        before = path.read_bytes()
        with self.assertRaises(ValueError) as caught:
            recorder.append(path, self.rows)
        self.message(str(caught.exception))
        self.assertEqual(path.read_bytes(), before)

    def test_append_rechecks_changed_known_hour(self):
        path = segment(self.root, 0)
        known = recorder.append(path, self.rows)
        with gzip.open(path, "ab") as stream:
            stream.write(b'{"v":1,"t":300,"type":"watermark"}\n')
        before = path.read_bytes()
        with self.assertRaises(ValueError) as caught:
            recorder.append(path, self.rows, known)
        self.message(str(caught.exception))
        self.assertEqual(path.read_bytes(), before)

    def test_late_archive(self):
        old_hour(self.root)
        before = hashes(self.root)
        with self.assertLogs("polywitness") as messages:
            self.assertEqual(archive_old(self.root, 2 * HOUR, 0), [])
        self.message(messages.output[0])
        self.assertEqual(hashes(self.root), before)

    def test_changed_before_move(self):
        recorder.append(segment(self.root, 0), self.rows)
        original = recorder.read
        before = {}

        def replace(path, *args, **kwargs):
            yield from original(path, *args, **kwargs)
            old_hour(self.root)
            before.update(hashes(self.root))

        with patch.object(recorder, "read", replace):
            self.assertEqual(archive_old(self.root, HOUR, 0), [])
        self.assertEqual(hashes(self.root), before)

    def test_orphan_index(self):
        path = old_hour(self.root, archived=True)
        sidecar = gap_path(path)
        # Simulate a detached index in an otherwise current recording.
        root = self.root.parent / "current"
        other = gap_path(segment(root / "archive", 0))
        other.parent.mkdir(parents=True)
        other.write_bytes(sidecar.read_bytes())
        recorder.append(segment(root, 0), self.rows)
        before = hashes(root)
        self.assertEqual(archive_old(root, HOUR, 0), [])
        self.assertEqual(hashes(root), before)

        # The destination can appear after the initial lookup and source scan.
        root = self.root.parent / "during"
        other = gap_path(segment(root / "archive", 0))
        recorder.append(segment(root, 0), self.rows)
        original = recorder.read

        def create_sidecar(path, *args, **kwargs):
            yield from original(path, *args, **kwargs)
            other.parent.mkdir(parents=True, exist_ok=True)
            other.write_bytes(sidecar.read_bytes())

        with patch.object(recorder, "read", create_sidecar):
            self.assertEqual(archive_old(root, HOUR, 0), [])
        self.assertTrue(segment(root, 0).exists())
        self.assertEqual(other.read_bytes(), sidecar.read_bytes())

    def test_batch(self):
        writer = Recorder(self.root, self.cfg, free=lambda _: 10**12)
        self.addCleanup(writer.stop)
        before = hashes(self.root)
        writer.flush([*self.rows, dict(v=1, t=300, type="watermark")])
        self.assertEqual(hashes(self.root), before)
        self.message(writer.error or "")

    def test_shadow(self):
        for archived in (False, True):
            with self.subTest(archived=archived):
                root = self.root / str(archived)
                writer = Recorder(root, self.cfg, free=lambda _: 10**12)
                self.addCleanup(writer.stop)
                old_hour(root, archived=archived, compressed=archived)
                before = hashes(root)
                writer.flush(self.rows)
                self.assertEqual(hashes(root), before)
                self.message(writer.error or "")

    def test_mixed_members(self):
        writer = Recorder(self.root, self.cfg, free=lambda _: 10**12)
        self.addCleanup(writer.stop)
        writer.flush(self.rows)
        path = segment(self.root, 0)
        with gzip.open(path, "ab") as f:
            f.write(b'{"v":1,"t":300,"type":"watermark"}\n')
        before = hashes(self.root)
        self.refused(Replay(self.root).at("1", 100))
        writer.flush(self.rows)
        self.assertEqual(hashes(self.root), before)
        with self.assertLogs("polywitness"):
            self.assertEqual(archive_old(self.root, HOUR, 0), [])
        self.assertEqual(hashes(self.root), before)

    def test_old_index(self):
        for part in ("index", "gap"):
            with self.subTest(part=part):
                root = self.root / part
                recorder.append(segment(root, 0), self.rows)
                recorder.append(segment(root, HOUR), [gap(50, HOUR + 5, 1, "disk_floor")])
                archive_old(root, 2 * HOUR, 0)
                sidecar = gap_path(segment(root / "archive", HOUR))
                index = json.loads(sidecar.read_bytes())
                if part == "index":
                    index.pop("v", None)
                else:
                    index["gaps"][0]["v"] = 1
                    index["gaps_sha256"] = recorder.gap_digest(index["gaps"])
                sidecar.write_text(json.dumps(index), encoding="utf8")
                before = hashes(root)
                with patch.object(
                    replay, "verified_gaps", wraps=recorder.verified_gaps
                ) as verified:
                    self.assertEqual(Replay(root).at("1", 100).get("reason"), "disk_floor")
                    verified.assert_not_called()
                self.assertEqual(hashes(root), before)

    def test_adjacent(self):
        for archived in (False, True):
            for following in (False, True):
                with self.subTest(archived=archived, following=following):
                    root = self.root / str(archived) / str(following)
                    old_hour(
                        root,
                        HOUR if following else HOUR - 250,
                        archived=archived,
                        tick_only=following,
                    )
                    base = root / "archive" if archived else root
                    if following:
                        recorder.append(segment(base, 0), self.rows)
                        t = 100
                    else:
                        recorder.append(
                            segment(base, HOUR), [dict(self.rows[-1], t=HOUR + 200)]
                        )
                        t = HOUR + 100
                    before = hashes(root)
                    self.refused(Replay(root).at("1", t))
                    self.assertEqual(analyze(root)["reason"], "format_version")
                    self.assertEqual(hashes(root), before)

    def test_folder(self):
        for archived in (False, True):
            with self.subTest(archived=archived):
                root = self.root / str(archived)
                old_hour(root, archived=archived)
                before = hashes(root)
                source = Recording(root)
                self.refused(source.get("book_at", dict(asset="1", t=100)))
                for route in ("health", "markets", "book", "trades", "resolved", "states"):
                    with self.assertRaises(recorder.InvalidRecording) as caught:
                        source.get(route, {"asset": "1"})
                    self.message(str(caught.exception))
                    self.assertEqual(hashes(root), before)
                result = analyze(root)
                self.assertEqual(result["status"], "incomplete")
                self.assertEqual(result["reason"], "format_version")
                self.message(result.get("message", ""))
                self.assertEqual(hashes(root), before)

    def test_cli(self):
        old_hour(self.root)
        before = hashes(self.root)
        out = self.root.parent / "report"
        for command, options in (("run", []), ("analyze", ["--out", str(out)])):
            with self.subTest(command=command):
                errors = io.StringIO()
                with (
                    patch(
                        "polywitness.tape.app.guard", side_effect=ValueError("network guard")
                    ),
                    redirect_stderr(errors),
                    redirect_stdout(io.StringIO()),
                ):
                    try:
                        code = main(["tape", command, "--recording", str(self.root), *options])
                    except SystemExit as exc:
                        code = exc.code
                self.assertEqual(code, 2)
                self.message(errors.getvalue())
                self.assertEqual(hashes(self.root), before)
                if command == "analyze":
                    for ext in ("json", "md"):
                        self.message(
                            (out / f"validation_report.{ext}").read_text(encoding="utf8")
                        )

    def analyze_cli(self, *options):
        errors, output = io.StringIO(), io.StringIO()
        with redirect_stderr(errors), redirect_stdout(output):
            code = main(["tape", "analyze", *options])
        self.assertEqual(code, 2)
        self.message(errors.getvalue())
        return output.getvalue()

    def test_analyze_default(self):
        old_hour(self.root)
        before = hashes(self.root)
        with chdir(self.root):
            self.analyze_cli(".")
        self.assertEqual(hashes(self.root), before)

    def test_analyze_no_report_path(self):
        old_hour(self.root)
        with chdir(self.root):
            self.assertEqual(self.analyze_cli("."), "")

    def test_budget_mixed_folder(self):
        for archived in (False, True):
            with self.subTest(archived=archived):
                root = self.root / str(archived)
                recorder.append(segment(root, 0), self.rows)
                report(root, root)
                old_hour(root, HOUR, archived=archived)
                before = hashes(root)
                # Each reading of the clock takes a second: the first row fits.
                outside = root.parent / f"reports-{archived}"
                for out in (root, root / "reports", outside):
                    clock = SimpleNamespace(process_time=count().__next__)
                    with patch.object(analyzer, "time", clock):
                        result = report(root, out, 2)
                    self.assertEqual(hashes(root), before)
                    self.assertEqual(result["status"], "incomplete")
                    self.assertEqual(result["reason"], "cpu_budget")
                    self.assertEqual(sum(result["rows"].values()), 1)
                    self.assertEqual("outside" in result.get("message", ""), out != outside)
                self.assertEqual(
                    json.loads((outside / "validation_report.json").read_text()), result
                )

    def test_damage_before_old_hour(self):
        path = segment(self.root, 0)
        path.parent.mkdir(parents=True)
        path.write_bytes(b"broken")
        old_hour(self.root, HOUR)
        before = hashes(self.root)
        result = report(self.root, self.root)
        self.assertEqual(hashes(self.root), before)
        self.assertEqual(result["reason"], "invalid_recording")
        self.assertIn("--out outside the recording folder", result["message"])

    def test_damage_before_later_old_member_preserves_reports(self):
        path = segment(self.root, 0)
        path.parent.mkdir(parents=True)
        path.write_bytes(gzip.compress(b"{broken\n"))
        later = segment(self.root, HOUR)
        later.parent.mkdir(parents=True)
        later.write_bytes(
            gzip.compress(recorder.encode(dict(v=2, t=HOUR, type="watermark")))
            + gzip.compress(recorder.encode(dict(v=1, t=HOUR + 1, type="watermark")))
        )
        for name in ("validation_report.json", "validation_report.md"):
            (self.root / name).write_text("prior report", encoding="utf8")
        before = hashes(self.root)
        for out in (self.root, self.root / "nested"):
            with self.subTest(out=out):
                result = report(self.root, out)
                self.assertEqual(hashes(self.root), before)
                self.assertEqual(result["reason"], "invalid_recording")
                self.assertIn("--out outside the recording folder", result["message"])
        result = report(self.root, self.root.parent / "reports")
        self.assertEqual(result["reason"], "invalid_recording")
        self.assertTrue((self.root.parent / "reports" / "validation_report.json").is_file())
        self.assertEqual(hashes(self.root), before)

    def test_fully_read_recording_gap_can_write_report_inside(self):
        recorder.append(
            segment(self.root, 0),
            [*self.rows, dict(v=2, t=40_000, type="watermark")],
        )
        result = report(self.root, self.root)
        self.assertEqual(result["reason"], "recording_gap")
        self.assertTrue((self.root / "validation_report.json").is_file())

    def test_analyze_keeps_reports(self):
        recorder.append(segment(self.root, 0), self.rows)
        self.assertEqual(report(self.root, self.root)["status"], "complete")
        old_hour(self.root)
        before = hashes(self.root)
        with chdir(self.root):
            self.analyze_cli(".")
        self.assertEqual(hashes(self.root), before)

    def test_analyze_inside(self):
        old_hour(self.root)
        outputs = [Path("relative/reports"), self.root / "absolute/reports"]
        if os.name == "nt":
            outputs.append(self.root.with_name(self.root.name.upper()) / "case/reports")
            if self.root.drive.endswith(":"):
                outputs.append(Path("\\\\?\\" + str(self.root)) / "extended/reports")
        with chdir(self.root):
            for out in outputs:
                with self.subTest(out=out):
                    before = hashes(self.root)
                    output = self.analyze_cli(".", "--out", str(out))
                    self.assertEqual(hashes(self.root), before)
                    self.assertEqual(output, "")

    def test_analyze_link(self):
        old_hour(self.root)
        inside = self.root / "nested"
        inside.mkdir()
        alias = self.root.with_name("linked")
        if os.name == "nt":
            from _winapi import CreateJunction

            CreateJunction(str(inside), str(alias))
        else:
            alias.symlink_to(inside, target_is_directory=True)
        before = hashes(self.root)
        output = self.analyze_cli(str(self.root), "--out", str(alias / "reports"))
        self.assertEqual(hashes(self.root), before)
        self.assertEqual(output, "")

    def test_analyze_outside(self):
        out = self.root.with_name("recording-reports")
        recorder.append(segment(self.root, 0), self.rows)
        self.assertEqual(report(self.root, out)["status"], "complete")
        old_hour(self.root)
        before = hashes(self.root)
        with chdir(self.root.parent):
            output = self.analyze_cli(self.root.name, "--out", out.name)
        self.assertEqual(hashes(self.root), before)
        path = out / "validation_report.json"
        data = json.loads(path.read_bytes())
        self.assertEqual(data["status"], "incomplete")
        self.assertEqual(data["reason"], "format_version")
        self.message(data["message"])
        self.message((out / "validation_report.md").read_text(encoding="utf8"))
        self.assertEqual(output, f"{Path(out.name) / path.name}\n")

    def test_analyze_moved_folder(self):
        recorder.append(segment(self.root, 0), self.rows)
        original = analyzer.analyze
        out = self.root.with_name("moved-reports")

        def moving(root, *args, **kwargs):
            result = original(root, *args, **kwargs)
            self.root.rename(self.root.with_name("moved"))
            kwargs["_progress"].clear()
            return dict(result, status="incomplete", reason="recording_changed")

        with patch.object(analyzer, "analyze", moving):
            result, path = analyzer.report_with_path(self.root, out)
        self.assertEqual(result["reason"], "recording_changed")
        self.assertIsNone(path)
        self.assertFalse(out.exists())

    def test_analyze_outside_through_missing_directory(self):
        old_hour(self.root)
        before = hashes(self.root)
        with chdir(self.root):
            output = self.analyze_cli(".", "--out", str(Path("missing/../../reports")))
        self.assertEqual(hashes(self.root), before)
        path = self.root.parent.resolve() / "reports" / "validation_report.json"
        self.assertTrue(path.is_file())
        self.assertEqual(output, f"{path}\n")

    def test_analyze_refusal_without_temp_directory(self):
        old_hour(self.root)
        with (
            patch.object(tempfile, "tempdir", str(self.root)),
            patch.object(tempfile, "mkdtemp", wraps=tempfile.mkdtemp) as mkdtemp,
            chdir(self.root),
        ):
            self.analyze_cli(".")
        mkdtemp.assert_not_called()

    def test_mcp(self):
        old_hour(self.root, archived=True)
        before = hashes(self.root)
        tools = Tools(self.root.parent, Recording(self.root))
        for name, args in (
            ("get_tape_health", {}),
            ("get_book_at", dict(asset="1", t=100)),
            ("analyze_recording", {}),
        ):
            with self.subTest(name=name):
                result = tools.call(name, args)
                self.assertTrue(result["isError"])
                data = json.loads(result["content"][0]["text"])
                self.assertEqual(data.get("reason"), "format_version")
                self.message(data.get("message", ""))
                self.assertEqual(hashes(self.root), before)

    def test_mcp_marks_an_unreadable_recording_as_an_error(self):
        recorder.append(segment(self.root, 0), self.rows)
        tools = Tools(self.root.parent, Recording(self.root))
        with patch.object(analyzer, "read", side_effect=PermissionError(13, "in use")):
            result = tools.call("analyze_recording", {})
        self.assertEqual(json.loads(result["content"][0]["text"])["reason"], "unreadable_file")
        self.assertTrue(result["isError"])

    def server(self, app, **kwargs):
        server = Server(("127.0.0.1", 0), app, **kwargs)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True).start()
        return f"http://127.0.0.1:{server.server_port}/"

    def test_live(self):
        writer = Recorder(self.root, self.cfg, free=lambda _: 10**12)
        tape = Tape(self.cfg, writer, Clock(10 * HOUR))
        url = self.server(API(tape, Replay(self.root, writer=writer))) + "book_at?asset=1&t=100"
        writer.start()
        self.addCleanup(writer.stop)
        writer.flush(self.rows)
        self.assertEqual(Urllib().request(url).json()["state"], "ok")
        old_hour(self.root, HOUR, tick_only=True)
        before = hashes(self.root)
        self.refused(Urllib().request(url).json())
        self.assertEqual(hashes(self.root), before)

    def test_dashboard(self):
        old_hour(self.root, archived=True)
        before = hashes(self.root)
        app = Dashboard(self.root.parent, self.root.parent, Recording(self.root))
        url = self.server(app, handler=Page) + "api/tape/"
        response = Urllib().request(url + "health")
        self.assertEqual(response.status, 502)
        self.message(json.loads(response.body)["error"])
        lookup = Urllib().request(url + "book_at?asset=1&t=100")
        self.assertEqual(lookup.status, 502)
        self.refused(json.loads(lookup.body))
        self.message(json.loads(lookup.body)["error"])
        self.assertEqual(hashes(self.root), before)
