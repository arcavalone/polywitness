"""Single reversions for a catalogue that follows a growing recording."""

CASES = []


def fault(test, target, before, after):
    CASES.append(
        (
            f"follow {target} | {before}",
            "polywitness.tape.client",
            target,
            before,
            after,
            "tape.test_follow.Follow.test_" + test,
        )
    )


CATALOGUE, READ, ADDED = "Catalogue.", "Recording._read", "Recording._added"
WAIT, BUILD, GET = "Recording.ensure_index", "Recording._build", "Recording.get"

for test, target, before, after in (
    ("range_out_of_order", CATALOGUE + "_seen", "min(self.start, first)", "self.start"),
    ("range_out_of_order", CATALOGUE + "_seen", "max(self.end, last)", "last"),
    ("random_growth", CATALOGUE + "extend", "self.unknown |= later.unknown", "pass"),
    ("random_growth", CATALOGUE + "extend", "self.resolved |= later.resolved", "pass"),
    ("random_growth", CATALOGUE + "extend", "self.assets.update(later.assets)", "pass"),
    ("limits_across_parts", CATALOGUE + "extend", "|= later.truncated", "|= False"),
    ("limits_across_parts", CATALOGUE + "_append", "> log.maxlen", ">= log.maxlen"),
    ("limits_across_parts", CATALOGUE + "_append", "> log.maxlen", "> 2 * log.maxlen"),
    ("resolution_order", GET, "seen.unknown - seen.resolved", "seen.unknown"),
    ("move_before_reading", READ, "path = archived(self.root, path)", "raise"),
    ("plain_file", READ, "BufferedReader(sealed, BLOCK)", 'path.open("rb")'),
    ("damage", READ, "(path, source[:4])", "(path, None)"),
    (
        "busy_file_keeps_saved_rows",
        READ,
        "except SegmentMoved as exc:",
        "except ZeroDivisionError as exc:",
    ),
    (
        "repair_marker",
        READ,
        "        try:\n            source = identify(path)",
        "        try:\n            source = stamp(path)",
    ),
    ("growth", ADDED, "if mark == last:", "if False:"),
    ("growth", ADDED, "return known - 1, (self.view.boundary, digest)", "return None"),
    (
        "archive_move_reads_nothing",
        ADDED,
        "marks(self.files)",
        "self.files",
    ),
    ("changed_files_are_read_again", ADDED, "older != marks(", "False and older != marks("),
    (
        "changed_files_are_read_again",
        ADDED,
        "digest is None or digest.hexdigest() != self.view.sha256",
        "False",
    ),
    (
        "copied_file_continues",
        ADDED,
        "if mark == last:",
        "if mark[2] != last[2]:\n            return None\n        if mark == last:",
    ),
    (
        "whole_read_does_not_hold_callers",
        "Recording.index",
        "self.loading.set_result(self.failed)",
        "pass",
    ),
    ("emptied_folder", "Recording._extend", "self.catalogue = None", "pass"),
    ("pause", "Recording.index", "time.monotonic() < self.again", "False"),
    ("pause", "Recording.index", "now + REFRESH_SHARE * (now - self.began)", "now"),
    ("repair_is_seen_soon", "Recording.index", "self.failed is None and", ""),
    ("pause", BUILD, "min(pause, REFRESH_LIMIT)", "pause"),
    ("torn_end_changed_during_read", "Recording._extend", "mark if ended else None", "mark"),
    ("earlier_damage_is_reported_first", "Recording._extend", "marks(current[:n])", "[]"),
    (
        "earlier_damage_is_reported_first",
        "Recording._unchanged",
        "marks(listing(self.root)[: len(before)]) == before",
        "True",
    ),
    (
        "earlier_damage_is_reported_first",
        "Recording._unchanged",
        "stamp(path) == previous and",
        "False and",
    ),
    (
        "refresh_ends_with_the_wait",
        WAIT,
        "            if not saved:\n                raise",
        "            if not saved or ready.done():\n                raise",
    ),
    (
        "damage_stays_during_a_slow_read",
        WAIT,
        "ready.done() else self.failed",
        "ready.done() else None",
    ),
    (
        "pause",
        BUILD,
        "max(REFRESH_SECONDS, REFRESH_SHARE * (now - self.began))",
        "REFRESH_SECONDS",
    ),
    ("busy_file_keeps_saved_rows", BUILD, "transient_read(exc) or", "False and"),
    ("pause", WAIT, "time.monotonic() < self.due", "False"),
    ("patience", WAIT, "min(left, patience)", "left"),
    ("patience", WAIT, "self.began + PATIENCE - time.monotonic()", "PATIENCE"),
    (
        "patience",
        WAIT,
        "if saved and left is not None:",
        "if saved:\n            left = left or 0",
    ),
    ("one_reader", WAIT, "leader = ready is None", "leader = True"),
    ("answers_are_copies", GET, "dict(seen.assets)", "seen.assets"),
):
    fault(test, target, before, after)
fault(
    "unreadable_marker",
    "identify",
    "        if transient_read(exc):\n            raise",
    "        raise",
)
fault("unreadable_marker", "identify", "(marker, stamp(marker))", "(marker, None)")
fault("move_during_listing", "listing", "if not remaining:", "if True:")
fault("move_during_listing", "measured", "if archived(root, path) not in paths:", "if False:")
