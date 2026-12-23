"""Local corruption and interrupted recovery using synthetic wallet folders."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from polywitness.wallet import collector
from polywitness.wallet.collector import collect, directory, file_for, read, save
from polywitness.wallet.verify import verify

from .fakev2 import ADDRESS, account, shift


class Recovery(unittest.TestCase):
    def setUp(self):
        self.separate()

    def recover(self, source=None, **kwargs):
        try:
            return collect(self.home, ADDRESS, source or account(3, 0.8), **kwargs)
        except (ValueError, TypeError, AttributeError, KeyError, OSError) as exc:
            self.fail(f"unstructured collection failure: {exc}")

    def check(self, name, damaged):
        try:
            report = verify(self.home, ADDRESS)
        except ValueError as exc:
            self.fail(f"damaged folder mistaken for absent snapshot: {exc}")
        self.assertFalse(report["complete"])
        result = self.recover()
        self.assertTrue(result["complete"], result)
        report = verify(self.home, ADDRESS)
        self.assertTrue(report["complete"])
        self.assertEqual(report["generation"], result["generation"])
        self.assertAlmostEqual(report["mark_value"], 2.4)
        if damaged is not None:
            filename = file_for(self.root, name).name
            self.assertTrue(
                any(
                    path.read_bytes() == damaged
                    for path in (self.root / "recovery").glob("*/" + filename)
                )
            )

    def separate(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.root = directory(self.home, ADDRESS)

    def test_walk_four(self):
        from polywitness.web.server import Dashboard

        meta = collect(self.home, ADDRESS, account())
        meta["walk"] = 4
        for name in ("combo_activity", "combo_positions", "events"):
            meta.pop(name, None)
            file_for(self.root, name).unlink(missing_ok=True)
        save(self.root, "meta", meta)
        before = file_for(self.root, "meta").read_bytes()
        dashboard = Dashboard(self.home, self.home / "sample")
        for result in (verify(self.home, ADDRESS), dashboard.wallet(ADDRESS, False)["audit"]):
            self.assertFalse(result["complete"])
            self.assertEqual(
                {r["endpoint"]: r["reason"] for r in result["reasons"]},
                {name: "legacy_receipt" for name in collector.FILES},
            )
            self.assertFalse(any(p["complete"] for p in result["coverage"].values()))
        self.check("meta", before)

    def test_broken_files(self):
        for name in ("positions", "closed_positions", "markets", "activity", "trades", "meta"):
            for damage in ("missing", "truncated", "shape"):
                with self.subTest(name=name, damage=damage):
                    self.separate()
                    self.assertTrue(collect(self.home, ADDRESS, account(3))["complete"])
                    path = file_for(self.root, name)
                    if damage == "missing":
                        path.unlink()
                        data = None
                    else:
                        data = path.read_bytes()[:-3] if damage == "truncated" else b"[null]"
                        path.write_bytes(data)
                    self.check(name, data)

    def test_metadata_shapes(self):
        for partial in (
            {},
            {"walk": 3, "activity": {"reason": "history_shifted"}},
            {"walk": 3, "complete": True},
        ):
            with self.subTest(partial=partial):
                self.separate()
                save(self.root, "meta", partial)
                self.check("meta", file_for(self.root, "meta").read_bytes())
        for name in ("activity", "trades", "positions", "markets", "closed_positions"):
            for bad in (
                "invalid",
                dict(complete="yes"),
                dict(count=True),
                dict(count=42),
                dict(pages=-1),
                dict(refresh=True),
                dict(limit=0),
            ):
                with self.subTest(name=name, bad=bad):
                    self.separate()
                    meta = collect(self.home, ADDRESS, account(3))
                    meta[name] = bad if isinstance(bad, str) else {**meta[name], **bad}
                    save(self.root, "meta", meta)
                    self.check("meta", file_for(self.root, "meta").read_bytes())

    def test_failed_repair(self):
        self.assertTrue(collect(self.home, ADDRESS, account(3))["complete"])
        path = file_for(self.root, "markets")
        path.write_bytes(b"{")
        original = {
            n: file_for(self.root, n).read_bytes()
            for n in ("activity", "positions", "markets", "meta")
        }
        broken = account(4, 0.8)
        broken.transport.markets.clear()
        meta = self.recover(broken)
        self.assertFalse(meta["complete"])
        self.assertEqual(meta.get("reason"), "recovery_pending")
        self.assertIsNone(meta.get("generation"))
        for name, data in original.items():
            self.assertEqual(file_for(self.root, name).read_bytes(), data)
        self.assertFalse(verify(self.home, ADDRESS)["complete"])
        self.assertTrue(self.recover(account(4, 0.9))["complete"])
        self.assertAlmostEqual(verify(self.home, ADDRESS)["mark_value"], 3.6)

    def test_pending_and_interrupted_recovery(self):
        self.assertTrue(collect(self.home, ADDRESS, account(4))["complete"])
        baseline = file_for(self.root, "activity").read_bytes()
        first = account(8, 0.8)
        shift(first, "activity", "trades")
        source = account(8, 0.8)
        self.assertFalse(collect(self.home, ADDRESS, first, 3)["complete"])
        self.assertFalse(collect(self.home, ADDRESS, source, 3, 1)["complete"])
        pending = file_for(self.root, "activity.pending")
        pending.write_bytes(b"broken")
        partial = self.recover(source, page_size=3, max_pages=1)
        self.assertFalse(partial["complete"])
        self.assertEqual(file_for(self.root, "activity").read_bytes(), baseline)
        self.assertFalse(verify(self.home, ADDRESS)["complete"])
        for _ in range(10):
            meta = self.recover(source, page_size=3, max_pages=1)
            if meta["complete"]:
                break
        self.assertTrue(meta["complete"])
        self.assertTrue(
            any(
                p.read_bytes() == b"broken"
                for p in (self.root / "recovery").glob("*/activity.pending.jsonl")
            )
        )
        self.assertEqual(len(read(self.root, "activity")), 8)
        self.assertTrue(verify(self.home, ADDRESS)["complete"])

    def test_unreadable_local_input(self):
        collect(self.home, ADDRESS, account(3))
        original = collector.read

        def unavailable(root, name, *args, **kwargs):
            if name == "positions":
                raise PermissionError("synthetic read failure")
            return original(root, name, *args, **kwargs)

        with patch.object(collector, "read", unavailable):
            result = self.recover()
        self.assertFalse(result["complete"])
        self.assertEqual(result.get("reason"), "recovery_failed")
        self.assertIsNone(result.get("generation"))
        self.assertTrue(verify(self.home, ADDRESS)["complete"])

    def test_interrupted_promotion(self):
        replace = Path.replace

        def pause(path, target):
            if target == file_for(self.root, name):
                raise BlockingIOError("synthetic write failure")
            return replace(path, target)

        for name in collector.FILES:
            with self.subTest(name=name):
                self.separate()
                collect(self.home, ADDRESS, account(3))
                file_for(self.root, "positions").write_bytes(b"{")
                with patch.object(Path, "replace", pause):
                    partial = self.recover(account(4))
                self.assertFalse(partial["complete"])
                self.assertEqual(partial.get("reason"), "recovery_failed")
                self.assertIsNone(partial.get("generation"))
                report = verify(self.home, ADDRESS)
                self.assertFalse(report["complete"])
                self.assertIsNone(report["generation"])
                final = self.recover(account(4))
                self.assertTrue(final["complete"])
                report = verify(self.home, ADDRESS)
                self.assertTrue(report["complete"])
                self.assertEqual(final["generation"], report["generation"])

    def test_draft_cleanup_after_publication(self):
        unlink = Path.unlink

        def cleanup(path, *args, **kwargs):
            if path == draft:
                observed.append(verify(self.home, ADDRESS))
                if failure == "persistent" or (failure == "once" and len(observed) == 1):
                    raise BlockingIOError("synthetic draft sharing failure")
            return unlink(path, *args, **kwargs)

        for failure in ("none", "once", "persistent"):
            with self.subTest(failure=failure):
                self.separate()
                first = self.recover(account(2))
                self.assertTrue(first["complete"])
                damaged = file_for(self.root, "positions")
                damaged.write_bytes(b'{"broken":')
                saved = {p.name: p.read_bytes() for p in collector.local_files(self.root)}
                archive = self.root / "recovery"
                draft = file_for(archive / "draft", "meta")
                observed = []
                with patch.object(Path, "unlink", cleanup):
                    result = self.recover(account(3, 0.8))
                    self.assertTrue(observed)
                    self.assertTrue(observed[0]["complete"])
                    self.assertTrue(result["complete"])
                    self.assertNotIn("reason", result)
                    self.assertEqual(result["generation"], observed[0]["generation"])
                    self.assertNotEqual(result["generation"], first["generation"])
                    report = verify(self.home, ADDRESS)
                    self.assertTrue(report["complete"])
                    self.assertEqual(report["generation"], result["generation"])
                    self.assertAlmostEqual(report["mark_value"], 2.4)
                    (evidence,) = [p for p in archive.iterdir() if p.name != "draft"]

                    damaged.write_bytes(b"[")
                    fresh = account(4, 0.9)
                    final = self.recover(fresh)
                self.assertGreater(len(observed), 1)
                self.assertTrue(final["complete"])
                self.assertNotEqual(final["generation"], result["generation"])
                self.assertEqual(set(fresh.transport.counts), set(collector.FILES) - {"events"})
                report = verify(self.home, ADDRESS)
                self.assertTrue(report["complete"])
                self.assertEqual(report["generation"], final["generation"])
                self.assertAlmostEqual(report["mark_value"], 3.6)
                self.assertEqual(len(read(self.root, "activity")), 4)
                for name, data in saved.items():
                    self.assertEqual((evidence / name).read_bytes(), data)

    def test_missing_metadata_dashboard(self):
        from polywitness.web.server import Dashboard

        collect(self.home, ADDRESS, account(3))
        file_for(self.root, "meta").unlink()
        app = Dashboard(self.home, self.home / "sample")
        with patch.object(
            app.client, "summary", side_effect=AssertionError("lost local evidence")
        ):
            view = app.wallet(ADDRESS, False)
        self.assertFalse(view["audit"]["complete"])
        self.assertIsNone(view["audit"]["generation"])
        self.assertEqual(len(view["activity"]), 3)
        self.assertAlmostEqual(view["audit"]["buys"], 0.3)

    def test_recovery_orderings(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Event

        from polywitness.web.server import Dashboard

        collect(self.home, ADDRESS, account(3))
        app = Dashboard(self.home, self.home / "sample")
        initial = app.wallet(ADDRESS, False)
        self.assertEqual(len(initial["activity"]), 3)
        file_for(self.root, "positions").write_bytes(b"{")
        entered, release = Event(), Event()
        replace = Path.replace

        def pause(path, target):
            result = replace(path, target)
            if target == file_for(self.root, "activity"):
                entered.set()
                self.assertTrue(release.wait(5))
            return result

        with patch.object(Path, "replace", pause), ThreadPoolExecutor(1) as pool:
            pending = pool.submit(self.recover, account(4, 0.8))
            try:
                self.assertTrue(entered.wait(3))
                with self.assertRaises(BlockingIOError):
                    collect(self.home, ADDRESS, account())
                view = app.wallet(ADDRESS, False)
                self.assertFalse(view["audit"]["complete"])
                self.assertIsNone(view["audit"]["generation"])
                self.assertTrue(view["audit"]["incomplete_walk_warning"])
                self.assertAlmostEqual(view["audit"]["buys"], 0.1 * len(view["activity"]))
            finally:
                release.set()
            meta = pending.result(5)
        after = app.wallet(ADDRESS, False)
        self.assertTrue(after["audit"]["complete"])
        self.assertEqual(after["audit"]["generation"], meta["generation"])
        self.assertNotEqual(meta["generation"], initial["audit"]["generation"])
        self.assertAlmostEqual(after["audit"]["mark_value"], 3.2)
        self.assertEqual(len(after["activity"]), 4)
