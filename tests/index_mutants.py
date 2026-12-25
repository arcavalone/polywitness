"""Single-guard reversions for local replay and cache publication."""

CASES = []


def mutation(test, target, before, after, module="index"):
    CASES.append(
        (
            f"{target} | {before}",
            f"polywitness.tape.{module}",
            target,
            before,
            after,
            "tape.test_index.Index.test_" + test,
        )
    )


mutation("select_and_remove", "parse", "label(hour) != text", "False")
mutation("active", "build", "if not closed(h):", "if False:")
mutation("active", "selected", "if closed(hour):", "if True:")
mutation("active", "verified", "not closed(hour)", "False")
mutation("location", "folder", '(root, root / "archive")', "(root,)")
mutation("linked_recording_copy", "check_destination", "(base / relative).is_file()", "False")
mutation("linked_year", "check_segment", "cache.is_relative_to(directory.resolve())", "False")
mutation("reject_linked_cache_file", "regular", " or info.st_nlink != 1", "")
mutation("guard_identity", "writer", "owner != encode(str(cache))", "False")
mutation("concurrent", "writer", "reserve(f)", "pass")
mutation(
    "select_and_remove",
    "build",
    'raise ValueError("missing recording")',
    "return {}",
)
mutation("disk", "Budget.require", "self.used + size > LIMIT", "size > LIMIT")
mutation("disk", "Budget.require_free", "self.floor + size", "self.floor")
mutation("disk", "build", "estimate + marker", "estimate")
mutation("disk_during_build", "Budget.write", "self.require(len(data))", "pass")
mutation(
    "disk_during_build",
    "build",
    "            except BudgetExceeded:\n                raise\n",
    "",
)
mutation("bounded_writes", "Budget.write", "stream.write(data) != len(data)", "False")
mutation("bounded_writes", "generate", "len(data) > REF_LIMIT", "False")
mutation("missing_directory", "verify", 'not result["hours"]', "False")
mutation(
    "missing_directory",
    "well_formed",
    'not ref["directory"] < ref["length"] <= ref["directory"] + MAX_DIRECTORY',
    "False",
)
mutation("open_handle", "same_handle", "!= source[:3]", "!= source[:3] and False")
mutation("digest_deadline", "digest", "check()", "pass")
mutation(
    "digest_during_build", "generate", 'digest(raw, lambda: None) != ref["sha256"]', "False"
)
mutation(
    "digest_during_build", "staged_version", "digest(stream, lambda: None) != expected", "False"
)
for neighbour in ("h - HOUR", "h + HOUR"):
    mutation(
        "neighbour_during_build",
        "build",
        "{h: key}",
        f"{{h: key, {neighbour}: identity(root, {neighbour})}}",
    )
mutation(
    "hour_changed_during_build",
    "generate",
    'digest(raw, lambda: None) != ref["sha256"]',
    "False",
)
mutation("interrupted", "generate", "if staged and not published:", "if False:")
mutation("interrupted", "generate", "if created and not published:", "if False:")
mutation("ref_guards", "publication", "regular(path) > REF_LIMIT", "False")
mutation(
    "damaged",
    "publication",
    "!= (SCHEMA, SEMANTICS, FORMAT_VERSION)",
    "!= (SCHEMA, SEMANTICS, FORMAT_VERSION) and False",
)
mutation("ref_guards", "publication", 'ref["hour"] != hour', "False")
mutation("ref_guards", "publication", 'ref["cache"] != str(cache)', "False")
mutation(
    "ref_guards",
    "publication",
    'not re.fullmatch(name + "-[0-9a-f]{32}", ref["generation"])',
    "False",
)
mutation("ref_guards", "verified", 'length != ref["length"]', "False")
mutation("ref_guards", "verified", 'digest(artifact, check) != ref["digest"]', "False")
mutation(
    "ref_guards",
    "verified",
    'hashlib.sha256(directory).hexdigest() != ref["directory_digest"]',
    "False",
)
mutation("replacement", "verified", 'ref["source"]) != (', "list(source)) != (")
mutation("restored_stamp", "verified", 'digest(raw, check) != ref["sha256"]', "False")
mutation("source_guard", "verified", "identity(root, hour) != key", "False")
mutation("select_and_remove", "remove", "chosen and label(hour) not in chosen", "False")
mutation("foreign_publication_before_build", "build", "replaceable(cache, h)", "pass")
mutation(
    "foreign_publication_during_build",
    "generate",
    "require_owner(root, replaceable(cache, hour))",
    "pass",
)

for test, before in (
    ("bad_suffix", "when < last"),
    ("empty_and_misplaced", "not hour <= when < hour + HOUR"),
    ("working_set", "blocks.length > MAX_ROW"),
    ("bad_prefix", 'serving_state(book, when) != row["state"]'),
    ("bad_prefix", 'row["session"] != book.session'),
):
    mutation(test, "Compiler.feed", before, "False", "index_history")

for test, before in (
    ("working_set", "len(data) > MAX_DIRECTORY"),
    ("working_set", "items > MAX_ITEMS"),
    ("working_set", "len(encode([self.gaps, list(self.opening)])) > MAX_EVIDENCE"),
    ("empty_and_misplaced", "not self.count"),
):
    mutation(test, "Compiler.data", before, "False", "index_history")


