"""Sample and public profile documents tested without a browser or network."""

import copy
import json
import sqlite3
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import Mock, patch

from research_space.service import Conflict, Desk


def document(title="Altitude", demo=True):
    wallet = dict(
        wallet="demo:polymarket:sample a" if demo else "public:polymarket:0x" + "a" * 40,
        name="Cedar",
    )
    note = dict(
        **wallet, observed=1, written=2, metric="PnL", unit="USD", value="-1.25", text=title
    )
    return dict(
        format="pw-research/1",
        scope="sample" if demo else "public",
        notes=[note],
        wallets=[wallet],
        markets=["0x" + "a" * 64],
    )


class ResearchSyncTests(unittest.TestCase):
    def setUp(self):
        self.path = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.client = Mock()
        self.desk = self.open()

    def open(self, demo=True):
        desk = Desk(self.path, demo, self.client)
        self.addCleanup(desk.close)
        return desk

    def tearDown(self):
        self.client.transport.request.assert_not_called()

    def request(self, desk, action="pull", **args):
        return dict(
            action=action,
            instance=desk.instance,
            space=desk.status()["space"],
            demo=desk.demo,
            **args,
        )

    def write(self, base, doc):
        return self.desk.apply(self.request(self.desk, "publish", base=base, document=doc))

    def test_erase_removes_current_and_previous_text_from_database_pages(self):
        # Exercise builds where SQLite defaults to retaining freed cells.
        connect = sqlite3.connect

        def default_off(*args, **kwargs):
            db = connect(*args, **kwargs)
            db.execute("pragma secure_delete=off")
            return db

        self.desk.close()
        with patch.object(sqlite3, "connect", default_off):
            self.desk = self.open()
        path = self.path / "sample" / "research.sqlite"
        for i, marker in enumerate(["earlier-pw-sample", "current-pw-sample"]):
            doc = document(marker * 60)
            doc["notes"] = [dict(doc["notes"][0], written=n) for n in range(10, 60)]
            self.write(i, doc)
        for marker in [b"earlier-pw-sample", b"current-pw-sample"]:
            self.assertTrue(marker in path.read_bytes())
        self.desk.apply(self.request(self.desk, "erase", base=2))
        self.desk.close()
        for marker in [b"earlier-pw-sample", b"current-pw-sample"]:
            self.assertFalse(marker in path.read_bytes())
        opened = self.open()
        self.assertEqual(opened.db.execute("pragma secure_delete").fetchone(), (1,))
        self.assertEqual(opened.db.execute("pragma integrity_check").fetchone(), ("ok",))
        self.assertEqual(opened.apply(self.request(opened))["generation"], 3)

    def test_publish_read_revert_and_erase(self):
        d = self.desk
        before = d.status()
        self.assertIsNone(d.apply(self.request(d))["current"])
        a = document()
        saved = self.write(0, a)
        self.assertEqual(saved["generation"], 1)
        a["notes"].clear()
        saved["current"]["wallets"].clear()
        self.assertEqual(self.write(1, document())["generation"], 1)
        with self.assertRaises(Conflict):
            self.write(0, document("old"))
        b = document("Second")
        changed = self.write(1, b)
        self.assertEqual(changed["previous"], document())
        restored = d.apply(self.request(d, "restore", base=2))
        self.assertEqual(restored["current"], document())
        self.assertEqual(restored["previous"], b)
        self.assertEqual(restored["generation"], 3)
        self.assertEqual(d.status(), before)
        self.assertNotIn("Altitude", json.dumps(d.status()))
        old = self.request(d, "erase", base=3)
        d.close()
        d = self.open()
        self.assertEqual(d.apply(self.request(d))["current"], document())
        with self.assertRaises(Conflict):
            d.apply(old)
        erased = d.apply(self.request(d, "erase", base=3))
        self.assertEqual(erased["generation"], 4)
        self.assertIsNone(erased["current"])
        self.assertIsNone(erased["previous"])
        with self.assertRaises(ValueError):
            d.apply(self.request(d, "restore", base=4))
        with self.assertRaises(Conflict):
            d.apply(self.request(d, "publish", base=0, document=document()))

    def test_concurrent_changes_require_review(self):
        gate = threading.Barrier(2)

        def publish(title):
            gate.wait(3)
            try:
                self.write(0, document(title))
                return "saved"
            except Conflict:
                return "held"

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(publish, ["Left", "Right"]))
        self.assertCountEqual(results, ["saved", "held"])
        self.assertEqual(self.desk.apply(self.request(self.desk))["generation"], 1)

    def test_wrong_scopes_and_mixed_data_do_not_alter_either_workspace(self):
        d = self.desk
        other = self.open(False)
        exposed = document(demo=False)
        with self.assertRaises(Conflict):
            d.apply(self.request(other))
        with self.assertRaises(Conflict):
            d.apply(dict(self.request(d), demo=False))
        with self.assertRaises(Conflict):
            self.write(False, document())
        with self.assertRaises(ValueError):
            self.write(0, exposed)
        with self.assertRaises(ValueError):
            self.write(0, dict(exposed, scope="sample"))
        with self.assertRaises(ValueError):
            other.apply(self.request(other, "publish", base=0, document=document()))
        self.assertEqual(
            other.apply(self.request(other, "publish", base=0, document=exposed))["current"],
            exposed,
        )
        self.assertIsNone(d.apply(self.request(d))["current"])

    def test_only_bounded_passive_research(self):
        valid = document()
        for bad in [
            dict(valid, minutes=10),
            dict(valid, markets=valid["markets"] * 2),
            dict(valid, wallets=valid["wallets"] * 2),
            dict(valid, notes=valid["notes"] * 2),
            dict(valid, notes=[{}]),
            dict(valid, format="future"),
            dict(valid, markets=[{}]),
            dict(valid, markets=["0x" + "1" * 63]),
            dict(valid, wallets=[dict(valid["wallets"][0], run=True)]),
        ]:
            with self.assertRaises(ValueError):
                self.write(0, bad)
        for fields in [
            dict(text=""),
            dict(text="\u202ehello"),
            dict(text="\ud800"),
            dict(value="NaN"),
            dict(value="1e1000"),
            dict(value="-1.00000000000000001"),
            dict(value=1),
            dict(written=False),
            dict(observed=-1),
            dict(name="🎒" * 257),
            dict(unit="SOL"),
            dict(action="arm"),
            dict(url="http://localhost/"),
        ]:
            bad = copy.deepcopy(valid)
            bad["notes"][0].update(fields)
            with self.assertRaises(ValueError):
                self.write(0, bad)
        huge = dict(
            valid,
            notes=[dict(valid["notes"][0], text="本" * 1500, written=i) for i in range(100)],
        )
        with self.assertRaises(ValueError):
            self.write(0, huge)
        self.assertIsNone(self.desk.apply(self.request(self.desk))["current"])

    def test_sync_does_not_control_the_watch_and_inbox(self):
        d = self.desk
        rule = dict(key="Sample A", direction="above", threshold=18000)
        d.apply(dict(action="arm", instance=d.instance, revision=0, rules=[rule], minutes=5))
        armed = d.status()
        self.write(0, document())
        self.assertEqual(armed, d.status())
        d.apply(dict(action="pause", instance=d.instance, revision=1))
        d.apply(dict(action="clear", instance=d.instance, revision=2))
        self.assertEqual(d.apply(self.request(d))["current"], document())
