"""Collecting a wallet from the dashboard: who may ask, and what a stop leaves behind."""

import contextlib
import hashlib
import http.client
import io
import json
import os
import tempfile
import threading
import time
import unittest
from collections import namedtuple
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from polywitness.cli import main
from polywitness.http import ReplyTooLarge, Response
from polywitness.tape.api import Server
from polywitness.wallet import collector
from polywitness.wallet.collector import FILES, directory, file_for, read
from polywitness.wallet.lock import exclusive, release
from polywitness.wallet.verify import verify
from polywitness.web import collect
from polywitness.web.collect import Collections, Job, Reader, loopback, outcome, saved_state
from polywitness.web.server import Dashboard, Page, WalletAudits, serve
from tests.wallet.fakev2 import (
    ADDRESS,
    SIBLING,
    Venue,
    buy,
    interrupt,
    market,
    position,
    reward,
)

NOW = 2_000_000_000
CIDS = ["0x" + format(i, "064x") for i in range(1, 31)]


def venue():
    """Fill every endpoint, with more than one page or batch in most."""
    v = Venue(NOW)
    for route, n in (("activity", 7), ("trades", 5)):
        v.add(*(buy(k, CIDS[k]) for k in range(n)), route=route)
    v.add(
        reward(
            1500,
            type="CONVERSION",
            event_slug="ev",
            condition_id=CIDS[3],
            size=1,
            usdc_size=1,
        )
    )
    v.events["ev"] = dict(slug="ev", markets=[dict(conditionId=CIDS[3], outcomes=["Up"])])
    v.markets = {c: market(0.2, c) for c in CIDS}
    v.put(*(position(i, i + 1, condition_id=CIDS[3 + i]) for i in range(27)))
    v.put(*(position(100 + i, i + 1, condition_id=CIDS[i]) for i in range(3)), status="CLOSED")
    return v


def wait(check, limit=10):
    end = time.monotonic() + limit
    while not check():
        if time.monotonic() > end:
            raise AssertionError("timed out")
        time.sleep(0.005)


class Case(unittest.TestCase):
    page_size, max_pages = 1000, 1000

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name) / "home"
        self.folder = directory(self.home, ADDRESS)
        self.venue = venue()
        self.audits = WalletAudits()
        self.jobs = self.audits.collections = Collections(
            self.home, self.audits, self.page_size, self.max_pages, self.venue
        )
        self.addCleanup(self.jobs.close)
        bucket = patch("polywitness.http.TokenBucket.wait")
        bucket.start()
        self.addCleanup(bucket.stop)

    def state(self):
        return self.jobs.job.state, self.jobs.job.problem

    def finish(self):
        self.jobs.thread.join(20)
        self.assertFalse(self.jobs.thread.is_alive())
        return self.state()

    def collect(self, expected="new"):
        self.jobs.start(ADDRESS, expected)
        return self.finish()


class StopAndResume(unittest.TestCase):
    """Compare every stopped run with one that was never stopped."""

    def run_until(self, home, client_venue, stop):
        """Run the way the dashboard does. Return the requests made and the end state."""
        audits = WalletAudits()

        class Transport:
            calls = 0

            def request(wire, url, body=None, timeout=10):
                wire.calls += 1
                answer = client_venue.request(url, body, timeout)
                if wire.calls == stop:
                    jobs.job.stop.set()
                return answer

        wire = Transport()
        jobs = Collections(home, audits, 2, 1000, wire)
        job = Job(ADDRESS, directory(home, ADDRESS))
        jobs.job = job
        if stop == 0:
            job.stop.set()
        return wire, jobs.collect(job)

    def result(self, home):
        root = directory(home, ADDRESS)
        digests = {
            name: hashlib.sha256(file_for(root, name).read_bytes()).hexdigest()
            for name in FILES
        }
        meta = read(root, "meta")
        audit = verify(home, ADDRESS)
        for item in (meta, audit):
            item.pop("generation", None)
        drafts = [path.name for path in root.glob("*.pending*")]
        return digests, meta, json.loads(json.dumps(audit, default=str)), drafts

    def prepared(self, kind, home):
        v = venue()
        if kind != "first":
            self.assertEqual(self.run_until(home, v, None)[1], ("complete", None))
        if kind == "refresh":
            v.add(buy(50, CIDS[5]), buy(51, CIDS[6]))
            v.add(buy(50, CIDS[5]), route="trades")
            v.put(position(200, 9, condition_id=CIDS[5]))
        if kind == "recovery":
            file_for(directory(home, ADDRESS), "positions").write_text("[]\n")
        return v

    def check(self, kind):
        with (
            patch("polywitness.http.TokenBucket.wait"),
            patch.object(collector.time, "time", lambda: NOW),
            tempfile.TemporaryDirectory() as tmp,
        ):
            home = Path(tmp) / "whole"
            v = self.prepared(kind, home)
            wire, end = self.run_until(home, v, None)
            self.assertEqual(end, ("complete", None))
            whole = self.result(home)
            self.assertTrue(whole[2]["complete"])
            self.assertGreater(wire.calls, 20)
            for stop in range(wire.calls):
                with self.subTest(stop=stop):
                    home = Path(tmp) / str(stop)
                    v = self.prepared(kind, home)
                    stopped, end = self.run_until(home, v, stop)
                    self.assertEqual(end, ("stopped", None))
                    self.assertEqual(stopped.calls, stop, "a request followed the stop")
                    self.assertFalse((directory(home, ADDRESS) / "collect.lock").exists())
                    self.assertEqual(self.run_until(home, v, None)[1], ("complete", None))
                    self.assertEqual(self.result(home), whole)

    def test_first_collection(self):
        self.check("first")

    def test_refresh(self):
        self.check("refresh")

    def test_recovery(self):
        self.check("recovery")


