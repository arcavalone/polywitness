"""One guard at a time, against ordinary replay and real cache files."""

CASES = []


def guard(test, target, before, after="False", module="index_live"):
    group, method = test.split(".")
    CASES.append(
        (
            f"live {target} | {before}",
            "polywitness.tape." + module,
            target,
            before,
            after,
            f"tape.test_index_live.{group}.test_{method}",
        )
    )


def replay(test, target, before, after="pass"):
    guard(test, target, before, after, "replay")


def cache(test, target, before, after="False"):
    guard(test, target, before, after, "index")


replay(
    "Rollover.follower_appears_after_indexed_read",
    "Replay.lookup",
    " or observed.retry_index",
    "",
)
replay(
    "Rollover.follower_appears_after_indexed_read",
    "Replay.lookup",
    "observed.retry_index = True",
)
replay(
    "Rollover.follower_appears_after_indexed_read",
    "Replay._indexed",
    "observed.retry_index = True",
)
replay(
    "Rollover.arriving_follower_cannot_disappear",
    "Replay._indexed",
    "observed.hours.add(t + HOUR)",
)
replay(
    "Rollover.follower_retry_rechecks_each_source",
    "Replay.lookup",
    "observed.retry_index = False",
)
replay("Answers.loss_in_tail", "recording_rows", "if plan.tail is None:", "if True:")
replay(
    "Answers.loss_in_prefix_and_recovery_in_tail",
    "recording_rows",
    'gaps.extend(plan.data["gaps"])',
)
replay(
    "Answers.corruption_and_version_in_tail",
    "recording_rows",
    "if observed.plans:",
    "if False:",
)
replay(
    "Answers.zero_rows_seeded_from_previous",
    "Replay.lookup",
    "result = attempt and self._seeded(paths, key, deadline, gaps, observed)",
    "result = None",
)
replay("Answers.zero_rows_seeded_from_previous", "Replay._seeded", "if when != t:", "if False:")
replay(
    "Answers.loss_in_prefix_and_recovery_in_tail",
    "Replay._seeded",
    'raise Bypass("repair_gap")',
)
replay(
    "Answers.follower_prefix_and_late_gap",
    "Replay.rebuild",
    "resume = self.seed_scan(key, hour - hour % HOUR, resume, deadline)",
)
replay(
    "SourceProof.deadline_during_prefix_proof",
    "Replay.seed_scan",
    "except ReadDeadline:\n            raise",
    "except ReadDeadline:\n            return resume",
)
replay(
    "Publication.publish_between_opens",
    "Replay._seeded",
    'if not (cache / f"pw-{label(hour)}.ref").exists():',
    "if True:",
)
guard(
    "Answers.unfinished_opening",
    "Compiler.feed",
    "first_row=self.count == 0",
    "first_row=True",
    "index_history",
)
guard(
    "Answers.extend_at_complete_members",
    "Blocks.readline",
    "descriptor[1] += self.offset",
    "pass",
    "index_history",
)
guard(
    "Automatic.permanent_limits_stop_at_once",
    "Compiler.feed",
    "len(book.bids) + len(book.asks) > MAX_LEVELS",
    "False",
    "index_history",
)
guard(
    "Answers.extend_at_complete_members",
    "LiveIndex.fold",
    "self.boundary = members.boundary",
    "self.boundary = 0",
)
guard("Answers.follower_includes_prefix_loss", "follower", 'if row["start"] < hour', "if False")
guard(
    "Answers.closed_opening_follower", "follower", 'set(map(tuple, data["opening"]))', "set()"
)
guard("Answers.unfinished_opening", "follower", 'not data["closed"]')
guard(
    "Publication.follower_publish_between_opens",
    "follower",
    'if not (cache / f"pw-{label(hour)}.ref").exists():',
    "if True:",
)
guard(
    "SourceProof.damaged_follower_uses_full_scan",
    "directory",
    'digest(artifact, check) != ref["digest"]',
)
guard(
    "SourceProof.damaged_or_swapped_generation",
    "directory",
    'hashlib.sha256(raw).hexdigest() != ref["directory_digest"]',
)
guard("SourceProof.damaged_or_swapped_generation", "directory", 'data["rows"] != ref["rows"]')
guard(
    "SourceProof.tampered_coverage_with_matching_source_hash",
    "directory",
    'data["source"] != [ref["boundary"], ref["sha256"]]',
)
guard("SourceProof.damaged_or_swapped_generation", "partial", 'length != ref["length"] or ', "")
guard("Publication.missing_generation_during_open", "partial", "if attempt:", "if True:")
guard("SourceProof.marker_and_startup_trim", "same_prefix", "len(source) > 4")
guard(
    "SourceProof.published_after_the_captured_cut",
    "same_prefix",
    'not 0 < ref["boundary"] <= source[0]',
)
guard(
    "SourceProof.damaged_or_swapped_generation",
    "same_prefix",
    'ref["ino"]) != (',
    "source[2]) != (",
)
guard(
    "SourceProof.damaged_or_swapped_generation",
    "same_prefix",
    'ref["root"], ref["path"]',
    "str(resolved), str(resolved / path.relative_to(root))",
)
guard("SourceProof.rewrite_with_restored_time", "prefix", 'hashed.hexdigest() != ref["sha256"]')
guard("SourceProof.rewrite_with_restored_time", "LiveIndex.validate", "not proven(view)")
guard(
    "SourceProof.marker_and_startup_trim",
    "LiveIndex.fold",
    "pending_bytes(self.path) is not None",
)
guard(
    "SourceProof.truncate_and_same_path_replacement",
    "LiveIndex.pending",
    "info.st_ino != self.ino",
)
guard(
    "SourceProof.truncate_and_same_path_replacement",
    "LiveIndex.pending",
    "info.st_size < self.boundary",
)
guard(
    "SourceProof.truncate_and_same_path_replacement",
    "LiveIndex.fold",
    "info.st_ino != self.ino",
)
guard(
    "SourceProof.truncate_and_same_path_replacement",
    "LiveIndex.fold",
    "info.st_size < self.boundary",
)
cache(
    "SourceProof.damaged_or_swapped_generation",
    "publication",
    '(kind is not None and ref.get("kind", "final") != kind)',
)
cache("Publication.budget_and_guard", "AutomaticBudget.__init__", " if h != protect", "")
cache("Publication.switch_and_active_hour", "build", "retire_partial(cache, h, root)", "pass")
cache(
    "Publication.shared_cache_refuses_another_recording",
    "check_owners",
    "require_owner(root, ref)",
    "pass",
)
guard(
    "Publication.live_owner_changes_before_retirement",
    "retire",
    "require_owner(root, ref)",
    "pass",
)
cache(
    "Publication.eviction_and_scoped_remove",
    "owned_hours",
    '(".ref", ".part") or ref',
    '(".ref",) or ref',
)
guard(
    "Publication.foreign_and_replaced_files",
    "LiveIndex.publish",
    "replaceable_partial(cache, hour)",
    "pass",
)
guard(
    "Publication.foreign_file_during_build",
    "replace",
    "outgoing = replaceable_partial(cache, hour)",
    "outgoing = None",
)
guard(
    "Publication.failed_replacement_and_recovery", "replace", "attempt == attempts - 1", "True"
)
guard(
    "Publication.failed_replacement_and_recovery",
    "LiveIndex.publish",
    "if staged and not published:",
    "if False:",
)
guard(
    "Publication.failed_replacement_and_recovery",
    "LiveIndex.publish",
    "if created and not published:",
    "if False:",
)
guard(
    "Publication.budget_and_guard",
    "LiveIndex.publish",
    "initial.require_free(estimate + marker)",
    "pass",
)
guard("Publication.copy_budget_and_offsets", "LiveIndex.copy", "self.copied > COPY_LIMIT")
guard(
    "Publication.final_keeps_foreign_replacement",
    "discard_artifact",
    "stream.read(len(header)) != header",
)
guard("Automatic.thresholds_and_bounded_recovery", "follow", "live.unpublished >= PUBLISH_ROWS")
guard(
    "Automatic.thresholds_and_bounded_recovery",
    "follow",
    "live.boundary - live.published_bytes >= PUBLISH_BYTES",
)
guard(
    "Automatic.thresholds_and_bounded_recovery",
    "follow",
    "live.pending() >= FOLD_BYTES",
    "False",
)
guard(
    "Automatic.thresholds_and_bounded_recovery",
    "follow",
    "if failures >= 3:",
    "if failures >= 4:",
)
guard(
    "Automatic.reset_after_interrupted_fold",
    "follow",
    "live.reset()\n            failures += 1",
    "failures += 1",
)
guard(
    "Automatic.no_launch_for_untouched_small_or_missing_hour",
    "AutoIndex._poll",
    "segment(self.root, hour).stat().st_size < FOLD_BYTES",
    "False",
    "auto_index",
)
guard(
    "Automatic.owned_hour_and_rollover",
    "Recorder._flush_batch",
    "self.auto_index.watching = max(self._index_hours, default=None)",
    "pass",
    "recorder",
)

