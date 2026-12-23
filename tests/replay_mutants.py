"""Single-guard reversions for live-hour prefix reads."""

CASES = []


def mutation(test, target, before, after):
    CASES.append(
        (
            f"{target} | {before}",
            "polywitness.tape.replay",
            target,
            before,
            after,
            test if test.startswith("tape.") else "tape.test_live_prefix." + test,
        )
    )


# The prefix proof.
mutation(
    "Lookups.test_replacement_with_the_same_prefix",
    "proven",
    "if os.fstat(stream.fileno()).st_ino != view.ino:",
    "if False:",
)
mutation("Lookups.test_truncation", "proven", "digest is not None\n        and ", "")
mutation(
    "Lookups.test_in_place_prefix_change",
    "proven",
    "and digest.hexdigest() == view.sha256",
    "",
)
mutation(
    "Lookups.test_pending_marker",
    "proven",
    "and with_pending(view.path, ()) == view.pending",
    "",
)
mutation(
    "Lookups.test_in_place_prefix_change", "Replay.extended", "and proven(view, deadline)", ""
)
mutation("Lookups.test_live_hour", "live_rows", "observed.views[hour] = sealed.view()", "pass")

# Reading only complete members of the captured size.
mutation(
    "Cuts.test_replaced_file",
    "Sealed.open",
    "if os.fstat(raw.fileno()).st_ino != self.source[2]:",
    "if False:",
)
mutation("Cuts.test_deadline", "Sealed.fill", "time.monotonic() >= self.deadline", "False")
mutation(
    "Cuts.test_truncated_file",
    "Sealed.fill",
    "if not data:\n            raise SegmentMoved(self.path)",
    "if not data:\n            raise EOFError",
)
mutation(
    "Cuts.test_long_plain_line_is_damage",
    "Sealed.fill",
    "self.scanned - self.ready > MAX_LINE",
    "False",
)
mutation(
    "Cuts.test_every_cut_of_a_grown_file",
    "Sealed.fill",
    "self.ready = self.scanned - len(data) + newline + 1",
    "pass",
)
mutation("Cuts.test_large_member_streams", "Sealed.fill", "self.streaming = True", "pass")
mutation("Cuts.test_every_cut_of_a_grown_file", "Sealed.track", "if self.padding:", "if False:")
mutation(
    "Cuts.test_resume_after_zero_padding",
    "Sealed.track",
    "if offset == self.boundary:",
    "if False:",
)
mutation(
    "Cuts.test_garbage_tail_is_damage",
    "Sealed.track",
    "if not MAGIC.startswith(self.head):\n                    self.whole = True",
    "if not MAGIC.startswith(self.head):\n                    pass",
)
mutation(
    "Lookups.test_damaged_following_hour",
    "Sealed.track",
    "except zlib.error:\n                self.whole = True",
    "except zlib.error:\n                pass",
)
mutation(
    "Cuts.test_compressible_member_then_another",
    "Sealed.track",
    "if self.member.eof or not chunk:",
    "if not chunk:",
)
mutation(
    "Cuts.test_streaming_ends_with_its_member",
    "Sealed.track",
    "            self.streaming = False",
    "",
)
mutation(
    "Lookups.test_torn_large_member_retried",
    "Sealed.finish",
    "if self.streaming:\n            # Part",
    "if False:\n            # Part",
)
mutation(
    "Cuts.test_torn_tail_of_an_unchanged_file",
    "Sealed.finish",
    "with_pending(self.path, stamp(self.path)) == self.source",
    "False",
)
mutation(
    "Lookups.test_torn_member_completed_during_lookup",
    "Sealed.finish",
    "with_pending(self.path, stamp(self.path)) == self.source",
    "True",
)
mutation(
    "Lookups.test_torn_large_member_retried",
    "Sealed.intact",
    " or (self.torn and info.st_size > self.end)",
    "",
)
mutation(
    "tape.test_replay.Playback.test_live_decode_retry",
    "Sealed.intact",
    "digest is not None\n            and digest.hexdigest() == self.digest.hexdigest()",
    "True",
)
mutation(
    "Lookups.test_marker_during_decode_error",
    "Sealed.intact",
    "and with_pending(self.path, ()) == self.source[4:]",
    "",
)
mutation("Lookups.test_damaged_following_hour", "sealed_read", "and not sealed.intact()", "")