class Retry(Case):
    def test_staging_respects_space_floor(self):
        budget = collect.PhoneBudget(time.monotonic() + 900)
        self.jobs.transport = SimpleNamespace(
            request=lambda url, body, timeout, **kw: self.venue.request(url, body, timeout)
        )
        with patch("shutil.disk_usage", return_value=SimpleNamespace(free=collect.DISK_FLOOR)):
            self.jobs.start(ADDRESS, "retry", budget=budget)
            self.assertEqual(self.finish(), ("failed", "disk"))
        self.assertEqual(self.jobs.job.requests, 0)
        self.assertEqual(self.saved(), self.before)

    def test_history_copy_respects_space_floor(self):
        draft = file_for(self.folder, "activity.pending")
        baseline = file_for(self.folder, "activity")
        draft.write_bytes(b"{}\n")
        with patch(
            "shutil.disk_usage", return_value=SimpleNamespace(free=collect.DISK_FLOOR + 2)
        ):
            with (
                collector.space_check.set(collect.check_space),
                self.assertRaises(collect.LowDisk),
            ):
                collector.finish_history(draft, baseline, {}, collector.fingerprint(draft))
        self.assertEqual(self.saved(), self.before)
        self.assertEqual(draft.read_bytes(), b"{}\n")

    def setUp(self):
        super().setUp()
        self.venue.markets.pop(CIDS[3])
        self.assertEqual(self.collect(), ("incomplete", None))
        self.before = self.saved()
        self.jobs.budget = (8, 1000)

    def saved(self):
        return {n: file_for(self.folder, n).read_bytes() for n in (*FILES, "meta")}

    def test_cut_short(self):
        self.check_stops("retry")

    def test_refresh_cut_short(self):
        self.venue.markets[CIDS[3]] = market(0.2, CIDS[3])
        self.assertEqual(self.collect("retry"), ("complete", None))
        self.before = self.saved()
        self.check_stops("refresh")

    def check_stops(self, action):
        # The phone's time and request budgets never admit desktop Refresh.
        causes = (
            ("stop", "network")
            if action == "refresh"
            else ("stop", "requests", "time", "network")
        )
        for cause in causes:
            with self.subTest(cause=cause):
                if action == "refresh" and saved_state(self.folder) != "refresh":
                    self.assertEqual(self.collect("retry"), ("complete", None))
                budget = (
                    None
                    if cause == "stop" or action == "refresh"
                    else collect.PhoneBudget(time.monotonic() + 900)
                )
                pages = 0
                real = self.venue.request

                def wire(url, body=None, timeout=10, **kw):
                    nonlocal pages
                    if "/positions" in url and "CLOSED" not in url:
                        pages += 1
                        if pages == 2:
                            if cause == "requests":
                                self.jobs.job.requests = 2000
                            elif cause == "time":
                                budget.until = 0
                            elif cause == "stop":
                                self.jobs.stop()
                        if pages >= 3 and cause == "network":
                            raise ValueError("offline fixture")
                    return real(url, body, timeout)

                with patch.object(self.venue, "request", side_effect=wire):
                    self.jobs.start(ADDRESS, action, budget=budget)
                    state, problem = self.finish()
                self.assertGreaterEqual(pages, 2)
                self.assertEqual(
                    state,
                    {"requests": "paused", "time": "paused", "network": "failed"}.get(
                        cause, "stopped"
                    ),
                )
                if action == "retry":
                    self.assertEqual(self.saved(), self.before)
                else:
                    for key in collector.SNAPSHOTS:
                        self.assertEqual(self.saved()[key], self.before[key])
                        if key == "markets":
                            self.assertTrue(read(self.folder, "meta")[key]["estimated"])
                        else:
                            self.assertTrue(read(self.folder, "meta")[key]["earlier_whole"])
                            self.assertFalse(read(self.folder, "meta")[key]["complete"])

    def test_partial_then_missing(self):
        home = self.home / "second"
        source = venue()
        source.markets.pop(CIDS[3])
        interrupt(source.client, "positions", at=3)
        with self.assertRaises(OSError):
            collector.collect(home, ADDRESS, source.client, 8)
        root = directory(home, ADDRESS)
        self.assertEqual(len(read(root, "positions")), 16)
        source.faults.clear()
        result = collector.collect(home, ADDRESS, source.client, 8)
        self.assertFalse(result["complete"])
        self.assertEqual(len(read(root, "positions")), 27)
        self.assertEqual(len(read(root, "closed_positions")), 3)
        self.assertEqual(read(root, "meta")["positions"], result["positions"])

    def test_partial_series(self):
        home = self.home / "partial"
        folder = directory(home, ADDRESS)
        source = venue()
        for size, pages, expected in (
            (8, 2, 16),
            (8, 1, 16),
            (10, 2, 20),
            (10, 2, 20),
            (10, 5, 27),
        ):
            with patch.object(collector, "SNAPSHOT_PAGE_LIMIT", pages):
                receipt = collector.collect(home, ADDRESS, source.client, size)
            self.assertEqual(len(read(folder, "positions")), expected)
            self.assertEqual(receipt["positions"]["count"], expected)
            self.assertEqual(receipt["positions"]["complete"], expected == 27)
            if size == 8 and pages == 1:
                self.assertFalse(receipt["positions"]["earlier_whole"])
                source.books["OPEN"].popitem()
                source.put(position(600, 1, condition_id=CIDS[5]))
            if size == 10:
                self.assertIn("600", [row["token_id"] for row in read(folder, "positions")])

    def test_section_isolation(self):
        for section in ("combo_activity", "positions", "closed_positions", "events"):
            for initial in ("partial", "complete"):
                with self.subTest(section=section, initial=initial):
                    home = self.home / section / initial
                    source = venue()
                    if initial == "partial":
                        interrupt(source.client, "positions", at=2)
                        with self.assertRaises(OSError):
                            collector.collect(home, ADDRESS, source.client, 8)
                        source.faults.clear()
                    else:
                        self.assertTrue(
                            collector.collect(home, ADDRESS, source.client, 8)["complete"]
                        )
                    folder = directory(home, ADDRESS)
                    before = read(folder, section, [])
                    if section == "combo_activity":
                        source.combos[section] = [
                            dict(
                                id="bad-1_0",
                                block_number=5,
                                combo_position_id="1",
                                proxy_wallet=ADDRESS,
                            )
                        ]
                    elif section != "events":
                        source.put(
                            position("", 2),
                            status="CLOSED" if section == "closed_positions" else "OPEN",
                        )
                    for i in range(3):
                        other = "closed_positions" if section == "positions" else "positions"
                        source.put(
                            position(500 + i, 200 + i, condition_id=CIDS[5]),
                            status="CLOSED" if other == "closed_positions" else "OPEN",
                        )
                        with patch.object(
                            collector, "EVENT_LIMIT", 0 if section == "events" else 1000
                        ):
                            result = collector.collect(home, ADDRESS, source.client, 8)
                        self.assertFalse(result["complete"])
                        self.assertEqual(
                            result[section]["reason"],
                            "event_limit" if section == "events" else "invalid_snapshot_row",
                        )
                        self.assertEqual(
                            len(read(folder, other)),
                            (3 if other == "closed_positions" else 27) + i + 1,
                        )
                        if initial == "complete":
                            self.assertTrue(result[section]["earlier_whole"])
                            self.assertEqual(read(folder, section), before)
                            report = verify(home, ADDRESS)
                            self.assertFalse(report["coverage"][section]["complete"])
                            self.assertEqual(report["coverage"][section]["count"], 0)
                            self.assertIn(
                                "earlier_snapshot", {v["reason"] for v in report["reasons"]}
                            )
                            if section == "positions":
                                self.assertIn(CIDS[28], result["markets"]["estimated"])
                    self.assertTrue(
                        collector.collect(home, ADDRESS, venue().client, 8)["complete"]
                    )

    @unittest.skipUnless(os.name == "nt", "Windows file sharing")
    def test_held_replacement(self):
        with file_for(self.folder, "trades").open("rb"):
            self.assertTrue(
                collector.collect(self.home, ADDRESS, venue().client, 8)["complete"]
            )
        self.before = self.saved()
        for name in ("positions", "markets", "meta"):
            source = venue()
            with file_for(self.folder, name).open("rb"), self.assertRaises(PermissionError):
                collector.collect(self.home, ADDRESS, source.client, 8)
            self.assertFalse(source.calls)
            self.assertEqual(self.saved(), self.before)
        self.assertTrue(collector.collect(self.home, ADDRESS, venue().client, 8)["complete"])

    def test_stage_marker_survives_cleanup_interruption(self):
        unlink = Path.unlink

        def fail(path, *args, **kwargs):
            if path.name == "positions.json":
                raise PermissionError("in use")
            return unlink(path, *args, **kwargs)

        with patch.object(Path, "unlink", fail), collector.retry_stage(self.folder) as work:
            (work / "positions.json").write_bytes(b"[]")
        self.assertTrue((work / ".stage-owner").exists())
        collector.reclaim_stages(self.folder)
        self.assertFalse(work.exists())

    def test_only_marked_stages_reclaimed(self):
        for name in ("abandoned", "unknown", "other", "foreign"):
            stage = self.folder / (".pw-retry-" + name)
            (stage / "old").mkdir(parents=True)
            (stage / "old" / "meta.json").write_bytes(b"old")
            (stage / ".stage-write-a0bcde_1").write_bytes(b"partial")
            if name != "unknown":
                owner = stage.name if name != "foreign" else "mismatch"
                (stage / ".stage-owner").write_bytes(("polywitness-retry-v1/" + owner).encode())
            if name == "other":
                (stage / "other.txt").write_bytes(b"other")
        self.assertTrue(collector.collect(self.home, ADDRESS, venue().client, 8)["complete"])
        self.assertFalse((self.folder / ".pw-retry-abandoned").exists())
        for name in ("unknown", "other", "foreign"):
            self.assertTrue(
                (self.folder / (".pw-retry-" + name) / "old" / "meta.json").exists()
            )

    def test_held_repair_history(self):
        self.assertTrue(collector.collect(self.home, ADDRESS, venue().client, 8)["complete"])
        file_for(self.folder, "positions").write_bytes(b"[]\n")
        receipt = self.folder / "meta.json"
        before = receipt.read_bytes()
        for stop, history in enumerate(("activity.jsonl", "trades.jsonl"), 1):
            checks = []
            source = venue()

            def held(paths):
                if self.folder / history in paths:
                    checks.append(len(source.calls))
                    if len(checks) == stop:
                        raise PermissionError("history held")

            with patch.object(collector, "check_replaceable", held):
                result = collector.collect(self.home, ADDRESS, source.client, 8)
            self.assertEqual(result.get("reason"), "recovery_failed")
            self.assertEqual(receipt.read_bytes(), before)
            self.assertEqual(bool(source.calls), stop == 2)
        self.assertTrue(collector.collect(self.home, ADDRESS, venue().client, 8)["complete"])

    def test_plain_previous(self):
        (self.folder / ".retry-previous").write_bytes(b"stray")
        self.assertEqual(collect.saved_state(self.folder), "rebuild")
        self.assertTrue(collector.collect(self.home, ADDRESS, venue().client, 8)["complete"])
        self.assertEqual(
            [p.read_bytes() for p in self.folder.glob("recovery/*/previous")], [b"stray"]
        )

    def test_marker_failure(self):
        original = Path.open

        def fail(path, *args, **kwargs):
            if path.name == ".stage-owner":
                raise OSError("no space")
            return original(path, *args, **kwargs)

        with patch.object(Path, "open", fail), self.assertRaises(OSError):
            with collector.retry_stage(self.folder):
                self.fail("unmarked stage")
        self.assertFalse(list(self.folder.glob(".pw-retry-*")))

    def test_held_restore(self):
        self.cut_retry()
        target = self.folder / "positions.json"
        target.write_bytes(b"later")

        def held(paths):
            if target in paths:
                raise PermissionError("in use")

        with (
            patch.object(collector, "check_replaceable", held),
            self.assertRaises(PermissionError),
        ):
            collector.restore_retry(self.folder)
        self.assertFalse(list(self.folder.glob("recovery/*/positions.json")))
        self.assertEqual(target.read_bytes(), b"later")
        collector.restore_retry(self.folder)
        self.assertEqual(
            [p.read_bytes() for p in self.folder.glob("recovery/*/positions.json")], [b"later"]
        )

    def test_damaged_draft(self):
        file_for(self.folder, "positions").write_bytes(b"[]\n")
        archive = self.folder / "recovery"
        previous = archive / "draft" / ".retry-previous"
        previous.mkdir(parents=True)
        (previous / "plan.json").write_bytes(b"damaged")
        self.assertTrue(collector.collect(self.home, ADDRESS, venue().client, 8)["complete"])
        self.assertEqual(
            [p.read_bytes() for p in archive.glob("*/.retry-previous/plan.json")], [b"damaged"]
        )
        self.assertFalse(previous.exists())

    def test_draft_restart(self):
        self.assertTrue(collector.collect(self.home, ADDRESS, venue().client, 8)["complete"])
        file_for(self.folder, "positions").write_bytes(b"[]\n")
        source = venue()
        interrupt(source.client, "closed_positions")
        self.assertEqual(
            collector.collect(self.home, ADDRESS, source.client, 8)["reason"], "recovery_failed"
        )
        draft = self.folder / "recovery" / "draft"
        replace = Path.replace

        def fail(path, target):
            if target == draft / "positions.json" and (draft / ".retry-previous").exists():
                raise PermissionError("file in use")
            return replace(path, target)

        with patch.object(Path, "replace", fail):
            self.assertEqual(
                collector.collect(self.home, ADDRESS, venue().client, 8)["reason"],
                "recovery_failed",
            )
        self.assertTrue((draft / ".retry-previous").exists())
        resumed = venue()
        self.assertTrue(collector.collect(self.home, ADDRESS, resumed.client, 8)["complete"])
        self.assertFalse(any(name in collector.HISTORIES for name, _ in resumed.calls))
        self.assertFalse((draft / ".retry-previous").exists())

    def test_history_capped(self):
        from polywitness.wallet.verify import read_snapshot

        for route in collector.HISTORIES:
            home = self.home / route
            source = venue()
            self.assertTrue(collector.collect(home, ADDRESS, source.client)["complete"])
            source.add(*(buy(100 + i, CIDS[0]) for i in range(20)), route=route)
            receipt = collector.collect(home, ADDRESS, source.client, 12, 1)
            self.assertFalse(receipt[route]["complete"])
            report = verify(home, ADDRESS)
            self.assertFalse(report["coverage"]["positions"]["complete"])
            self.assertEqual(report["coverage"]["positions"]["count"], 0)
            self.assertEqual(read_snapshot(directory(home, ADDRESS))[2]["positions"], [])
            self.assertFalse(report["cash_by_market"]["balances_differ"])

    def test_interrupted_history_then_positions(self):
        self.assertTrue(collector.collect(self.home, ADDRESS, venue().client, 8)["complete"])
        before = self.saved()
        for endpoint, page in (("activity", 2), ("positions", 3)):
            source = venue()
            interrupt(source.client, endpoint, at=page)
            with self.assertRaises(OSError):
                collector.collect(self.home, ADDRESS, source.client, 4)
            self.assertEqual(self.saved()["positions"], before["positions"])
            self.assertTrue(
                collector.checkpoint_data(self.folder)["positions"].get("earlier_whole")
            )

    def test_only_complete_replacement(self):
        smaller = venue()
        smaller.books["OPEN"].popitem()
        missing = smaller.markets.pop(CIDS[4])
        result = collector.collect(self.home, ADDRESS, smaller.client, 8)
        self.assertFalse(result["complete"])
        self.assertEqual(len(read(self.folder, "positions")), 26)
        self.assertIn(CIDS[4], result["markets"]["estimated"])
        for key in FILES:
            self.assertEqual(read(self.folder, "meta")[key], result[key])
        saved = self.saved()
        with patch.object(collector, "SNAPSHOT_PAGE_LIMIT", 1):
            kept = collector.collect(self.home, ADDRESS, smaller.client, 8)
        self.assertEqual(kept.get("reason"), "snapshot_kept")
        self.assertEqual(self.saved()["positions"], saved["positions"])
        self.assertEqual(kept["positions"]["reason"], "snapshot_page_limit")
        self.assertFalse(kept["positions"]["complete"])
        smaller.markets[CIDS[4]] = missing
        self.assertTrue(collector.collect(self.home, ADDRESS, smaller.client, 8)["complete"])
        self.assertEqual(len(read(self.folder, "positions")), 26)
        self.assertTrue(collector.checkpoint_data(self.folder)["complete"])

    def test_publication_cut_points(self):
        replace = Path.replace
        small = venue()
        small.books["OPEN"].popitem()
        for fail in (*collector.SNAPSHOTS, "meta"):
            with self.subTest(fail=fail):

                def interrupt(path, target):
                    result = replace(path, target)
                    if target == self.folder / (fail + ".json"):
                        raise OSError("simulated interrupted publication")
                    return result

                with patch.object(Path, "replace", interrupt), self.assertRaises(OSError):
                    collector.collect(self.home, ADDRESS, small.client, 8)
                self.assertEqual(self.saved(), self.before)
                self.assertEqual(saved_state(self.folder), "retry")
                self.assertIsNotNone(collector.checkpoint_data(self.folder))
                collector.restore_retry(self.folder)
                self.assertEqual(self.saved(), self.before)
        self.assertTrue(collector.collect(self.home, ADDRESS, small.client, 8)["complete"])
        self.assertEqual(len(read(self.folder, "positions")), 26)

    def test_disk_failure(self):
        original = collector.save
        for failed in (*collector.SNAPSHOTS, "meta", "plan"):
            with self.subTest(failed=failed):

                def save(root, name, data):
                    if name == failed:
                        raise OSError("disk full")
                    return original(root, name, data)

                with patch.object(collector, "save", save), self.assertRaises(OSError):
                    collector.collect(self.home, ADDRESS, venue().client, 8)
                self.assertEqual(self.saved(), self.before)

    def cut_retry(self):
        replace = Path.replace

        def interrupt(path, target):
            result = replace(path, target)
            if target == self.folder / "positions.json":
                raise OSError("interrupted publication")
            return result

        with patch.object(Path, "replace", interrupt), self.assertRaises(OSError):
            collector.collect(self.home, ADDRESS, venue().client, 8)

    def test_recovery_preserves_a_later_edit(self):
        self.cut_retry()
        path = self.folder / "positions.json"
        path.write_bytes(b"[]")
        self.assertTrue(collector.collect(self.home, ADDRESS, venue().client, 8)["complete"])
        self.assertEqual(len(read(self.folder, "positions")), 27)
        self.assertIn(
            b"[]", [p.read_bytes() for p in self.folder.glob("recovery/*/positions.json")]
        )

    def test_damaged_backup(self):
        self.cut_retry()
        (self.folder / ".retry-previous" / "positions.json").write_bytes(b"broken")
        self.assertTrue(collector.collect(self.home, ADDRESS, venue().client, 8)["complete"])
        self.assertIn(
            b"broken",
            [p.read_bytes() for p in self.folder.glob("recovery/*/previous/positions.json")],
        )

    def test_recovery_keeps_newer_checkpoint(self):
        self.cut_retry()
        other = self.home / "newer"
        v = venue()
        v.books["OPEN"].popitem()
        collector.collect(other, ADDRESS, v.client, 8)
        for path in collector.local_files(directory(other, ADDRESS)):
            (self.folder / path.name).write_bytes(path.read_bytes())
        collector.restore_retry(self.folder)
        self.assertEqual(len(read(self.folder, "positions")), 26)
        self.assertTrue(collector.checkpoint_data(self.folder)["complete"])
        self.assertTrue(list(self.folder.glob("recovery/*/previous/plan.json")))