cache(
    "Publication.pointer_busy_during_eviction",
    "AutomaticBudget.require",
    'sorted(owned, key=lambda p: p.suffix == ".pwi")',
    "owned",
)
cache("Publication.late_pointer_edit", "generate", "require_version(pointer, before)", "pass")
cache("Publication.late_pointer_edit", "require_version", "file_version(path) != expected")
guard("Publication.late_pointer_edit", "replace", "require_version(pointer, before)", "pass")
guard(
    "Publication.changed_staging_file",
    "replace",
    "require_version(staging, staged_key)",
    "pass",
)
guard(
    "Publication.changed_staging_file",
    "LiveIndex.publish",
    "require_version(artifact, saved)",
    "pass",
)
guard(
    "Publication.changed_staging_file",
    "LiveIndex.publish",
    "discard_staged(staging, staging_id, staged_key)",
    "discard_staged(staging, staging_id, None)",
)
guard(
    "Publication.changed_staging_file",
    "LiveIndex.publish",
    "discard_staged(artifact, artifact_id, saved)",
    "discard_staged(artifact, artifact_id, None)",
)

replay(
    "Answers.final_early_continuation",
    "Replay._indexed",
    "seed = t >= HOUR",
    "seed = False",
)
replay(
    "Answers.final_replaces_prefix_between_reads",
    "Replay._continue_prefix",
    "except FileNotFoundError:",
    "except FileNotFoundError:\n                    return",
)
replay(
    "Answers.early_prices_before_first_checkpoint",
    "Replay._seeded",
    "self._continue_prefix(stack, cache, paths[-1], key, tick, observed)",
)
replay(
    "Answers.early_prices_before_first_checkpoint",
    "recording_rows",
    "yield from plan.leading_rows(prices.continuity)",
)
for case, before, after in (
    ("early_prices_before_first_checkpoint", 'row["t"] > self.t', 'row["t"] >= self.t'),
    ("early_prices_before_first_checkpoint", "history.confirmed >= self.t", "False"),
    ("opening_needs_confirmation", "history.confirmed >= self.t", "True"),
):
    guard("Answers." + case, "Plan.leading_rows", before, after, "index_history")