# Resuming a follower scan.
mutation(
    "Resume.test_replaced_or_marked_file_is_rescanned",
    "resumes",
    "and view.ino == source[2]",
    "",
)
mutation(
    "Resume.test_replaced_or_marked_file_is_rescanned",
    "resumes",
    "and view.pending == source[4:]",
    "",
)
mutation(
    "Resume.test_resume_needs_a_longer_capture", "resumes", "and view.boundary <= source[0]", ""
)
mutation(
    "Resume.test_changed_prefix_is_rescanned",
    "live_gaps",
    "digest is not None and digest.hexdigest() == prior.view.sha256",
    "digest is not None",
)
mutation(
    "Resume.test_long_lived_reader_matches_cold_reader",
    "live_gaps",
    "            collect = None",
    "",
)
mutation("Resume.test_open_opening_is_rescanned", "live_gaps", "kept = closed and ", "kept = ")
mutation(
    "Resume.test_state_limit",
    "live_gaps",
    "len(ready.gaps) + len(ready.opening) <= STATE_LIMIT",
    "True",
)
mutation(
    "Resume.test_oversized_evidence_is_not_kept",
    "Replay.gap_index",
    "len(gaps.gaps) + len(gaps.opening) <= STATE_LIMIT",
    "True",
)
mutation(
    "Resume.test_oversized_evidence_is_not_kept",
    "Replay.lookup",
    "observed.size() > STATE_LIMIT",
    "False",
)
mutation(
    "Resume.test_oversized_archive_scan_is_not_kept",
    "drop_oversized",
    "len(n.gaps) + len(n.opening) > STATE_LIMIT",
    "False",
)
for target, before, after in (
    ("drop_oversized", "(ready, result)", "(result,)"),
    ("archive_rows", "drop_oversized(key, ready, result)", "pass"),
    ("scan_gaps", "drop_oversized(key, ready, result)", "pass"),
):
    mutation("Resume.test_oversized_archive_evidence_is_not_kept", target, before, after)
mutation(
    "Resume.test_oversized_scan_serves_the_whole_lookup",
    "Replay.gap_index",
    "observed.scan = key, gaps",
    "pass",
)
mutation(
    "Resume.test_late_admission_error_is_a_deadline",
    "Replay.at",
    "except AdmissionBusy:\n                    check(deadline)",
    "except AdmissionBusy:\n                    pass",
)
mutation(
    "Resume.test_late_error_is_a_deadline",
    "Replay.at",
    "time.monotonic() >= deadline",
    "False",
)
mutation(
    "Resume.test_late_answer_is_a_deadline",
    "Replay.at",
    "check(deadline)\n                    return result",
    "return result",
)
mutation(
    "Resume.test_loss_rows_stop_at_the_deadline",
    "reconstruct",
    "if n % 1024 == 0:",
    "if False:",
)
mutation(
    "Resume.test_open_opening_is_rescanned",
    "closes_opening",
    'if kind == "online":\n        return False',
    "",
)
mutation(
    "Resume.test_long_lived_reader_matches_cold_reader",
    "Replay.keep",
    "if result.resumable:",
    "if False:",
)
mutation(
    "Resume.test_resume_after_timed_out_scan",
    "Replay.rebuild",
    "self.keep(previous.result())",
    "pass",
)
mutation(
    "Resume.test_old_scans_dropped",
    "Replay.gap_index",
    "for old in [k for k in self.gap_cache if k[0] == path]:\n                del self.gap_cache[old]",
    "pass",
)

# Moved files, other files at the same hour, and the final check.
mutation(
    "Cuts.test_moved_file_is_not_proven",
    "proven",
    "except FileNotFoundError:\n        return False",
    "except FileNotFoundError:\n        raise",
)
mutation("Cuts.test_complete_unchanged_file", "Sealed.finish", "elif self.held and ", "elif ")
mutation(
    "Lookups.test_compressed_copy_beside_plain_hour",
    "Replay.extended",
    "now[0] == saved[0] == view.path and ",
    "",
)
mutation(
    "tape.test_replay.Playback.test_cached_views_after_append",
    "Replay.extended",
    "view is None or ",
    "",
)
mutation(
    "Lookups.test_following_hour_gone_at_final_check", "Replay.extended", " or now is None", ""
)
mutation(
    "Lookups.test_gap_scan_prefix_proved",
    "Replay.gap_index",
    "not (gaps.view and proven(gaps.view, deadline))",
    "not gaps.view",
)
mutation(
    "Lookups.test_cached_follower_grows",
    "Replay.gap_index",
    "if index.view:\n                observed.views[hour] = index.view",
    "pass",
)
mutation(
    "Lookups.test_growth_in_each_phase",
    "Replay.gap_index",
    "observed.views[hour] = gaps.view",
    "pass",
)
mutation(
    "Resume.test_kept_scans_are_capped", "Replay.keep", "if len(self.scans) > 64:", "if False:"
)
mutation(
    "Lookups.test_second_read_sees_other_bytes",
    "Replay.lookup",
    "observed.views = {}",
    "pass",
)

# A second read of the same hour in one attempt.
mutation("Cuts.test_marked_digest", "Sealed.consume", "if 0 < cut <= size:", "if False:")
mutation(
    "Cuts.test_marked_digest",
    "Sealed.__init__",
    "self.digest.hexdigest() if mark == start else None",
    "None",
)
mutation(
    "Lookups.test_second_read_sees_other_bytes",
    "live_rows",
    "if first and (first.path, first.ino, first.sha256) != (path, source[2], sealed.marked):",
    "if False:",
)
mutation(
    "Lookups.test_second_read_extends_the_first",
    "live_rows",
    "mark=first and first.boundary",
    "mark=None",
)
