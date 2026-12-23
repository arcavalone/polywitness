import gzip
import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from polywitness.config import load
from polywitness.tape import recorder
from polywitness.tape.core import Tape
from polywitness.tape.recorder import (
    FORMAT_VERSION,
    HOUR,
    InvalidRecording,
    Recorder,
    append,
    archive_old,
    encode,
    gap,
    gap_path,
    read,
    segment,
    verified_gaps,
)

from .helpers import change, snapshot


class PriceSkipping(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.cfg = load(env={})["tape"]
        writer = Recorder(self.root, self.cfg, free=lambda _: 10**12)
        tape = Tape(self.cfg, writer)
        writer.start()
        try:
            tape.up(HOUR + 1, 0, "session", ["1"])
            tape.frame(HOUR + 2, 0, "session", json.dumps(snapshot()))
            for t in range(HOUR + 3, HOUR + 7):
                tape.frame(t, 0, "session", json.dumps(change(size=t - HOUR)))
            writer.put(gap(HOUR - 2, HOUR + 7, 1, "recorder_overflow"))
            tape.tick(HOUR + 8)
        finally:
            writer.stop()
        self.assertIsNone(writer.error)
        self.path = segment(self.root, HOUR)
        self.rows = list(read(self.path))
        self.prices = [
            row
            for row in self.rows
            if row["type"] == "event" and row["event"]["kind"] == "price_change"
        ]
        self.assertTrue(self.prices)

    def scan(self, path, skip, *, opening=None):
        digest = hashlib.sha256()
        rows = list(read(path, digest, skip_ordinary=skip, opening=opening))
        return rows, digest.hexdigest()

    def test_real_tape_prices_are_skipped_and_archive_bytes_match(self):
        full, full_digest = self.scan(self.path, False)
        skipped, skip_digest = self.scan(self.path, True)
        self.assertTrue(all(recorder.PRICE.fullmatch(encode(row)) for row in self.prices))
        self.assertFalse(any(row in skipped for row in self.prices))
        self.assertEqual(
            [row for row in skipped if row["type"] == "gap"],
            [row for row in full if row["type"] == "gap"],
        )
        expected = hashlib.sha256(gzip.decompress(self.path.read_bytes())).hexdigest()
        self.assertEqual((full_digest, skip_digest), (expected, expected))

        self.assertEqual(len(archive_old(self.root, 2 * HOUR, 0)), 1)
        archived = segment(self.root / "archive", HOUR)
        index = json.loads(gap_path(archived).read_text(encoding="utf8"))
        rebuilt_digest = hashlib.sha256()
        rebuilt = verified_gaps(archived, HOUR, index, rebuilt_digest)
        self.assertEqual(rebuilt, [row for row in full if row["type"] == "gap"])
        self.assertEqual(index["gaps"], rebuilt)
        self.assertEqual((index["sha256"], rebuilt_digest.hexdigest()), (expected, expected))

    def test_opening_evidence_is_identical_when_price_ends_discovery(self):
        online = next(row for row in self.rows if row["type"] == "online")
        checkpoint = next(row for row in self.rows if row["type"] == "checkpoint")
        later = dict(online, t=HOUR + 20, slot=1)
        path = self.root / "opening.jsonl"
        append(path, [online, checkpoint, self.prices[0], later])
        plain_opening = set()
        fast_opening = set()
        _, plain_digest = self.scan(path, False, opening=plain_opening)
        _, fast_digest = self.scan(path, True, opening=fast_opening)
        self.assertEqual(plain_opening, {("online", 0, None), ("checkpoint", "1", None)})
        self.assertEqual(fast_opening, plain_opening)
        self.assertEqual(fast_digest, plain_digest)

    def test_damaged_rows_have_the_same_refusal_and_digest(self):
        price = encode(self.prices[0])
        old = price.replace(b'"v":2', b'"v":1', 1)
        invalid_number = price.replace(b'"size":3', b'"size":03', 1)
        missing_session = dict(self.prices[0])
        del missing_session["session"]
        wrong_kind = dict(self.prices[0], event={**self.prices[0]["event"], "kind": None})
        wrong_asset = dict(self.prices[0], asset=4)
        cases = [
            (old, "format_version"),
            (invalid_number, "invalid_recording"),
            (encode(missing_session), "invalid_recording"),
            (encode(wrong_kind), "invalid_recording"),
            (encode(wrong_asset), "invalid_recording"),
            (price[:-1], "invalid_recording"),
        ]
        self.assertNotEqual(invalid_number, price)
        prefix = encode(dict(v=FORMAT_VERSION, t=HOUR, type="watermark"))
        path = self.root / "damaged.jsonl"
        for bad, reason in cases:
            with self.subTest(reason=reason, row=bad):
                path.write_bytes(prefix + price + bad)
                outcomes = []
                for skip in (False, True):
                    digest = hashlib.sha256()
                    try:
                        list(read(path, digest, skip_ordinary=skip))
                    except recorder.DECODE_ERRORS as exc:
                        outcomes.append((recorder.decode_reason(exc), digest.hexdigest()))
                    else:
                        self.fail("damaged row was accepted")
                self.assertEqual(outcomes[0], outcomes[1])
                self.assertEqual(outcomes[0][0], reason)
                self.assertEqual(
                    outcomes[0][1], hashlib.sha256(prefix + price + bad).hexdigest()
                )

    def test_fallback_rows_are_decoded_and_hashed(self):
        price = self.prices[0]
        variants = [
            dict(price, asset='quoted"asset'),
            dict(price, session=None),
            dict(price, event={**price["event"], "size": {"nested": 1}}),
            dict(price, event={**price["event"], "extra": "x" * 1024}),
        ]
        path = self.root / "fallback.jsonl"
        append(path, variants)
        plain, plain_digest = self.scan(path, False)
        fast, fast_digest = self.scan(path, True)
        self.assertEqual(plain, variants)
        self.assertEqual(fast, variants)
        self.assertEqual(plain_digest, fast_digest)
        self.assertEqual(plain_digest, hashlib.sha256(path.read_bytes()).hexdigest())

    def test_truncated_gzip_has_the_same_refusal_and_digest(self):
        content = encode(self.prices[0]) + encode(self.prices[1])
        path = self.root / "damaged.jsonl.gz"
        path.write_bytes(gzip.compress(content)[:-4])
        outcomes = []
        for skip in (False, True):
            digest = hashlib.sha256()
            try:
                list(read(path, digest, skip_ordinary=skip))
            except recorder.DECODE_ERRORS as exc:
                outcomes.append((recorder.decode_reason(exc), digest.hexdigest()))
            else:
                self.fail("truncated gzip was accepted")
        self.assertEqual(outcomes[0], outcomes[1])
        self.assertEqual(outcomes[0][0], "invalid_recording")

    def test_append_rescan_refuses_damage_and_leaves_file_unchanged(self):
        price = encode(self.prices[0])
        for bad, reason in (
            (price.replace(b'"v":2', b'"v":1', 1), "format_version"),
            (price.replace(b'"size":3', b'"size":03', 1), "invalid_recording"),
        ):
            with self.subTest(reason=reason):
                path = self.root / "rescan.jsonl"
                original = price + bad
                path.write_bytes(original)
                with self.assertRaises((InvalidRecording, ValueError)) as caught:
                    append(path, [dict(v=FORMAT_VERSION, t=HOUR + 9, type="watermark")])
                self.assertEqual(recorder.decode_reason(caught.exception), reason)
                self.assertEqual(path.read_bytes(), original)