replay(
    "Answers.unordered_price_in_opening_tail",
    "recording_rows",
    "prices = None",
)
replay(
    "Answers.unordered_price_in_opening_tail",
    "reconstruct",
    "handoff and handoff.skipped and when <= t",
    "False",
)
replay(
    "Answers.opening_rechecked",
    "Replay._continue_prefix",
    "except ReadDeadline:\n            raise",
    "except ReadDeadline:\n            return",
)
replay(
    "Answers.opening_rechecked",
    "Replay._continue_prefix",
    'is_repair_gap(g) and g["start"] <= t',
    "False",
)

replay(
    "Answers.absence_does_not_read_unrelated_blocks",
    "recording_rows",
    "prices.book is not None or plan.leading_track",
    "True",
)
replay(
    "Answers.new_track_still_needs_previous_sessions",
    "Replay._continue_prefix",
    "plan.leading_track = observed.initial_track",
)
replay(
    "Answers.early_prices_before_first_checkpoint",
    "recording_rows",
    "prices.book is not None or plan.leading_track",
    "plan.leading_track",
)

for test in ("follower_includes_prefix_loss", "closed_opening_follower"):
    replay("Answers." + test, "Replay.seed_scan", "seed is None or", "True or")
replay(
    "Answers.opening_needs_confirmation",
    "Replay._continue_prefix",
    "plan.preceded = True",
    "return",
)
for line in (
    "require_version(artifact, saved)",
    "require_version(staging, staged_key)",
):
    cache("Rollover.final_retains_prefix_on_staging_change", "generate", line, "pass")
