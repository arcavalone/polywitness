"""Exercise the optional private workspace entirely offline."""

import json
import sqlite3
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock

from research_space.monitor import cents, transition
from research_space.service import Conflict, Desk

from polywitness.http import Response

KEY = "0x" + "b" * 40
RULE = dict(key=KEY, direction="above", threshold=300)
BOTH = [
    dict(RULE, key="Sample A", threshold=18000),
    dict(RULE, key="Sample B", direction="below", threshold=-4000),
]
START = 1798300000000


class DeskTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.now = START
        self.client = Mock()
        self.send = self.client.transport.request

    def open(self, demo=True, permit=False):
        s = Desk(self.folder, demo, self.client, clock=lambda: self.now, allow_public=permit)
        self.addCleanup(s.close)
        return s

    def call(self, s, op, **kw):
        return s.apply(
            dict(instance=s.instance, revision=s.status()["revision"], action=op, **kw)
        )

    def arm(self, s):
        return self.call(s, "arm", rules=BOTH if s.demo else [RULE], minutes=5)

    def mock(self, val, t=None):
        reading = dict(timestamp=(self.now if t is None else t) // 1000, position_pnl=val)
        return Response(200, json.dumps(dict(data=dict(all_time_pnl=reading))).encode(), {})

    def test_demo_crossings_persist_once_and_restart_paused(self):
        s = self.open()
        first = self.arm(s)
        self.assertEqual(len(first["latest"]), 2)
        self.assertEqual(first["alerts"], [])
        self.now += 10
        second = self.call(s, "sample")
        self.assertEqual(second["alerts"][0]["value"], 20600)
        self.assertEqual(second["alerts"][0]["previous"], 16400)
        self.now += 10
        third = self.call(s, "sample")
        self.assertEqual([a["key"] for a in third["alerts"]], ["Sample B", "Sample A"])
        self.call(s, "read", through=1)
        self.assertEqual([x["read"] for x in s.status()["alerts"]], [False, True])
        s.close()
        again = self.open()
        self.assertEqual(first["space"], again.status()["space"])
        self.assertNotEqual(first["instance"], again.instance)
        self.assertFalse(again.status()["active"])
        self.assertEqual(len(again.status()["alerts"]), 2)
        self.assertFalse(again.poll())
        self.assertEqual(self.call(again, "clear")["alerts"], [])
        self.send.assert_not_called()

    def test_amount_precision_and_venue_identity(self):
        self.assertEqual(cents("1.004" + "9" * 29), 100)
        self.assertEqual(cents("-1.005"), -101)
        with self.assertRaises(ValueError):
            cents("1000000000000." + "0" * 31 + "1")
        desk = self.open(False, True)
        self.arm(desk)
        row = dict(position_pnl="200", timestamp=self.now // 1000, proxy_wallet="0x" + "a" * 40)
        self.send.return_value = Response(
            200, json.dumps(dict(data=dict(all_time_pnl=row))).encode(), {}
        )
        self.assertTrue(desk.poll())
        self.assertEqual(desk.status()["latest"][KEY]["state"], "unavailable")

    def test_one_writer_per_store_and_separate_scopes(self):
        s = self.open()
        with self.assertRaises(sqlite3.OperationalError):
            self.open()
        p = self.open(False)
        self.assertNotEqual(s.status()["space"], p.status()["space"])
        with self.assertRaises(Conflict):
            self.arm(p)
        with self.assertRaises(ValueError):
            self.call(s, "arm", minutes=5, rules=[RULE])
        self.send.assert_not_called()

    def test_bad_controls_never_commit_or_send(self):
        s = self.open(False, True)
        before = s.status()
        for bad in [
            dict(minutes=1, rules=[RULE]),
            dict(minutes=5, rules=[RULE, RULE]),
            dict(minutes=5, rules=[dict(RULE, key="Sample B")]),
            dict(minutes=5, rules=[dict(RULE, key="bad")]),
            dict(minutes=5, rules=[dict(RULE, threshold=True)]),
            dict(minutes=5, rules=[dict(RULE, extra=3)]),
        ]:
            with self.assertRaises(ValueError):
                self.call(s, "arm", **bad)
        for bad in [
            dict(action="arm", revision=0, instance="other"),
            dict(action="arm", revision=1, instance=s.instance),
        ]:
            with self.assertRaises(Conflict):
                s.apply(bad)
        with self.assertRaises(ValueError):
            self.call(s, "sample")
        self.assertEqual(before, s.status())
        self.send.assert_not_called()

    def test_public_pacing_stale_data_and_rearm(self):
        s = self.open(False, True)
        self.arm(s)
        for i, (price, age, state, n) in enumerate(
            [
                ("2.994", 0, "ready", 0),
                ("2.995", 0, "ready", 1),
                ("4", 0, "ready", 1),
                ("1", 1000000, "stale", 1),
                ("6", 0, "ready", 1),
                ("1", -1000, "stale", 1),
                ("not available", 0, "unavailable", 1),
                ("2", 0, "ready", 1),
                ("5", 0, "ready", 2),
            ]
        ):
            self.now += 300000
            self.send.return_value = self.mock(price, self.now - age)
            self.assertTrue(s.poll())
            self.assertFalse(s.poll())
            self.assertEqual(s.status()["latest"][KEY]["state"], state)
            self.assertEqual(len(s.status()["alerts"]), n)
            self.assertEqual(self.send.call_count, i + 1)
        self.assertTrue(self.send.call_args.args[0].endswith("/v2/user-stats?user=" + KEY))

    def test_slow_publications_can_cross_only_during_continuous_checks(self):
        minute = 60000
        for cadence in [7, 10, 12, 15, 20]:
            with self.subTest(cadence=cadence):
                previous, _ = transition(RULE, {}, (START, 200), START, 5)
                for i in range(5, cadence, 5):
                    previous, alert = transition(
                        RULE, previous, (START, 200), START + i * minute, 5
                    )
                    self.assertIsNone(alert)
                stamp = START + cadence * minute
                check = START + (cadence + 4) // 5 * 5 * minute
                current, alert = transition(RULE, previous, (stamp, 300), check, 5)
                self.assertIsNotNone(alert)
                self.assertEqual((alert["previousAt"], alert["asOf"]), (START, stamp))
                self.assertIsNone(transition(RULE, current, (stamp, 300), check + minute, 5)[1])
        old, _ = transition(RULE, {}, (START, 200), START, 5)
        for late in [6 * minute + 1, 10 * minute]:
            self.assertIsNone(transition(RULE, old, (START + late, 400), START + late, 5)[1])
        for broken in [None, (START - 20 * minute, 200), (START, 201)]:
            gap, _ = transition(RULE, old, broken, START + 5 * minute, 5)
            new = START + 10 * minute
            self.assertIsNone(transition(RULE, gap, (new, 400), new, 5)[1])

    def test_valid_long_publication_gap_survives_rearm_and_reopen(self):
        desk = self.open(False, True)
        self.call(desk, "arm", rules=[RULE], minutes=30)
        self.send.return_value = self.mock("2", self.now - 15 * 60000)
        self.assertTrue(desk.poll())
        self.now += 31 * 60000
        self.send.return_value = self.mock("4")
        self.assertTrue(desk.poll())
        self.call(desk, "pause")
        self.arm(desk)
        desk.close()
        again = self.open(False, True)
        alerts = again.status()["alerts"]
        self.assertEqual(len(alerts), 1)
        self.assertEqual(alerts[0]["asOf"] - alerts[0]["previousAt"], 46 * 60000)
        self.assertFalse(again.status()["active"])
        self.assertEqual(self.send.call_count, 2)

    def test_duplicate_lag_and_conflicting_clock(self):
        first, _ = transition(RULE, {}, (START, 100), START, 5)
        next, notice = transition(RULE, first, (START, 300), START + 1, 5)
        self.assertIsNone(notice)
        self.assertEqual(next["state"], "conflict")
        bad, _ = transition(RULE, next, (START - 1000, 90), START + 3000, 5)
        self.assertEqual(bad["state"], "conflict")
        for stamp in [START + 86400000, START]:
            _, event = transition(RULE, first, (stamp, 500), stamp, 5)
            self.assertIsNone(event)

    def test_provider_limit_pauses_until_permitted_and_explicitly_resumed(self):
        s = self.open(False, True)
        self.arm(s)
        self.send.return_value = Response(429, b"{}", {"Retry-After": "600"})
        self.assertFalse(s.poll())
        self.assertFalse(s.status()["active"])
        self.assertGreater(s.status()["cooldown"], self.now + 590000)
        self.call(s, "clear")
        with self.assertRaises(Conflict):
            self.arm(s)
        s.close()
        again = self.open(False, True)
        with self.assertRaises(Conflict):
            self.arm(again)
        self.now += 700000
        self.assertFalse(again.poll())
        self.arm(again)
        self.send.assert_called_once()

    def test_pause_during_inflight_read_discards_late_data(self):
        ready = threading.Event()
        release = threading.Event()

        def paused(*a, **kw):
            ready.set()
            release.wait(3)
            return self.mock("10")

        self.send.side_effect = paused
        s = self.open(False, True)
        self.arm(s)
        thread = threading.Thread(target=s.poll)
        thread.start()
        try:
            self.assertTrue(ready.wait(2))
            self.assertFalse(s.poll())
            self.call(s, "pause")
            with self.assertRaises(Conflict):
                self.arm(s)
        finally:
            release.set()
            thread.join(2)
        self.assertEqual(s.status()["latest"], {})
        self.assertFalse(s.status()["active"])
        self.send.assert_called_once()

    def test_rate_budget_survives_restart_and_multiple_targets(self):
        s = self.open(False, True)
        self.call(s, "arm", minutes=5, rules=[RULE, dict(RULE, key="0x" + "c" * 40)])
        self.send.return_value = self.mock("0")
        self.assertTrue(s.poll())
        self.assertFalse(s.poll())
        self.now += 2001
        self.assertTrue(s.poll())
        s.close()
        s = self.open(False, True)
        self.arm(s)
        self.assertFalse(s.poll())
        self.now += 100000000
        self.send.return_value = self.mock("1")
        self.assertTrue(s.poll())
        self.assertFalse(s.poll())
        self.assertEqual(self.send.call_count, 3)

    def test_corrupt_saved_status_does_not_replace_evidence_or_start_checks(self):
        s = self.open()
        self.arm(s)
        self.now += 100
        self.call(s, "sample")
        s.close()
        db = sqlite3.connect(self.folder / "sample/research.sqlite", autocommit=True)
        self.addCleanup(db.close)
        row = "select data from state where id=1"
        original = db.execute(row).fetchone()[0]
        data = json.loads(original)
        notice = data["alerts"][0]
        ready = data["latest"]["Sample A"]
        cases = [
            [],
            dict(data, version=True),
            dict(data, minutes=3),
            dict(data, rules={}),
            dict(data, space="unexpected"),
            dict(data, revision=-1),
            dict(data, steps=True),
            dict(data, cooldown="tomorrow"),
            dict(data, nextAlert=1),
            dict(data, issue="surprise"),
            dict(data, latest={KEY: ready}),
            dict(data, latest={"Sample A": dict(ready, met=False)}),
            dict(data, latest={"Sample A": dict(ready, asOf=self.now + 1)}),
            dict(data, alerts=[dict(notice, value=100)]),
            dict(data, alerts=[dict(notice, previousAt=notice["asOf"])]),
            dict(data, alerts=[dict(notice, previousAt=notice["asOf"] - 46 * 60000 - 1)]),
            dict(data, alerts=[dict(notice, read=0)]),
            dict(data, alerts=[notice] * 101),
        ]
        for index, value in enumerate(cases):
            with self.subTest(index=index):
                raw = json.dumps(value)
                db.execute("update state set data=? where id=1", (raw,))
                with self.assertRaisesRegex(ValueError, "Keep the original"):
                    self.open().close()
                self.assertEqual(db.execute(row).fetchone()[0], raw)
        db.execute("update state set data=? where id=1", (original,))
        self.assertEqual(self.open().status()["alerts"], [notice])
        self.send.assert_not_called()

    def test_missing_observation_and_rolling_notices_reopen(self):
        d = self.open()
        self.arm(d)
        for _ in range(165):
            self.now += 1000
            self.call(d, "sample")
        alerts = d.status()["alerts"]
        self.assertEqual(len(alerts), 100)
        d.close()
        self.assertEqual(self.open().status()["alerts"], alerts)
        public = self.open(False, True)
        self.arm(public)
        self.send.return_value = self.mock("0")
        public.poll()
        self.now += 300000
        self.send.return_value = self.mock("unknown")
        public.poll()
        last = public.status()["latest"]
        self.assertEqual(last[KEY]["state"], "unavailable")
        public.close()
        again = self.open(False, True)
        self.assertEqual(again.status()["latest"], last)
        self.assertFalse(again.status()["active"])
