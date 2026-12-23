import gzip
import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from itertools import count
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from polywitness.cli import main
from polywitness.config import load
from polywitness.demo.generate import recording
from polywitness.tape import analyze as analyzer
from polywitness.tape import recorder
from polywitness.tape.analyze import report
from polywitness.tape.core import Tape
from polywitness.tape.recorder import FORMAT_VERSION, append, segment
from polywitness.tape.repair import PENDING

from .helpers import Capture, snapshot


class Quality(unittest.TestCase):
    def test_metrics(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            result = report(recording(root), root)
            self.assertEqual(result["uptime_ms"], {"0": 9000})
            self.assertEqual(result["gap_ms"], {"disconnect": 1000})
            self.assertEqual(result["closes_1013_per_connection_hour"], 400)
            self.assertEqual(result["bba"], dict(suspected=2, cleared=1, promoted=1))
            self.assertEqual(result["completeness"], dict(unsynced=0.25, ok=0.625, dirty=0.125))
            self.assertEqual(result["print_to_book_mean_ms"], 100)
            self.assertEqual(result["hash_presence"], 1)
            self.assertEqual(result["mirrored_share"], 1)
            self.assertEqual(result["false_dirty_share"], 1)
            self.assertEqual(result["crossed_served"], 0)
            self.assertEqual(json.loads((root / "validation_report.json").read_text()), result)
            self.assertIn("9000", (root / "validation_report.md").read_text())
            self.assertEqual(len(list(root.glob("*.*"))), 2)

    def test_folder_without_rows_keeps_an_earlier_report(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            earlier = out / "validation_report.json"
            earlier.write_text("{}")
            (out / "empty").mkdir()
            for name in ("missing", "empty"):
                with self.subTest(name=name):
                    printed, errors = io.StringIO(), io.StringIO()
                    with redirect_stdout(printed), redirect_stderr(errors):
                        code = main(["tape", "analyze", str(out / name), "--out", tmp])
                    self.assertEqual(code, 2)
                    self.assertEqual(printed.getvalue(), "")
                    self.assertIn(f"No recorded rows found in {out / name}", errors.getvalue())
                    self.assertEqual(earlier.read_text(), "{}")

    def test_analysis_that_read_no_rows_keeps_earlier_reports(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "reports"
            out.mkdir()
            earlier = [out / f"validation_report.{ext}" for ext in ("json", "md")]
            for path in earlier:
                path.write_text("earlier")
            contents = dict(plain=b"", zero=b"", member=gzip.compress(b""))
            for name, content in contents.items():
                path = segment(Path(tmp) / name, 0, compressed=name != "plain")
                path.parent.mkdir(parents=True)
                path.write_bytes(content)
            marked = segment(Path(tmp) / "marked", 0)
            marked.parent.mkdir(parents=True)
            marked.write_bytes(gzip.compress(b""))
            (marked.parent / PENDING).write_bytes(b"{}")
            rows = recording(Path(tmp) / "rows")
            for root, budget, reason in (
                (Path(tmp) / "plain", "60", None),
                (Path(tmp) / "zero", "60", None),
                (Path(tmp) / "member", "60", None),
                (Path(tmp) / "plain", "0", "cpu_budget"),
                (Path(tmp) / "zero", "0", "cpu_budget"),
                (Path(tmp) / "member", "0", "cpu_budget"),
                (Path(tmp) / "marked", "60", "write_error"),
                (rows, "0", "cpu_budget"),
            ):
                with self.subTest(root=root.name, budget=budget):
                    printed, errors = io.StringIO(), io.StringIO()
                    with redirect_stdout(printed), redirect_stderr(errors):
                        code = main(
                            ["tape", "analyze", str(root), "--out", str(out)]
                            + ["--cpu-budget-s", budget]
                        )
                    self.assertEqual(code, 2)
                    self.assertEqual(printed.getvalue(), "")
                    self.assertIn(
                        f"No rows of {root} were analyzed: {reason}."
                        if reason
                        else f"No recorded rows found in {root}.",
                        errors.getvalue(),
                    )
                    self.assertEqual([path.read_text() for path in earlier], ["earlier"] * 2)

    def test_file_trouble_is_not_damage(self):
        damaged = gzip.compress(b"{broken\n")
        read, stamp = analyzer.read, analyzer.stamp

        def move(path):
            target = path.parents[4] / "archive" / path.relative_to(path.parents[4])
            target.parent.mkdir(parents=True)
            path.rename(target)

        def moved_before_stamp(path):
            move(path)
            return stamp(path)

        def moved_before_open(path):
            move(path)
            yield from read(path)

        def locked(path):
            raise PermissionError(13, "The file is in use")

        def slow(path):
            raise TimeoutError(110, "The drive did not answer")

        def moved_after_damage(path):
            try:
                yield from read(path)
            finally:
                move(path)

        def locked_again(path):
            stamps.append(path)
            return stamp(path) if len(stamps) == 1 else locked(path)

        def growing(path):
            whole = path.read_bytes()
            path.write_bytes(whole[: len(whole) // 2])
            try:
                yield from read(path)
            finally:
                path.write_bytes(whole + whole)

        cases = (
            ("stamp", moved_before_stamp, None, "recording_changed"),
            ("read", moved_before_open, None, "recording_changed"),
            ("stamp", locked, None, "unreadable_file"),
            ("read", locked, None, "unreadable_file"),
            ("stamp", slow, None, "unreadable_file"),
            ("read", growing, None, "recording_changed"),
            ("read", moved_after_damage, damaged, "recording_changed"),
            ("stamp", locked_again, damaged, "unreadable_file"),
            ("read", read, damaged, "invalid_recording"),
            ("read", read, b"broken", "invalid_recording"),
        )
        for number, (name, trouble, content, reason) in enumerate(cases):
            stamps = []
            with self.subTest(number=number), tempfile.TemporaryDirectory() as tmp:
                out = Path(tmp) / "reports"
                out.mkdir()
                earlier = [out / f"validation_report.{ext}" for ext in ("json", "md")]
                for path in earlier:
                    path.write_text("earlier")
                path = segment(Path(tmp) / "recording", 0)
                recorder.append(path, [dict(v=2, t=1, type="watermark")])
                if content is not None:
                    path.write_bytes(content)
                printed, errors = io.StringIO(), io.StringIO()
                with (
                    patch.object(analyzer, name, trouble),
                    redirect_stdout(printed),
                    redirect_stderr(errors),
                ):
                    code = main(
                        ["tape", "analyze", str(Path(tmp) / "recording"), "--out", str(out)]
                    )
                self.assertEqual(code, 2)
                self.assertIn(f": {reason}.", errors.getvalue())
                kept = [path.read_text() == "earlier" for path in earlier]
                self.assertEqual(kept, [reason != "invalid_recording"] * 2)
                self.assertEqual(printed.getvalue() == "", kept[0])

    def prints(self, tmp, *changes, damage=None):
        """Analyze a recording with one print per outcome, 1 ms apart."""
        journal = Capture()
        tape = Tape(load(env={})["tape"], journal)
        assets = [str(i) for i in range(1, len(changes) + 1)]
        tape.up(0, 0, "s", assets)

        def frame(t, asset, kind, **fields):
            event = {**snapshot(asset, event_type=kind, market="m"), **fields}
            event = {k: v for k, v in event.items() if v is not ...}
            tape.frame(t, 0, "s", json.dumps(event))

        for asset in assets:
            frame(100, asset, "book")
        good = dict(price="0.5", size="4", transaction_hash="0x1", hash=None)
        for i, (asset, change) in enumerate(zip(assets, changes)):
            frame(200 + i, asset, "last_trade_price", **{**good, **change})
        for asset in assets:
            frame(300, asset, "book")
        tape.checkpoint(400)
        if damage is not None:
            damage(journal)
        root, out = Path(tmp) / "recording", Path(tmp) / "reports"
        append(segment(root, 0), journal)
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            code = main(["tape", "analyze", str(root), "--out", str(out)])
        result = json.loads((out / "validation_report.json").read_text())
        return code, result, len(journal)

    def test_unreadable_print_is_not_damage(self):
        for name, change, hashed in (
            ("null price", dict(price=None), 1),
            ("missing price", dict(price=...), 1),
            ("empty price", dict(price=""), 1),
            ("text price", dict(price="n/a"), 1),
            ("huge price", dict(price=10**400), 1),
            ("list price", dict(price=[0.5]), 1),
            ("object hash", dict(price="n/a", transaction_hash={"a": 1}), 2 / 3),
            ("list hash", dict(price="n/a", transaction_hash=["0x1"]), 2 / 3),
            ("numeric hash", dict(price="n/a", transaction_hash=7), 2 / 3),
            ("empty hash", dict(price="n/a", transaction_hash=""), 2 / 3),
            ("older hash field", dict(price="n/a", transaction_hash="", hash="0x1"), 1),
        ):
            with self.subTest(name=name), tempfile.TemporaryDirectory() as tmp:
                # The unreadable print comes between two that mirror each other.
                code, result, rows = self.prints(tmp, {}, change, {})
                self.assertEqual(code, 0)
                self.assertEqual(result["status"], "complete")
                self.assertEqual(sum(result["rows"].values()), rows)
                self.assertEqual(result["mirrored_share"], 2 / 3)
                self.assertEqual(result["hash_presence"], hashed)
                self.assertEqual(result["duplicate_hashes"], 3 * hashed - 1)

    def test_prices_that_can_mirror(self):
        for prices, share in ((("0", "1"), 1), (("1.5", "-0.5"), 0)):
            with self.subTest(prices=prices), tempfile.TemporaryDirectory() as tmp:
                code, result, _ = self.prints(tmp, *(dict(price=p) for p in prices))
                self.assertEqual(code, 0)
                self.assertEqual(result["mirrored_share"], share)

    def test_print_damaged_after_it_was_recorded(self):
        for state in ("ok", "pending"):

            def damage(journal):
                row = next(r for r in journal if r.get("event", {}).get("price"))
                self.assertEqual(row["state"], "ok")
                row["event"]["price"] = "p.5"
                row["state"] = state

            with self.subTest(state=state), tempfile.TemporaryDirectory() as tmp:
                code, result, _ = self.prints(tmp, {}, {}, damage=damage)
                self.assertEqual(code, 2)
                self.assertEqual(result["reason"], "invalid_recording")

    def test_budget(self):
        # Each reading of this clock takes a second, so two rows fit the budget.
        clock = SimpleNamespace(process_time=count().__next__)
        with tempfile.TemporaryDirectory() as tmp, patch.object(analyzer, "time", clock):
            printed, errors = io.StringIO(), io.StringIO()
            with redirect_stdout(printed), redirect_stderr(errors):
                code = main(["tape", "analyze", "--demo", "--out", tmp, "--cpu-budget-s", "3"])
            self.assertEqual(code, 2)
            self.assertEqual(printed.getvalue(), f"{Path(tmp) / 'validation_report.json'}\n")
            self.assertTrue((Path(tmp) / "validation_report.md").is_file())
            self.assertIn("The analysis is incomplete: cpu_budget.", errors.getvalue())
            result = json.loads((Path(tmp) / "validation_report.json").read_text())
            self.assertEqual(result["status"], "incomplete")
            self.assertEqual(sum(result["rows"].values()), 2)

    def test_damage_does_not_probe_later_hours(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "recording"
            first = recorder.segment(root, 0)
            first.parent.mkdir(parents=True)
            row = b'{"v":2,"type":"watermark","t":0,"padding":"' + b"x" * (1024 * 1024)
            member = gzip.compress(row + b'"}\n')
            for hour in range(1, 201):
                path = recorder.segment(root, hour * recorder.HOUR)
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(member)
            read = recorder.read
            # Every reading after the start is past the budget.
            for damaged, reason in ((True, "invalid_recording"), (False, "cpu_budget")):
                with self.subTest(damaged=damaged):
                    first.write_bytes(gzip.compress(b"{broken\n") if damaged else member)
                    clock = SimpleNamespace(process_time=count(0, 3600).__next__)
                    with (
                        patch.object(analyzer, "time", clock),
                        patch.object(recorder, "read", wraps=read) as reads,
                        patch.object(analyzer, "read", reads),
                    ):
                        result = report(root, Path(tmp) / "reports", 0.035)
                    self.assertEqual(result["reason"], reason)
                    self.assertEqual(reads.call_count, 1)

    def test_invalid_recording(self):
        import contextlib
        import gzip
        import io
        import zlib

        from polywitness.tape.analyze import analyze
        from polywitness.tape.recorder import segment

        good = gzip.compress((b'{"v":%d,"type":"watermark","t":1}\n' % FORMAT_VERSION))
        for data in (
            bytes.fromhex("1f8b0800000000000003ffffffff"),
            good[:-1],
            b"invalid gzip",
            gzip.compress(
                json.dumps(
                    dict(
                        v=FORMAT_VERSION,
                        t=1,
                        type="event",
                        asset="1",
                        event=dict(kind="timer"),
                        state="ok",
                        previous="ok",
                    )
                ).encode()
                + b"\n"
            ),
            good + gzip.compress(b"{bad}\n"),
            good + gzip.compress((b'{"v":%d,"type":"watermark"}\n' % FORMAT_VERSION)),
        ):
            with self.subTest(size=len(data)), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp) / "recording"
                out = Path(tmp) / "reports"
                path = segment(root / "archive", 0)
                path.parent.mkdir(parents=True)
                path.write_bytes(data)
                try:
                    result = analyze(root)
                    with contextlib.redirect_stdout(io.StringIO()):
                        code = main(["tape", "analyze", str(root), "--out", str(out)])
                except (zlib.error, ValueError, OSError, EOFError) as exc:
                    self.fail(str(exc))
                self.assertEqual(code, 2)
                self.assertEqual(result["status"], "incomplete")
                self.assertEqual(result["reason"], "invalid_recording")
                self.assertEqual(
                    json.loads((out / "validation_report.json").read_text()), result
                )
                self.assertIn("incomplete", (out / "validation_report.md").read_text())
                self.assertFalse((root / "validation_report.json").exists())
