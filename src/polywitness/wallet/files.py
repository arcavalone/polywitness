"""Detect any change to a wallet folder between two reads."""

import hashlib
import stat


def manifest(folder):
    """Include files created, replaced or removed during verification, even in recovery."""
    entries = []
    pending = [folder]
    while pending:
        for path in sorted(pending.pop().iterdir()):
            info = path.stat(follow_symlinks=False)
            if stat.S_ISDIR(info.st_mode) and not path.is_junction():
                pending.append(path)
            elif stat.S_ISREG(info.st_mode):
                entries.append(
                    (path, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)
                )
            else:
                raise ValueError("Expected regular wallet files")
    return tuple(entries)


def fingerprint_folder(folder):
    # Windows permits edits that preserve both file size and last-write time.
    before = manifest(folder)
    hashes = []
    for path, *_ in before:
        with path.open("rb") as stream:
            hashes.append(hashlib.file_digest(stream, "sha256").digest())
    if before != manifest(folder):
        return None
    return before, tuple(hashes)
