import gzip
import unittest
import zlib
from io import BytesIO
from unittest.mock import patch

from polywitness.tape import index_blocks as blocks
from polywitness.tape.recorder import MAX_LINE


class Blocks(unittest.TestCase):
    def setUp(self):
        self.cache = BytesIO()

    def write(self, data):
        start = self.cache.tell()
        self.cache.write(data)
        return start

    def roundtrip(self, data, compressed=True):
        source = BytesIO(data)
        entries = list(blocks.build_blocks(source, compressed, self.write))
        self.assertEqual(source.tell(), len(data))
        self.assertEqual(
            b"".join(chunk for _, chunk in entries),
            gzip.decompress(data) if compressed else data,
        )
        for descriptor, chunk in reversed(entries):
            self.assertTrue(chunk.endswith(b"\n"))
            self.assertEqual(
                blocks.read_block(source, self.cache, descriptor, lambda: None), chunk
            )
        return [descriptor for descriptor, _ in entries]

    @patch.object(blocks, "TARGET", 512)
    def test_tiny_members_split_lines_with_padding(self):
        rows = b"row-row\n" * 2000
        parts = [gzip.compress(rows[i : i + 37]) for i in range(0, len(rows), 37)]
        descriptors = self.roundtrip(b"\0\0".join([*parts, gzip.compress(b"")]) + b"\0")
        self.assertTrue(1 < len(descriptors) < 40)
        self.assertTrue(any(item[3] for item in descriptors))
        self.assertEqual(self.cache.tell(), 0)

    def test_single_member(self):
        self.assertEqual(len(self.roundtrip(gzip.compress(b"abcdef\n" * 500_000))), 1)
        self.assertEqual(self.cache.tell(), 0)
        entries = self.roundtrip(gzip.compress(b"abcdef\n" * 1_000_000))
        self.assertEqual(len(entries), 4)
        self.assertGreater(self.cache.tell(), 0)

    def test_member_limit_is_exact(self):
        self.assertEqual(blocks.MEMBER, 4 * 1024 * 1024)
        for extra, copied in ((-2, False), (0, False), (2, True)):
            with self.subTest(extra=extra):
                self.cache.seek(0)
                self.cache.truncate()
                self.roundtrip(gzip.compress(b"x\n" * ((blocks.MEMBER + extra) // 2)))
                self.assertEqual(self.cache.tell() > 0, copied)

    def test_large_member_does_not_require_unbounded_inflate_or_skip(self):
        packed = gzip.compress(b"x\n" * 3_000_000)
        for _, piece, _ in blocks._pieces(BytesIO(packed), True):
            self.assertLessEqual(len(piece), blocks.CHUNK)
        for descriptor, _ in blocks.build_blocks(BytesIO(packed), True, self.write):
            self.assertLess(descriptor[3], blocks.TARGET)

    def test_whole_legal_line(self):
        row = b"x" * (MAX_LINE - 1) + b"\n"
        self.roundtrip(row * 2, compressed=False)
        self.assertEqual(self.cache.tell(), 0)
        self.roundtrip(gzip.compress(row))

    def test_invalid_line(self):
        for data in (b"unfinished", b"x" * MAX_LINE + b"\n"):
            with self.subTest(length=len(data)), self.assertRaises(ValueError):
                list(blocks.build_blocks(BytesIO(data), False, self.write))

    def test_damaged_gzip(self):
        complete = gzip.compress(b"complete\n")
        for data in (
            complete[:-1],
            complete + b"garbage",
            b"\0" + complete,
            complete[:-8] + b"00000000",
        ):
            with self.subTest(data=data), self.assertRaises((ValueError, zlib.error)):
                list(blocks.build_blocks(BytesIO(data), True, self.write))

    def test_changed_bytes(self):
        descriptor = self.roundtrip(b"one\n", compressed=False)[0]
        with self.assertRaises(ValueError):
            blocks.read_block(BytesIO(b"two\n"), self.cache, descriptor, lambda: None)

    def test_range_lengths(self):
        data = gzip.compress(b"one\n")
        descriptor = self.roundtrip(data)[0]
        for index in (2, 4):
            changed = descriptor.copy()
            changed[index] += 1
            with self.subTest(index=index), self.assertRaises(ValueError):
                blocks.read_block(BytesIO(data), self.cache, changed, lambda: None)

    def test_damaged_directory(self):
        packed = gzip.compress(b"one\n")
        descriptor = self.roundtrip(packed)[0]
        for i, bad in [(0, "other"), (1, -1), (2, -1), (3, -1), (4, 2**40)]:
            changed = descriptor.copy()
            changed[i] = bad
            source = BytesIO(packed)
            with self.subTest(i=i):
                with self.assertRaisesRegex(ValueError, "invalid block address"):
                    blocks.read_block(source, self.cache, changed, lambda: None)
                self.assertEqual(source.tell(), 0)

    def test_deadline_between_reads(self):
        count = 0

        def check():
            nonlocal count
            count += 1
            if count == 2:
                raise TimeoutError

        data = gzip.compress(b"x\n" * 300_000)
        descriptor = self.roundtrip(data)[0]
        with self.assertRaises(TimeoutError):
            blocks.read_block(BytesIO(data), self.cache, descriptor, check)