class Outcomes(Case):
    def test_failed_atomic_write(self):
        from polywitness.tape import analyze

        target = self.home / "recording"
        target.parent.mkdir(exist_ok=True)
        target.write_bytes(b"previous")
        real = tempfile.NamedTemporaryFile

        def broken(*a, **kw):
            f = real(*a, **kw)

            def write(data):
                raise OSError("write failure")

            f.write = write
            return f

        with patch.object(tempfile, "NamedTemporaryFile", broken):
            with self.assertRaisesRegex(OSError, "write failure"):
                analyze.atomic(target, b"replacement")
            self.assertEqual(list(self.home.iterdir()), [target])
            with patch.object(Path, "unlink", side_effect=PermissionError("cleanup failure")):
                with self.assertRaisesRegex(OSError, "write failure"):
                    analyze.atomic(target, b"replacement")
        self.assertEqual(target.read_bytes(), b"previous")

    def test_complete(self):
        self.assertEqual(saved_state(self.folder), "new")
        self.assertEqual(self.collect(), ("complete", None))
        view = self.jobs.status(ADDRESS)
        self.assertEqual(view["next"], "refresh")
        job = view["job"]
        self.assertEqual(job["address"], ADDRESS)
        self.assertEqual(job["requests"], len(self.venue.calls))
        # Eight activity and five trade rows, each read again by its head check.
        self.assertEqual(job["rows"], 2 * (8 + 5) + 27 + 3)
        self.assertFalse(job["waiting"])
        self.assertTrue(verify(self.home, ADDRESS)["complete"])

    def test_missing_market_is_not_a_pause(self):
        del self.venue.markets[CIDS[0]]
        self.assertEqual(self.collect(), ("incomplete", None))
        self.assertEqual(saved_state(self.folder), "retry")

    def test_snapshot_reason(self):
        self.venue.put(position("", 40))
        self.assertEqual(self.collect(), ("incomplete", "invalid_snapshot_row"))

    def test_history_reasons(self):
        partial = {name: dict(complete=True) for name in FILES} | dict(complete=False)
        for reason, state in (
            (None, "paused"),
            ("cursor_refused", "paused"),
            ("history_shifted", "paused"),
            ("all_rows_excluded", "incomplete"),
            ("row_wallet_unknown", "incomplete"),
        ):
            with self.subTest(reason=reason):
                meta = partial | dict(trades=dict(complete=False, reason=reason))
                self.assertEqual(outcome(meta, False), (state, reason))

    def test_failed_recovery_names_its_cause(self):
        meta = dict(complete=False, reason="recovery_failed")
        self.assertEqual(outcome(meta, True), ("failed", "venue"))
        self.assertEqual(outcome(meta, False), ("failed", "files"))

    def test_venue_errors(self):
        interrupt(self.venue.client, "trades")
        with patch.object(Reader, "pause"):
            self.assertEqual(self.collect(), ("failed", "venue"))
        self.assertEqual(saved_state(self.folder), "resume")
        for fault in (404, Response(200, b"<html>", {}), ReplyTooLarge()):
            with self.subTest(fault=fault):
                self.venue.faults["trades", self.venue.counts["trades"] + 1] = fault
                self.assertEqual(self.collect("resume"), ("failed", "venue"))
        self.assertEqual(self.collect("resume"), ("complete", None))

    def test_file_errors_after_a_venue_error(self):
        # One retried request must not make a later disk fault look like the venue's.
        self.venue.faults["activity", 1] = OSError("dropped")
        with (
            patch.object(Reader, "pause"),
            patch.object(collector, "snapshot", side_effect=PermissionError("open elsewhere")),
        ):
            self.assertEqual(self.collect(), ("failed", "files"))

    def test_unexpected_error(self):
        log = io.StringIO()
        with (
            contextlib.redirect_stderr(log),
            patch.object(collect, "collect", side_effect=AssertionError("cause")),
        ):
            self.assertEqual(self.collect(), ("failed", "unexpected"))
        self.assertIn("AssertionError: cause", log.getvalue())

    def test_busy_folder(self):
        with exclusive(self.folder):
            self.assertEqual(self.collect(), ("failed", "busy"))
        self.assertFalse(self.venue.calls)

    def test_own_leftover_lock(self):
        self.folder.mkdir(parents=True)
        lock = self.folder / "collect.lock"
        lock.write_text(json.dumps(dict(pid=os.getpid(), started=1)))
        self.assertEqual(self.collect(), ("complete", None))
        lock.write_text(json.dumps(dict(pid=os.getpid() + 1, started=1)))
        with patch("polywitness.wallet.lock.alive", return_value=True):
            self.assertEqual(self.collect("refresh"), ("failed", "busy"))
        self.assertTrue(lock.exists())

    def test_low_disk(self):
        usage = namedtuple("usage", "free")
        with patch("shutil.disk_usage", return_value=usage(collect.DISK_FLOOR - 1)):
            self.assertEqual(self.collect(), ("failed", "disk"))
        self.assertFalse(self.venue.calls)
        with patch("shutil.disk_usage", return_value=usage(collect.DISK_FLOOR)):
            self.assertEqual(self.collect("resume"), ("complete", None))
        full = [usage(collect.DISK_FLOOR)] * 3 + [usage(0)]
        with patch("shutil.disk_usage", side_effect=full):
            before = len(self.venue.calls)
            self.assertEqual(self.collect("refresh"), ("failed", "disk"))
        self.assertEqual(len(self.venue.calls), before + 3)

    def test_wrong_address_offers_no_resume(self):
        self.venue.history["activity"].clear()
        self.venue.accounts = {ADDRESS: [SIBLING]}
        self.venue.add(reward(5, proxy_wallet=SIBLING))
        self.assertEqual(self.collect(), ("incomplete", "all_rows_excluded"))
        self.assertEqual(self.jobs.status(ADDRESS)["next"], "retry")

    def test_saved_state(self):
        self.assertEqual(self.collect(), ("complete", None))
        meta = read(self.folder, "meta")
        for change, expected in (
            (dict(walk=4), "rebuild"),
            (dict(complete="yes", trades=3), "rebuild"),
            (dict(complete=False), "retry"),
            (dict(complete=False, trades=dict(complete=False)), "resume"),
        ):
            with self.subTest(change=change):
                file_for(self.folder, "meta").write_text(json.dumps(meta | change))
                self.assertEqual(saved_state(self.folder), expected)
        file_for(self.folder, "meta").write_text("[")
        self.assertEqual(saved_state(self.folder), "rebuild")