cache(
    "Rollover.final_retains_prefix_on_staging_change",
    "discard_staged",
    "saved is not None and current != saved",
)
cache("Rollover.abandoned_staging_identity", "discard_staged", "current[2] != inode")
replay(
    "Rollover.malformed_checkpoint_is_read_once", "recording_rows", "plan.reading_tail = True"
)
replay(
    "Rollover.malformed_checkpoint_is_read_once",
    "reconstruct",
    "raise RecordingError(error) from exc",
    "raise",
)
replay(
    "Rollover.final_growth_proof_stops_at_deadline",
    "Replay.extended",
    "proven(view, deadline)",
    "proven(view)",
)
replay(
    "Rollover.final_growth_proof_stops_at_deadline",
    "proof_digest",
    "lambda: check(deadline)",
    "None",
)
replay(
    "Rollover.follower_proof_respects_request",
    "Replay.gap_index",
    "proven(gaps.view, deadline)",
    "proven(gaps.view)",
)
replay(
    "Rollover.error_proof_respects_request",
    "Sealed.intact",
    "self.boundary, self.deadline",
    "self.boundary, None",
)
replay(
    "Rollover.error_proof_respects_request",
    "proof_digest",
    "    check(deadline)\n",
    "    pass\n",
)
replay(
    "Answers.ordinary_continuity_errors_are_read_once",
    "reconstruct",
    "if observed.plans and (handoff is None or handoff.reading_tail):",
    'if kind != "online" and observed.plans and (handoff is None or handoff.reading_tail):',
)
guard(
    "Rollover.live_exit_while_stopping",
    "stop_live",
    "return process.wait(timeout=0.5)",
    "process.wait(timeout=0.5)\n        return 0",
    "auto_index",
)
guard(
    "Rollover.live_exit_while_stopping",
    "stop_live",
    "else code",
    "else 0",
    "auto_index",
)
guard(
    "Rollover.rollover_reports_child_that_already_exited",
    "AutoIndex._end_live",
    'if code and self.reported_exit != "result":',
    "if False:",
    "auto_index",
)
guard(
    "Rollover.terminal_report_counted_once",
    "AutoIndex._end_live",
    ' and self.reported_exit != "result"',
    "",
    "auto_index",
)
guard(
    "Startup.start_does_no_index_work",
    "AutoIndex.start",
    "self.thread = thread",
    "self.thread = thread; launch(self.root, self.cache, 0, 0)",
    "auto_index",
)
guard(
    "Startup.launch_failure_keeps_writer",
    "AutoIndex._poll",
    "self._skip_live(skip_reason(exc))",
    "pass",
    "auto_index",
)
guard("Rollover.resume_after_repair", "follow", "pending_bytes(live.path) is not None")
guard("Rollover.resume_after_repair", "follow", "if not repairing:", "if True:")
guard(
    "Rollover.resume_after_repair",
    "follow",
    "live.reset()\n                    failures = 0",
    "failures = 0",
)
guard(
    "Rollover.stop_after_evidence_limit",
    "Compiler.feed",
    "self.loss_bytes > MAX_EVIDENCE",
    "False",
    "index_history",
)
guard(
    "Rollover.stop_after_evidence_limit",
    "Compiler.feed",
    "self.loss_bytes +=",
    "self.loss_bytes =",
    "index_history",
)
guard(
    "Rollover.stop_after_evidence_limit",
    "follow",
    'except IndexLimit as exc:\n            send("skipped", skip_reason(exc))\n            return',
    'except IndexLimit as exc:\n            send("skipped", skip_reason(exc))\n            continue',
)
guard(
    "Rollover.stop_after_directory_limit",
    "follow",
    "except IndexLimit:\n                    raise",
    "except IndexLimit:\n                    continue",
)
orphan = "Rollover.explicit_removal_of_dangling_pointer"
cache(orphan, "remove", "orphans=True", "orphans=False")
cache(
    orphan,
    "owned_hours",
    "orphans\n                and path.suffix",
    "True\n                and path.suffix",
)
cache(orphan, "owned_hours", "and file_version(artifact) is None", "and False")
for check, after in (
    ("ref.keys() != FIELDS | extra", "False"),
    ("type(ref[k]) is not int for k in numbers", "False for k in numbers"),
    ('not ref["directory"] < ref["length"] <= ref["directory"] + MAX_DIRECTORY', "False"),
    ('not re.fullmatch("[0-9a-f]{64}", ref[k])', "False"),
    ("not root.is_absolute()", "False"),
    ('return ref["path"] == str(segment(root, hour))', "return True"),
    ("all(type(n) is int for n in source)", "True"),
    ("source[0] > 0", "True"),
):
    cache(orphan, "well_formed", check, after)
