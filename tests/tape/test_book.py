import time
import unittest

from polywitness.tape.book import Book, apply_event, events, serving_state

from .helpers import change, snapshot


class Quotes(unittest.TestCase):
    def setUp(self):
        self.b = Book("1")
        apply_event(self.b, {"kind": "up", "session": "A"}, 0)
        self.send(snapshot(), 0)

    def send(self, msg, t):
        return apply_event(self.b, next(events(msg)), t)

    def test_boundary(self):
        self.send(change(best_bid=0.5), 10)
        self.assertEqual(serving_state(self.b, 1009), "ok")
        self.assertEqual(self.send(change(best_bid=0.5), 1010), "promoted")
        self.assertEqual(serving_state(self.b, 1010), "dirty")
        self.assertIn("bba_mismatch", self.b.dirty)

    def test_agreement(self):
        self.send(change(best_bid=0.5), 10)
        self.send(change(), 500)
        self.assertIsNotNone(self.b.suspect)
        self.assertEqual(self.send(change(best_bid=0.45), 1009), "cleared")
        self.assertIsNone(self.b.suspect)
        self.assertFalse(self.b.dirty)

    def test_clock(self):
        self.b.grace = 50

        def now():
            return time.monotonic_ns() // 1_000_000

        self.assertEqual(
            apply_event(self.b, {"kind": "best_bid_ask", "best_ask": 0.8}, now()), "suspected"
        )
        time.sleep(0.065)
        self.assertEqual(apply_event(self.b, {"kind": "timer"}, now()), "promoted")

    def test_cross(self):
        self.send(change(price=0.6), 5)
        self.assertIn("crossed", self.b.dirty)
        self.assertNotIn("bids", self.b.view(5))

    def test_malformed_and_recovery(self):
        self.send(change(best_bid=0.5), 1)
        self.send(change(price="nan", best_bid=0.45), 2)
        self.assertIsNotNone(self.b.suspect)
        self.assertIn("bad_msg", self.b.dirty)
        self.assertIsNone(self.b.digest)
        apply_event(self.b, {"kind": "last_trade_price", "price": 0.5}, 3)
        self.send(snapshot(), 4)
        self.assertEqual(
            (self.b.dirty, self.b.pending, self.b.suspect, self.b.digest),
            ([], None, None, "demo"),
        )

    def test_reversal(self):
        for kind in ("best_bid_ask", "tick_size_change", "last_trade_price", "book"):
            self.setUp()
            msg = {
                **snapshot(),
                "event_type": kind,
                "timestamp": 2000,
                "new_tick_size": 0.01,
                "price": 0.5,
            }
            self.send(msg, 1)
            self.assertEqual(self.b.reversals, 1)
            self.assertFalse(self.b.dirty)
            self.send(snapshot(), 2)
            self.send({**msg, "timestamp": 1999}, 3)
            self.assertIn("ts_backwards", self.b.dirty)
        self.send(snapshot(timestamp=2001), 4)
        self.assertFalse(self.b.dirty)

    def test_pending(self):
        apply_event(self.b, {"kind": "last_trade_price", "price": 0.5}, 1)
        self.assertEqual(serving_state(self.b, 251), "ok")
        self.assertEqual(serving_state(self.b, 252), "pending")

    def test_late_agreement(self):
        for t in (166, 150, 149):
            self.send(snapshot(), 0)
            self.b.grace = 50
            self.send(change(best_bid=0.5), 100)
            transition = self.send(change(best_bid=0.45), t)
            self.assertEqual(transition, "cleared" if t < 150 else "promoted")
            self.assertEqual(self.b.dirty, [] if t < 150 else ["bba_mismatch"])

    def test_late_agreement_real_time(self):
        self.b.grace = 50
        self.send(change(best_bid=0.5), time.monotonic_ns() // 1_000_000)
        time.sleep(0.065)
        now = time.monotonic_ns() // 1_000_000
        self.assertEqual(serving_state(self.b, now), "dirty")
        self.assertEqual(self.send(change(best_bid=0.45), now), "promoted")
        self.assertIn("bba_mismatch", self.b.dirty)