class Budget(Case):
    page_size, max_pages = 2, 1

    def test_pause(self):
        self.assertEqual(self.collect(), ("paused", None))
        self.assertEqual(self.jobs.status(ADDRESS)["next"], "resume")
        first = len(self.venue.calls)
        self.assertEqual(self.collect("resume"), ("paused", None))
        self.assertLess(len(self.venue.calls), 2 * first + 2)


class Running(Case):
    def hold(self, endpoint="activity"):
        """Keep the first request of an endpoint open until the test lets go."""
        reached, go = threading.Event(), threading.Event()
        self.addCleanup(go.set)

        def hook():
            reached.set()
            go.wait(20)

        self.venue.hooks[endpoint, 1] = hook
        return reached, go

    def test_one_job(self):
        reached, go = self.hold()
        self.jobs.start(ADDRESS, "new")
        self.assertTrue(reached.wait(5))
        first = self.jobs.job
        for address in (ADDRESS, "0x" + "0" * 40):
            with self.assertRaisesRegex(collect.Refused, "already running"):
                self.jobs.start(address, "new")
        self.assertIs(self.jobs.job, first)
        self.assertIsNone(self.jobs.status(ADDRESS)["next"])
        self.jobs.stop()
        self.assertEqual(self.jobs.status()["job"]["state"], "stopping")
        go.set()
        self.assertEqual(self.finish(), ("stopped", None))
        self.assertEqual(self.jobs.status(ADDRESS)["next"], "resume")

    def test_stale_page(self):
        self.assertEqual(self.collect(), ("complete", None))
        before = file_for(self.folder, "meta").read_bytes()
        for expected in ("new", "resume", ""):
            with self.assertRaisesRegex(collect.Refused, "changed"):
                self.jobs.start(ADDRESS, expected)
        self.assertEqual(file_for(self.folder, "meta").read_bytes(), before)

    def test_stop_during_retry_wait(self):
        self.venue.faults["activity", 1] = 429
        self.jobs.start(ADDRESS, "new")
        with patch("polywitness.wallet.client.parse_retry_after", return_value=900):
            wait(lambda: self.jobs.job.waiting)
            self.assertTrue(self.jobs.status()["job"]["waiting"])
            self.jobs.stop()
            self.assertEqual(self.finish(), ("stopped", None))
        self.assertFalse(self.jobs.job.waiting)
        self.assertEqual(len(self.venue.calls), 1)

    def test_waits_for_an_audit(self):
        self.audits.active.add(self.folder)
        self.jobs.start(ADDRESS, "new")
        time.sleep(0.15)
        self.assertEqual(self.state(), ("running", None))
        self.assertFalse(self.venue.calls)
        self.jobs.stop()
        self.assertEqual(self.finish(), ("stopped", None))
        self.jobs.start(ADDRESS, "new")
        self.audits.active.clear()
        self.assertEqual(self.finish(), ("complete", None))

    def test_no_audit_meanwhile(self):
        reached, go = self.hold("trades")
        self.jobs.start(ADDRESS, "new")
        self.assertTrue(reached.wait(5))
        with patch.object(WalletAudits, "compute", return_value=None):
            job = self.audits.start(SimpleNamespace(fee=None), self.home, ADDRESS)
            self.assertIsNone(job)
            other = "0x" + "1" * 40
            directory(self.home, other).mkdir()
            job = self.audits.start(SimpleNamespace(fee=None), self.home, other)
            self.assertIsNotNone(job, "only the collected wallet must wait")
            job.result(5)
        self.assertFalse(self.audits.active)
        with patch.object(collect, "saved_state", side_effect=AssertionError("file read")):
            self.assertIsNone(self.jobs.status(ADDRESS)["next"])
            self.assertIsNone(self.jobs.status(other)["next"])
        go.set()
        self.assertEqual(self.finish(), ("complete", None))

    def test_no_request_deadline(self):
        from polywitness.http import request_deadline

        token = request_deadline.set(time.monotonic() - 1)
        self.addCleanup(request_deadline.reset, token)
        self.assertEqual(self.collect(), ("complete", None))

    def test_thread_failure(self):
        with patch.object(threading.Thread, "start", side_effect=RuntimeError):
            with self.assertRaises(RuntimeError):
                self.jobs.start(ADDRESS, "new")
        # This thread never ran, so nothing can wait for it.
        self.addCleanup(setattr, self.jobs, "thread", None)
        self.assertIsNone(self.jobs.job)

    def test_close(self):
        reached, go = self.hold()
        self.jobs.start(ADDRESS, "new")
        self.assertTrue(reached.wait(5))
        self.addCleanup(self.jobs.thread.join, 20)
        threading.Timer(0.1, go.set).start()
        self.jobs.close()
        self.assertEqual(self.state(), ("stopped", None))
        self.assertFalse((self.folder / "collect.lock").exists())