cache("Publication.near_publications_are_kept", "publication", "not shaped or ", "")
cache(
    "Publication.final_pointer_names_its_source",
    "verified",
    'data["source"] != [source[0], ref["sha256"]]',
)
for test, target, before, after in (
    ("full_capacity_hour", "Blocks.readline", "not self.extend(descriptor, data)", "True"),
    ("anchor_limit", "Compiler.data", "len(rows) > MAX_ANCHORS for", "False for"),
    ("blocks_join", "Blocks.extend", '(last[0], kind) != ("gzip", "gzip")', "False"),
    ("blocks_join", "Blocks.extend", "or skip", ""),
    ("blocks_join", "Blocks.extend", "or last[1] + last[2] != offset", ""),
    ("blocks_join", "Blocks.extend", "or last[4] + size > TARGET", ""),
    ("packed_anchors", "unpack", "not decoder.eof or ", ""),
    ("packed_anchors", "unpack", "values[: 3 * size]", "values[: 2 * size]"),
    ("packed_anchors", "unpack", "not all(values[size + 1 : 2 * size])", "False"),
    ("packed_anchors", "unpack", "reset > row", "False"),
    ("packed_anchors", "Plan.__init__", "asset in packed", "packed.get(asset)"),
    ("packed_anchors", "unpack", "or len(raw) != size * 8 * ANCHOR", ""),
):
    test = "blocks_join_only_adjacent_members" if test == "blocks_join" else test
    guard("Capacity." + test, target, before, after, "index_history")

for target, before, after in (
    ("publication", "raw == sealed(ref) and ", ""),
    (
        "well_formed",
        'ref["directory"] < len(artifact_header(ref["cache"], ref["generation"]))',
        "False",
    ),
    ("well_formed", "source[2] > 0", "True"),
    ("well_formed", "len(source) == 4", "True"),
):
    cache("Publication.impossible_publications_are_kept", target, before, after)