def history(test, target, before, after="pass"):
    mutation(test, target, before, after, "index_history")


history("loss", "Compiler.feed", "gaps.append(row)")
history("nested_directory", "Compiler.data", ', b"[", b"{"', "")
history("inferred_and_recovery", "Plan.rows", 'row["t"] > self.t', "False")
history("silence_and_start", "Compiler.feed", "breaks.append([ordinal, since])")
history("late_start_and_pause", "Compiler.feed", "starts.append([last, when])")
history("inferred_and_recovery", "Plan.rows", "self.reset, self.initial = ordinal, False")
history("inferred_and_recovery", "Plan.finish", "i > self.reset and ", "")
history(
    "following",
    "Plan.finish",
    'history.slots, history.sessions = dict(data["slots"]), data["sessions"]',
)
history(
    "following",
    "Plan.finish",
    'history.latest, history.confirmed = data["latest"], data["confirmed"]',
)
history("needs_previous", "Plan.__init__", "if not pos:", "if False:")


def replay(test, target, before, after):
    mutation(test, target, before, after, "replay")


replay(
    "following",
    "Replay._indexed",
    'gaps = [g for g in data["gaps"] if g["start"] < hour + HOUR]',
    "gaps = []",
)
replay("opening_start", "Replay._indexed", 'set(map(tuple, data["opening"]))', "set()")
replay(
    "publication_race", "Replay._indexed", "not unchanged(self.root, indexed_sources)", "False"
)
replay("needs_previous", "Replay._indexed", 'need_previous or "used"', '"used"')
replay(
    "cached_proof",
    "Replay._indexed",
    "if cached and cached[0] == sources",
    "if False and cached[0] == sources",
)
replay("cached_proof", "Replay.lookup", "if not cached[2].proof:", "if True:")
replay("location", "Replay._indexed", "if cache is None:", "if False:")
replay(
    "unindexed_following",
    "Replay._indexed",
    "self.gap_index(*following, t + HOUR, deadline, observed)",
    "return",
)
replay(
    "unindexed_following",
    "Replay._indexed",
    "if following and next_digest is None:",
    "if False:",
)
replay(
    "equal",
    "Replay._indexed",
    "if following and next_digest is None:",
    "if next_digest is None:",
)
replay(
    "unusable_following_index",
    "Replay._indexed",
    "if following and next_digest is None:",
    "if following:",
)
replay(
    "following_verification_exit",
    "Replay._indexed",
    "data, digest = view[2:]",
    "data, digest = view[2:]\n                    next_digest = digest",
)
replay(
    "unindexed_following",
    "Replay._indexed",
    "gaps = observed.gaps.get(t + HOUR, ())",
    "gaps = ()",
)
replay("unindexed_following_cached_evidence", "Replay._indexed", "cached = None", "pass")
replay(
    "unindexed_following_unavailable_after_growth",
    "Replay._indexed",
    "indexed_sources = {t: current}",
    "pass",
)
replay(
    "unindexed_following_changes_during_plan",
    "Replay.lookup",
    "if now != saved and not self.extended(hour, saved, now, observed, deadline):",
    "if False:",
)
replay(
    "unindexed_following_decode_precedence",
    "Replay._indexed",
    "self.gap_index(*following, t + HOUR, deadline, observed)",
    "with index_attempt(observed):\n                self.gap_index(*following, t + HOUR, deadline, observed)",
)
replay(
    "unindexed_following_deadline",
    "Replay._indexed",
    "self.gap_index(*following, t + HOUR, deadline, observed)",
    "self.gap_index(*following, t + HOUR, time.monotonic() + self.timeout, observed)",
)
replay(
    "following_verification_deadline",
    "Replay._indexed",
    "tick()\n        if cache is None:",
    "pass\n        if cache is None:",
)
replay(
    "following_verification_deadline",
    "index_attempt",
    "    except ReadDeadline:\n        raise\n",
    "",
)
replay(
    "missing_and_torn_following",
    "index_attempt",
    '    except FileNotFoundError:\n        observed.outcome = "missing"\n',
    "",
)
replay(
    "active",
    "index_attempt",
    "    except Bypass as exc:\n        observed.outcome = str(exc)\n",
    "",
)
replay(
    "unusable_following_index",
    "index_attempt",
    '    except DECODE_ERRORS:\n        observed.outcome = "damaged"\n',
    "",
)
replay(
    "unindexed_following_changes_during_scan",
    "Replay.lookup",
    "        try:\n            if attempt:\n                result = self._indexed(sources, key, cached, deadline, observed)",
    "        if attempt:\n            result = self._indexed(sources, key, cached, deadline, observed)\n        try:",
)
replay(
    "cached_sharing_race",
    "Replay.lookup",
    "if cached and unchanged",
    "if cached and not cached[2].proof and unchanged",
)
replay(
    "deadline",
    "Replay.lookup",
    "if result is None:",
    "if result is None:\n                deadline = time.monotonic() + self.timeout",
)
replay("logging_and_pause", "Replay._report", "self._counts[outcome] += 1", "pass")
replay(
    "logging_and_pause",
    "Replay._report",
    'logging.getLogger("polywitness").debug',
    'logging.getLogger("mutated").debug',
)