class Requests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.app = Dashboard(self.home / "home", self.home / "demo")
        self.server = Server(("127.0.0.1", 0), self.app, handler=Page)
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        threading.Thread(target=self.server.serve_forever, args=(0.01,), daemon=True).start()
        self.host = "127.0.0.1:" + str(self.server.server_port)
        bucket = patch("polywitness.http.TokenBucket.wait")
        bucket.start()
        self.addCleanup(bucket.stop)

    def allow(self):
        self.venue = venue()
        self.jobs = self.app.allow_collection(1000, 1000, self.venue)
        self.addCleanup(self.jobs.close)
        self.good = [
            ("Host", self.host),
            ("Origin", "http://" + self.host),
            ("X-Collect-Key", self.jobs.key),
            ("X-Wallet", ADDRESS),
        ]

    def ask(self, method, path, headers=(), body=b""):
        client = http.client.HTTPConnection(*self.server.server_address, timeout=5)
        try:
            client.putrequest(method, path, skip_host=True, skip_accept_encoding=True)
            for name, value in headers:
                client.putheader(name, value)
            client.endheaders(body or None)
            try:
                reply = client.getresponse()
            except http.client.HTTPException, OSError:
                return "no reply", None
            data = reply.read()
            self.assertIsNone(reply.getheader("Access-Control-Allow-Origin"))
            try:
                return reply.status, json.loads(data)
            except ValueError:
                return reply.status, data
        finally:
            client.close()

    def change(self, name, *values):
        kept = [item for item in self.good if item[0] != name]
        return kept + [(name, value) for value in values]

    def test_off_by_default(self):
        host = [("Host", self.host)]
        self.assertEqual(self.ask("GET", "/api/mode", host)[1], dict(demo=False, tape=False))
        self.assertEqual(self.ask("GET", "/api/collect", host)[0], 404)
        for path in ("start", "stop"):
            headers = [*host, ("X-Wallet", ADDRESS), ("X-Collect-Key", "")]
            status, _ = self.ask("POST", f"/api/collect/{path}?expected=new", headers)
            self.assertEqual(status, 501)
        self.assertFalse((self.home / "home").exists())

    def test_refused_requests(self):
        self.allow()
        port = self.host.split(":")[1]
        reads = {
            "no key": self.change("X-Collect-Key"),
            "wrong key": self.change("X-Collect-Key", self.jobs.key[:-1] + "!"),
            "short key": self.change("X-Collect-Key", self.jobs.key[:-1]),
            "empty key": self.change("X-Collect-Key", ""),
            "two keys": self.change("X-Collect-Key", self.jobs.key, self.jobs.key),
            "foreign text": self.change("X-Collect-Key", "é"),
        }
        for name in (
            "intranet",
            ".".join("1005"),
            "0.0.0.0",
            "[2001:db8::1]",
            "evil.localhost",
        ):
            host = f"{name}:{port}"
            reads[name] = [
                ("Host", host),
                ("Origin", "http://" + host),
                *self.good[2:],
            ]
        writes = {
            "no origin": self.change("Origin"),
            "null origin": self.change("Origin", "null"),
            "other port": self.change("Origin", "http://127.0.0.1:1"),
            "other name": self.change("Origin", "http://localhost:" + port),
            "https": self.change("Origin", "https://" + self.host),
            "two origins": self.change("Origin", *["http://" + self.host] * 2),
            "another site": [*self.good, ("Sec-Fetch-Site", "cross-site")],
            "another port's page": [*self.good, ("Sec-Fetch-Site", "same-site")],
            "chunked": [*self.good, ("Transfer-Encoding", "chunked")],
            "body": [*self.good, ("Content-Length", "2")],
        }
        start = "/api/collect/start?expected=new"
        for name, headers in (reads | writes).items():
            with self.subTest(name, method="POST"):
                for path in (start, "/api/collect/stop"):
                    status, answer = self.ask("POST", path, headers)
                    self.assertEqual(status, 403, answer)
                    self.assertNotIn(ADDRESS, json.dumps(answer))
        for name, headers in reads.items():
            with self.subTest(name, method="GET"):
                self.assertEqual(self.ask("GET", "/api/collect", headers)[0], 403)
        for method, path, status in (
            ("GET", start, 404),
            ("GET", "/api/collect/stop", 404),
            ("POST", "/api/collect", 501),
            ("POST", "/api/wallet", 501),
            ("OPTIONS", start, 501),
        ):
            with self.subTest(method=method, path=path):
                self.assertEqual(self.ask(method, path, self.good)[0], status)
        self.assertIsNone(self.jobs.job)
        self.assertFalse((self.home / "home").exists())
        self.assertFalse(self.venue.calls)

    def test_collect(self):
        self.allow()
        # A browser sends no Origin when a page reads from its own server.
        self.assertEqual(
            self.ask("GET", "/api/collect", self.change("Origin")),
            (200, dict(job=None, next="new")),
        )
        gate = threading.Event()
        self.addCleanup(gate.set)
        self.venue.hooks["trades", 1] = lambda: gate.wait(20)
        start = "/api/collect/start?expected="
        status, answer = self.ask("POST", start + "new", self.good)
        self.assertEqual((status, answer["job"]["state"]), (200, "running"))
        wait(lambda: self.venue.counts["trades"])
        status, answer = self.ask("POST", start + "resume", self.good)
        self.assertEqual((status, answer["reason"]), (409, "collect_conflict"))
        status, answer = self.ask("GET", "/api/wallet", self.good)
        self.assertEqual((status, answer["status"]), (202, "computing"))
        self.assertIs(answer.get("collecting"), True)
        gate.set()
        self.jobs.thread.join(10)
        wait(lambda: self.ask("GET", "/api/wallet", self.good)[0] == 200)
        status, answer = self.ask("GET", "/api/wallet", self.good)
        self.assertTrue(answer["audit"]["complete"])
        status, answer = self.ask("GET", "/api/collect", self.good)
        self.assertEqual((answer["job"]["state"], answer["next"]), ("complete", "refresh"))
        status, answer = self.ask("POST", "/api/collect/stop", self.good)
        self.assertEqual((status, answer["job"]["state"]), (200, "complete"))

    def test_stop(self):
        self.allow()
        gate = threading.Event()
        self.addCleanup(gate.set)
        self.venue.hooks["trades", 1] = lambda: gate.wait(20)
        self.ask("POST", "/api/collect/start?expected=new", self.good)
        wait(lambda: self.venue.counts["trades"])
        calls = len(self.venue.calls)
        status, answer = self.ask("POST", "/api/collect/stop", self.good)
        self.assertEqual((status, answer["job"]["state"]), (200, "stopping"))
        gate.set()
        self.jobs.thread.join(10)
        status, answer = self.ask("GET", "/api/collect", self.good)
        self.assertEqual((answer["job"]["state"], answer["next"]), ("stopped", "resume"))
        self.assertEqual(len(self.venue.calls), calls)

    def test_terminal_stays_readable(self):
        self.allow()
        log = io.StringIO()
        with contextlib.redirect_stderr(log):
            for method in ("GET", "POST"):
                for target in ("[/api/collect", "[::1/api/collect/start"):
                    self.assertEqual(self.ask(method, "http://" + target, self.good)[0], 400)
            for error in (ConnectionResetError, ConnectionAbortedError, TimeoutError):
                try:
                    raise error
                except OSError:
                    self.server.handle_error(None, ("127.0.0.1", 1))
            self.assertEqual(log.getvalue(), "")
            for error in (KeyError("a real fault"), PermissionError("a file fault")):
                try:
                    raise error
                except KeyError, PermissionError:
                    self.server.handle_error(None, ("127.0.0.1", 1))
        self.assertIn("a real fault", log.getvalue())
        self.assertIn("a file fault", log.getvalue())

    def test_address(self):
        self.allow()
        start = "/api/collect/start?expected=new"
        for address in ("", "0x12", "../" + ADDRESS, ADDRESS + "/.."):
            with self.subTest(address=address):
                headers = self.change("X-Wallet", address)
                self.assertEqual(self.ask("POST", start, headers)[0], 400)
        self.assertEqual(self.ask("POST", start, self.change("X-Wallet"))[0], 400)
        self.assertFalse((self.home / "home").exists())

    def test_key_stays_private(self):
        self.allow()
        host = [("Host", self.host)]
        self.assertGreaterEqual(len(self.jobs.key), 43)
        self.assertNotEqual(self.jobs.key, Collections(None, None, 1, 1).key)
        for path in ("/", "/api/mode", "/api/collect", "/api/tape/health", "/nothing"):
            status, answer = self.ask("GET", path, host)
            text = answer if isinstance(answer, bytes) else json.dumps(answer).encode()
            self.assertNotIn(self.jobs.key.encode(), text)
        self.assertIs(self.ask("GET", "/api/mode", host)[1]["collect"], True)

    def test_loopback(self):
        for name in ("localhost", "127.0.0.1", ".".join(("127", "8", "8", "8")), "::1"):
            self.assertTrue(loopback(name))
        for name in (
            "",
            "wpad",
            "0.0.0.0",
            "::",
            ".".join(("192", "168", "1", "9")),
            "localhost.example",
        ):
            self.assertFalse(loopback(name))

    def test_port_is_not_shared_on_windows(self):
        self.assertEqual(Server.allow_reuse_address, os.name != "nt")