for target, before, module in (
    ("Compiler.feed", 'IndexLimit("row too large', "index_history"),
    (
        "Compiler.feed",
        '> MAX_LEVELS:\n                raise IndexLimit("replay',
        "index_history",
    ),
    ("LiveIndex.copy", 'IndexLimit("too many', "index_live"),
):
    guard(
        "Automatic.permanent_limits_stop_at_once",
        target,
        before,
        before.replace("IndexLimit", "ValueError"),
        module,
    )
for test, target, before, after in (
    ("sweep_needs_the_exact_name", "sweep", "NAME.fullmatch(path.name)", "True"),
    (
        "new_publisher_keeps_the_generation_it_replaces",
        "LiveIndex.publish",
        '(outgoing["generation"],) if outgoing else ()',
        "()",
    ),
    ("refused_publication_needs_no_new_rows", "follow", "if due and", "if failures and"),
):
    guard("Publication." + test, target, before, after)
for test, target, before, after in (
    (
        "hour_that_shrank_is_started_when_it_grows",
        "AutoIndex._poll",
        "self.active = None",
        "pass",
    ),
    ("temporary_setup_failure_is_not_final", "child", "transient_read(exc)", "False"),
):
    guard("Recovery." + test, target, before, after, "auto_index")
for before in (
    "or decoder.unused_data",
    "\n        or not set(columns[3]) <= {0, 1}",
):
    guard("Capacity.packed_anchors", "unpack", before, "", "index_history")
for target, before in (
    ("follow", "cache = folder(cache, root)\n    check_destination(root, cache)"),
    ("LiveIndex.publish", "folder(cache, self.root) != cache"),
):
    guard(
        "Publication.live_builder_never_writes_into_the_recording",
        target,
        before,
        "cache = cache.resolve()" if target == "follow" else "False",
    )
guard(
    "Recovery.unreadable_hour_is_retried",
    "follow",
    "not (transient_read(exc)",
    "(True or transient_read(exc)",
)
guard("Recovery.unreadable_hour_is_retried", "follow", "time.monotonic() < resume", "False")
for test, target, before, after in (
    ("dead_builder_is_started_again", "AutoIndex._end_live", "self._relaunch()", "pass"),
    ("dead_builder_is_started_again", "AutoIndex._poll", "self.delay = 0", "pass"),
    (
        "dead_builder_is_started_again",
        "AutoIndex._poll",
        "time.monotonic() < self.retry",
        "False",
    ),
    (
        "reported_stop_is_final",
        "AutoIndex._end_live",
        'if code and self.reported_exit != "result":',
        "if code:",
    ),
):
    guard("Recovery." + test, target, before, after, "auto_index")
guard(
    "Rollover.terminal_report_counted_once",
    "AutoIndex._end_live",
    'if self.reported_exit != "retry":',
    "if True:",
    "auto_index",
)
guard(
    "Automatic.retired_outcome_that_returns_is_read_to_its_new_last_row",
    "Compiler.feed",
    "self.last[asset] = ordinal",
    "self.last[asset] = ordinal if kind == 'checkpoint' else self.last.get(asset, ordinal)",
    "index_history",
)
guard(
    "Automatic.retired_outcome_that_returns_is_read_to_its_new_last_row",
    "Plan.rows",
    "first > self.last",
    "first > self.ordinal",
    "index_history",
)
cache(
    "Publication.listing_survives_a_vanishing_file",
    "inventory",
    "except FileNotFoundError:",
    "except ZeroDivisionError:",
)
for target, before, after in (
    ("Plan.rows", " or first > self.last", ""),
    ("Plan.rows", "first > self.last", "first >= self.last - 3"),
    ("Compiler.feed", "self.last[asset] = ordinal", "self.last.setdefault(asset, ordinal)"),
):
    guard(
        "Automatic.retired_outcome_reads_only_to_its_last_row",
        target,
        before,
        after,
        "index_history",
    )
