"""One reversible guard change for each repair and replay regression."""

CASES = []


def add(label, module, target, before, after, test):
    CASES.append((label, "polywitness.tape." + module, target, before, after, "tape." + test))


add(
    "skip startup tail repair",
    "recorder",
    "Recorder.__init__",
    "self._repair_startup()",
    "pass",
    "test_repair.TailRepair.test_zero_filled_member_and_padding",
)
add(
    "skip repair of changed append target",
    "recorder",
    "Recorder._append",
    "elif stamp(path) != self.written or path.with_name(PENDING).exists():",
    "elif False:",
    "test_repair.TailRepair.test_preserved_bytes_and_bounded_history",
)
add(
    "refuse every incomplete gzip member",
    "repair",
    "_known_boundary",
    "if not saw_row:",
    "if True:",
    "test_repair.MemberInspection.test_every_sampled_cut",
)
add(
    "trim before reading a version row",
    "repair",
    "_known_boundary",
    "if not saw_row:",
    "if False:",
    "test_repair.MemberInspection.test_first_member_requires_a_current_row",
)
add(
    "discard a later complete member",
    "repair",
    "_scan",
    "if later:",
    "if False:",
    "test_repair.MemberInspection.test_complete_and_interior_damage_is_refused",
)
add(
    "discard a partial older version row",
    "repair",
    "_scan",
    "if version and int(version[1]) != recorder.FORMAT_VERSION:",
    "if False:",
    "test_repair.MemberInspection.test_partial_old_version_is_refused",
)
add(
    "refuse zero-filled torn member",
    "repair",
    "scan",
    "if size - end < 8:",
    "if True:",
    "test_repair.TailRepair.test_zero_filled_member_and_padding",
)
add(
    "trim ordinary bad gzip trailers as zero padding",
    "repair",
    "scan",
    "if size - end < 8:",
    "if False:",
    "test_repair.MemberInspection.test_complete_and_interior_damage_is_refused",
)
add(
    "refuse valid short inter-member padding",
    "repair",
    "_scan",
    'if head.startswith(b"\\0"):',
    "if head and not any(head):",
    "test_repair.TailRepair.test_padding_between_complete_members_is_preserved",
)
add(
    "ignore disk floor before preserving loss",
    "repair",
    "trim",
    "if not can_save():",
    "if False:",
    "test_repair.TailRepair.test_disk_floor_defers_preservation",
)
add(
    "skip retry of a deferred repair",
    "recorder",
    "Recorder.flush",
    "for path in sorted(self.repair_pending):",
    "for path in ():",
    "test_repair.TailRepair.test_backup_failure_leaves_tail_and_retries",
)
add(
    "skip older pending repairs at startup",
    "recorder",
    "Recorder._repair_startup",
    "[*pending, *([newest] if newest else [])]",
    "([newest] if newest else [])",
    "test_repair.TailRepair.test_startup_finishes_an_older_pending_hour",
)
add(
    "trust a changed saved tail",
    "repair",
    "_finish",
    '_digest(backup, 0, value["size"]) != value["tail"]',
    "False",
    "test_repair.TailRepair.test_changed_backup_or_prefix_prevents_the_cut",
)
add(
    "trust a changed sealed prefix",
    "repair",
    "_finish",
    '_digest(raw, 0, boundary) != value["prefix"]',
    "False",
    "test_repair.TailRepair.test_changed_backup_or_prefix_prevents_the_cut",
)
add(
    "cut without publishing pending loss evidence",
    "repair",
    "trim",
    "_publish_pending(marker, value)",
    "pass",
    "test_repair.TailRepair.test_pending_is_durable_before_the_cut",
)
add(
    "append the committed repair gap twice",
    "repair",
    "_finish",
    "if not complete:",
    "if True:",
    "test_repair.TailRepair.test_crash_during_repair_resumes_once",
)
add(
    "discard an interrupted repair gap",
    "repair",
    "_finish",
    "save_tail(raw, path, boundary)",
    "pass",
    "test_repair.TailRepair.test_crash_during_repair_resumes_once",
)
add(
    "refuse a zero-filled interrupted repair gap",
    "repair",
    "_interrupted_gap",
    "if size - end < 8 or end - boundary >= len(member):",
    "if True:",
    "test_repair.TailRepair.test_crash_during_repair_resumes_once",
)
add(
    "extend repair loss across later hours",
    "repair",
    "trim",
    "max(start, min(now_ms(), hour + recorder.HOUR - 1))",
    "max(start, now_ms())",
    "test_repair.TailRepair.test_real_clock_clamps_an_old_hour",
)
add(
    "invert repair loss after clock rollback",
    "repair",
    "trim",
    "max(start, min(now_ms(), hour + recorder.HOUR - 1))",
    "min(now_ms(), hour + recorder.HOUR - 1)",
    "test_repair.TailRepair.test_clock_rollback_does_not_invert_gap",
)
add(
    "discard a partial append during rollback",
    "recorder",
    "append",
    "save_tail(raw, path, info.st_size)",
    "pass",
    "test_repair.BatchWrites.test_short_write_preserves_removed_bytes",
)
add(
    "write one sealed batch in multiple writes",
    "recorder",
    "append",
    "raw.write(data) != len(data)",
    "raw.write(data[:1]) + raw.write(data[1:]) != len(data)",
    "test_repair.BatchWrites.test_one_write_per_batch",
)
add(
    "create a guard before refusing version 1",
    "recorder",
    "Recorder.__init__",
    "for path in segments(self.root):",
    '(self.root / ".recorder.guard").touch()\n        for path in segments(self.root):',
    "test_repair.RecorderLock.test_old_version_refused_before_guard",
)
add(
    "allow a second recorder process",
    "recorder",
    "Recorder.__init__",
    "reserve(self._guard)",
    "pass",
    "test_repair.RecorderLock.test_owner_process_death_releases_lock",
)
add(
    "leave the recorder running after service startup fails",
    "app",
    "serve",
    "writer.stop()",
    "pass",
    "test_repair.RecorderLock.test_service_startup_failure_releases_lock",
)
add(
    "reuse a closed recorder",
    "recorder",
    "Recorder.flush",
    "if self._guard is None:",
    "if False:",
    "test_repair.RecorderLock.test_second_instance_and_stop_release",
)
add(
    "start a second writer thread on one recorder",
    "recorder",
    "Recorder.start",
    "if self.thread is not None:",
    "if False:",
    "test_repair.RecorderLock.test_second_instance_and_stop_release",
)
add(
    "use independent archive and recorder locks",
    "recorder",
    "_file_lock",
    "key = Path(root).resolve()",
    "return threading.RLock()",
    "test_repair.RepairOrdering.test_archive_holds_the_writer_lock_through_rename",
)
add(
    "archive an hour with a newly pending repair",
    "recorder",
    "archive_old",
    "if path.with_name(PENDING).exists():",
    "if False:",
    "test_repair.RepairOrdering.test_archival_rechecks_marker_creation_and_completion",
)
add(
    "replace a live memory answer with disk replay",
    "api",
    "API.get",
    'answer.get("reason") == "aged_out"',
    "True",
    "test_repair.RepairOrdering.test_memory_answers_while_disk_writer_is_held",
)
add(
    "treat an ordinary snapshot as a gap anchor",
    "replay",
    "reconstruct",
    'if event["kind"] == "book":\n                            observed.initial_track',
    'if event["kind"] == "book":\n                            anchor = when\n                            observed.initial_track',
    "test_repair_replay.UndamagedAnswers.test_regular_gaps_keep_base_anchor_and_time_rules",
)
add(
    "ignore receive-time order for ordinary gaps",
    "replay",
    "reconstruct",
    'elif row["start"] <= t and row["t"] >= anchor:',
    'elif row["start"] <= t:',
    "test_repair_replay.UndamagedAnswers.test_regular_gaps_keep_base_anchor_and_time_rules",
)
add(
    "apply repair semantics to ordinary write errors",
    "repair",
    "is_repair_gap",
    'row.get("repair") is True and row.get("reason") == "write_error"',
    'row.get("reason") == "write_error"',
    "test_repair_replay.UndamagedAnswers.test_regular_gaps_keep_base_anchor_and_time_rules",
)
add(
    "ignore a snapshot following a repair gap",
    "replay",
    "reconstruct",
    "interrupted = False\n                            repair_cleared.update(repair_seen)",
    "interrupted = False",
    "test_repair_replay.UndamagedAnswers.test_repair_gap_uses_only_subsequent_fresh_evidence",
)
add(
    "ignore a synced checkpoint following repair",
    "replay",
    "reconstruct",
    "observed.initial_track = False\n                            repair_cleared.update(repair_seen)",
    "observed.initial_track = False",
    "test_repair_replay.UndamagedAnswers.test_repair_gap_uses_only_subsequent_fresh_evidence",
)
add(
    "report a write-error recording as complete",
    "analyze",
    "analyze",
    'if row["reason"] == "write_error" and reason is None:',
    "if False:",
    "test_repair_replay.UndamagedAnswers.test_ordinary_write_error_marks_report_incomplete",
)
add(
    "trust an analysis after a repair changed its source",
    "analyze",
    "analyze",
    "if with_pending(path, stamp(path)) != saved:",
    "if False:",
    "test_repair_replay.PendingEvidence.test_analysis_rechecks_completed_repair",
)
add(
    "reuse a cached answer after a marker appears",
    "replay",
    "unchanged",
    "if with_pending(path, source[:4]) != source:",
    "if False:",
    "test_repair_replay.PendingEvidence.test_cache_presence_and_exact_marker_bytes",
)
add(
    "reuse a cached answer after pending bytes change",
    "replay",
    "unchanged",
    "if with_pending(path, source[:4]) != source:",
    "if len(with_pending(path, source[:4])) != len(source):",
    "test_repair_replay.PendingEvidence.test_cache_presence_and_exact_marker_bytes",
)
add(
    "omit the marker from replay source rechecks",
    "replay",
    "source_at",
    "with_pending(path, stamp(path, info))",
    "stamp(path, info)",
    "test_repair_replay.PendingEvidence.test_marker_created_after_read",
)
add(
    "omit pending loss from ordinary replay",
    "replay",
    "recording_rows",
    "if len(key[1]) > 4:",
    "if False:",
    "test_repair_replay.PendingEvidence.test_cache_presence_and_exact_marker_bytes",
)
add(
    "omit pending bytes from index source identity",
    "index",
    "identity",
    "with_pending(path, stamp(path, info))",
    "stamp(path, info)",
    "test_repair_replay.RepairedIndex.test_pending_marker_is_an_index_source",
)
add(
    "index a pending repair prefix",
    "index",
    "generate",
    "if len(source) > 4:",
    "if False:",
    "test_repair_replay.RepairedIndex.test_pending_prefix_cannot_be_indexed",
)
add(
    "publish an index after pending repair appears during the build",
    "index",
    "generate",
    "if any(identity(root, h) != key for h, key in sources.items()):",
    "if False:",
    "test_repair_replay.RepairedIndex.test_marker_appearing_during_build_prevents_publication",
)
add(
    "certify an old index after pending repair appears",
    "index",
    "verified",
    "if identity(root, hour) != key:",
    "if False:",
    "test_repair_replay.RepairedIndex.test_pending_marker_is_an_index_source",
)
add(
    "use compact index reconstruction for repair recovery",
    "replay",
    "Replay._indexed",
    'if any(is_repair_gap(g) and g["start"] <= t for g in data["gaps"]):',
    "if False:",
    "test_repair_replay.RepairedIndex.test_new_generation_scans_recovery_evidence",
)
add(
    "omit startup repair from automatic indexing",
    "recorder",
    "Recorder._repair",
    "self._index_hours.add(hour)",
    "pass",
    "test_repair_replay.RepairedIndex.test_auto_indexes_startup_repair_only_after_sealing",
)