class Startup(unittest.TestCase):
    def serve(self, bind="127.0.0.1", **options):
        output = io.StringIO()
        with (
            tempfile.TemporaryDirectory() as tmp,
            contextlib.redirect_stdout(output),
            patch.object(Server, "serve_forever", side_effect=KeyboardInterrupt),
            patch.object(Collections, "close", autospec=True) as close,
        ):
            with self.assertRaises(KeyboardInterrupt):
                serve(dict(bind=bind, port=0), Path(tmp), **options)
        return output.getvalue(), close

    def test_link(self):
        output, close = self.serve(collect=(2, 3))
        close.assert_called_once()
        jobs = close.call_args.args[0]
        self.assertRegex(output, r": http://" + r"127\.0\.0\.1:\d+/#collect=" + jobs.key + "\n")
        self.assertEqual(jobs.budget, (2, 3))

    def test_no_link_by_default(self):
        output, close = self.serve()
        self.assertNotIn("collect", output.lower())
        close.assert_not_called()

    def test_refused_settings(self):
        for options, message in (
            (dict(demo=True), "--demo"),
            (dict(bind="0.0.0.0"), "loopback"),
            (dict(bind=".".join(("192", "168", "1", "9"))), "loopback"),
        ):
            settings = dict(bind=options.pop("bind", "127.0.0.1"), port=0)
            with (
                self.subTest(message),
                patch("polywitness.web.server.Server", side_effect=AssertionError),
                self.assertRaisesRegex(ValueError, message),
            ):
                serve(settings, Path("unused"), collect=(1, 1), **options)

    def test_command_line(self):
        for flags, expected in (([], None), (["--allow-collect"], (1000, 1000))):
            with patch("polywitness.web.server.serve", return_value=0) as run:
                self.assertEqual(main(["dash", *flags]), 0)
            self.assertEqual(run.call_args.args[-1], expected)


