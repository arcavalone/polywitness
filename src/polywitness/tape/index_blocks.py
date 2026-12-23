"""Whole-line replay blocks. Only oversized gzip members require a local copy."""

import hashlib
import zlib

from .recorder import MAX_LINE

TARGET = 1 << 20
# A member up to this size is read whole from the journal. One flush of deep
# books at the recorder's default capacity can decode to a few MiB, and a
# copy would be written again with every live publication.
MEMBER = 4 << 20
CHUNK = 64 << 10
MAX_BLOCK = MEMBER + MAX_LINE + CHUNK


def _pieces(source, compressed, limit=None, check=None):
    """Yield member start, bounded decoded piece and (only at EOF) member end."""
    pos = 0
    pending = b""
    decoder = None
    while True:
        if check:
            check()
        if not pending:
            n = CHUNK if limit is None else min(CHUNK, limit - pos)
            pending = source.read(n)
            if not pending:
                if decoder is not None or (limit is not None and pos < limit):
                    raise ValueError("truncated block")
                return
            pos += len(pending)
        if not compressed:
            yield pos - len(pending), pending, pos
            pending = b""
            continue
        if decoder is None:
            # gzip accepts zero padding after (but never before) a member.
            if pos > len(pending):
                pending = pending.lstrip(b"\0")
                if not pending:
                    continue
            start = pos - len(pending)
            decoder = zlib.decompressobj(wbits=31)
        part = decoder.decompress(pending, CHUNK)
        if decoder.eof:
            pending = decoder.unused_data
            yield start, part, pos - len(pending)
            decoder = None
        else:
            pending = decoder.unconsumed_tail
            yield start, part, None


def _block(data, compressed, start, end, skip, write):
    if not compressed:
        address = ["raw", start + skip, len(data), 0]
    elif end is not None and skip < TARGET:
        address = ["gzip", start, end - start, skip]
    else:
        copied = zlib.compress(data, level=1, wbits=31)
        address = ["copy", write(copied), len(copied), 0]
    return [*address, len(data), hashlib.sha256(data).hexdigest()], data


def build_blocks(source, compressed, write):
    """Read once, coalescing adjacent members and carrying split rows forward."""
    buf = bytearray()
    cut = member_size = 0
    for offset, piece, end in _pieces(source, compressed):
        if not buf:
            start, skip = offset, member_size
        first = piece.find(b"\n")
        if len(buf) - cut + (len(piece) if first < 0 else first + 1) > MAX_LINE:
            raise ValueError("oversized recording row")
        buf.extend(piece)
        member_size += len(piece)
        if first >= 0:
            tail = len(piece) - piece.rfind(b"\n") - 1
            cut = len(buf) - tail
            # A block can end mid-member. Its successor must start decoding
            # at the member header and discard exactly this many bytes.
            resume = offset, member_size - tail
        if cut and len(buf) >= TARGET and (end is not None or member_size >= MEMBER):
            yield _block(bytes(buf[:cut]), compressed, start, end, skip, write)
            del buf[:cut]
            start, skip = resume
            cut = 0
        if end is not None:
            member_size = 0
    if buf:
        if cut != len(buf):
            raise ValueError("truncated recording row")
        yield _block(bytes(buf), compressed, start, end, skip, write)


def read_block(source, artifact, descriptor, check):
    """Decode only from safe boundaries and verify the bytes that will be parsed."""
    kind, offset, stored, skip, size, digest = descriptor
    if (
        kind not in ("raw", "gzip", "copy")
        or offset < 0
        or stored <= 0
        or not 0 <= skip < TARGET
        or not 0 < size <= MAX_BLOCK
    ):
        raise ValueError("invalid block address")
    stream = artifact if kind == "copy" else source
    stream.seek(offset)
    data = bytearray()
    for _, piece, _ in _pieces(stream, kind != "raw", stored, check):
        drop = min(skip, len(piece))
        skip -= drop
        data.extend(piece[drop : drop + size - len(data)])
    if len(data) != size or hashlib.sha256(data).hexdigest() != digest:
        raise ValueError("invalid decoded block")
    return bytes(data)