guard(
    "Automatic.split_surrogates_are_not_indexed",
    "Compiler.data",
    "any(re.search(",
    "False and any(re.search(",
    "index_history",
)
for before, after in (
    ("[list(self.anchors), ", "["),
    ("self.gaps, self.opening, h", "self.opening, h"),
    ("self.opening, h", "h"),
    (", history.slots]", "]"),
):
    guard(
        "Automatic.every_stored_name_is_checked",
        "Compiler.data",
        before,
        after,
        "index_history",
    )
guard(
    "Automatic.metadata_does_not_accumulate",
    "Compiler.feed",
    "encode(book.meta)) > MAX_ROW",
    "encode(book.meta)) >= MAX_ROW",
    "index_history",
)
guard(
    "Automatic.metadata_does_not_accumulate",
    "Compiler.feed",
    "len(encode(book.meta)) > MAX_ROW",
    "False",
    "index_history",
)
for test, before, after in (
    ("does_not_accumulate", 'event["kind"] in MARKET_ONLY', 'event["kind"] != "metadata"'),
    ("does_not_accumulate", "bool(market) and (", "False and ("),
    ("is_measured_as_it_is_stored", "not isinstance(market, str)", "False"),
):
    guard("Automatic.metadata_" + test, "Compiler.feed", before, after, "index_history")
guard(
    "Automatic.restored_metadata_is_measured",
    "Compiler.feed",
    "described = True",
    'described = kind == "event"',
    "index_history",
)
for target, before in (("build", "BUILD_WAIT"), ("build_automatic", "FINAL_WAIT")):
    cache(
        "Publication.builds_wait_for_a_busy_guard",
        target,
        f"patient_writer(cache, root, {before})",
        "patient_writer(cache, root, 0)",
    )
for test, target, before, after in (
    ("leftover_generations_are_swept", "sweep", "path.stem not in named", "False"),
    ("leftover_generations_are_swept", "sweep", "return  # An", "pass  # An"),
    ("refusals_are_reported_once_and_slow_down", "follow", "reason != refused", "True"),
    ("refusals_are_reported_once_and_slow_down", "follow", "time.monotonic() >= retry", "True"),
    (
        "each_publication_checks_only_its_own_hour",
        "LiveIndex.publish",
        "check_segment(self.path, cache, set())",
        "check_destination(self.root, cache)",
    ),
    (
        "each_publication_checks_only_its_own_hour",
        "LiveIndex.publish",
        "check_segment(self.path, cache, set())",
        "pass",
    ),
):
    guard("Publication." + test, target, before, after)
for test, target, before, after in (
    ("interrupted_guard_is_completed", "writer", "elif regular(guard) == 0", "elif False"),
    (
        "interrupted_guard_is_completed",
        "writer",
        "and list(cache.iterdir()) == [guard]",
        "",
    ),
    ("builds_wait_for_a_busy_guard", "patient_writer", "time.monotonic() >= end", "True"),
    ("explicit_build_steps_aside", "build", "time.sleep(BUILD_PAUSE)", "pass"),
    (
        "renamed_case_is_the_same_recording",
        "require_owner",
        "os.path.normcase(root)",
        "str(root)",
    ),
):
    cache("Publication." + test, target, before, after)

for condition in ("key[2] != inode", "key[0] != length"):
    cache("Rollover.change_at_writer_close", "staged_version", condition)
for variable in ("saved", "staged_key"):
    cache("Rollover.change_at_writer_close", "generate", variable + " = UNVERIFIED", "pass")
    guard(
        "Rollover.change_at_writer_close",
        "LiveIndex.publish",
        variable + " = UNVERIFIED",
        "pass",
    )