class Lock(unittest.TestCase):
    def test_release_outlasts_a_reader(self):
        with tempfile.TemporaryDirectory() as tmp:
            lock = Path(tmp) / "collect.lock"
            lock.write_text("{}")
            unlink = Path.unlink
            busy = [PermissionError(), PermissionError(), None]

            def attempt(path, **options):
                if error := busy.pop(0):
                    raise error
                return unlink(path, **options)

            with patch.object(Path, "unlink", attempt), patch("time.sleep"):
                release(lock)
            self.assertFalse(lock.exists())

    def test_a_lock_that_cannot_be_removed_names_no_owner(self):
        with tempfile.TemporaryDirectory() as tmp, patch("polywitness.wallet.lock.time.sleep"):
            root = Path(tmp)
            with patch.object(Path, "unlink", side_effect=PermissionError):
                with exclusive(root):
                    pass
            self.assertEqual((root / "collect.lock").read_text(), "{}")
            with exclusive(root):
                owner = json.loads((root / "collect.lock").read_bytes())
            self.assertEqual(owner["pid"], os.getpid())

    def test_failure_keeps_the_first_error(self):
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch("polywitness.wallet.lock.time.sleep"),
            self.assertRaises(Exception) as caught,
        ):
            with patch.object(Path, "unlink", side_effect=PermissionError):
                with exclusive(Path(tmp)):
                    raise collect.Stopped
        self.assertIsInstance(caught.exception, collect.Stopped)


if __name__ == "__main__":
    unittest.main()
