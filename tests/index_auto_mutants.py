"""Single reversions and their firing tests for automatic replay indexing."""

CASES = []


def add(label, module, target, before, after, test):
    CASES.append((label, f"polywitness.{module}", target, before, after, f"tape.test_{test}"))


def cli(test, label, module, target, before, after):
    add(label, module, target, before, after, "index_cli.IndexCommands.test_" + test)


cli(
    "mode_layers",
    "accept an unknown replay mode",
    "config",
    "_value",
    'if key == "replay_index_mode" and value not in INDEX_MODES:',
    "if False:",
)
cli(
    "mode_layers",
    "ignore the replay mode environment override",
    "config",
    "load",
    "if name in env:",
    'if name in env and key != "replay_index_mode":',
)
cli(
    "mode_layers",
    "ignore the replay mode in the file",
    "config",
    "load",
    "data.get(key, default)",
    'default if key == "replay_index_mode" else data.get(key, default)',
)
cli(
    "mode_layers",
    "lose the automatic default",
    "config",
    "load",
    "data.get(key, default)",
    'data.get(key, "manual" if key == "replay_index_mode" else default)',
)
cli(
    "mode_notice_and_flag",
    "ignore the recorder replay mode flag",
    "cli",
    "dispatch",
    '"tape.replay_index_mode": args.replay_index_mode,',
    '"tape.replay_index_mode": None,',
)
cli(
    "mode_notice_and_flag",
    "omit the recorder startup warning",
    "cli",
    "dispatch",
    'show_index_mode(settings["replay_index_mode"])',
    "pass",
)
cli(
    "mode_notice_and_flag",
    "omit the mode command warning",
    "cli",
    "index_command",
    "show_index_mode(mode)",
    "pass",
)
cli(
    "off_refuses_build_and_reads",
    "allow an explicit build with mode off",
    "cli",
    "index_command",
    'if cfg["replay_index_mode"] == "off":',
    "if False:",
)
cli(
    "off_refuses_build_and_reads",
    "read an index with mode off",
    "tape.replay",
    "Replay.__init__",
    'None if index_mode == "off" else ',
    "",
)
cli(
    "default_consumers_in_manual",
    "share one default cache across recordings",
    "paths",
    "replay_cache",
    " / key",
    "",
)
cli(
    "default_consumers_in_manual",
    "ignore offline reader mode",
    "cli",
    "dispatch",
    'index_mode=cfg["tape"]["replay_index_mode"]',
    'index_mode="auto"',
)
cli(
    "default_consumers_in_manual",
    "ignore tape server reader mode",
    "tape.app",
    "_serve",
    'index_mode=settings["replay_index_mode"]',
    'index_mode="auto"',
)
cli(
    "consumers",
    "ignore the recorder cache override",
    "tape.recorder",
    "Recorder.__init__",
    'replay_cache(self.root, settings.get("replay_index"))',
    "replay_cache(self.root)",
)
cli(
    "damaged_json_reason",
    "expose the JSON parser message",
    "tape.index",
    "skip_reason",
    "isinstance(exc, (json.JSONDecodeError, UnicodeError))",
    "False",
)


def auto(test, label, module, target, before, after):
    add(label, f"tape.{module}", target, before, after, "index_auto." + test)


auto(
    "AutomaticIndex.test_manual_and_off_do_not_start_a_builder",
    "ignore the recorder mode",
    "recorder",
    "Recorder.__init__",
    'if settings.get("replay_index_mode", "auto") == "auto":',
    "if True:",
)
auto(
    "AutomaticIndex.test_recorder_accepts_existing_settings_mappings",
    "require replay mode keys from existing recorder callers",
    "recorder",
    "Recorder.__init__",
    'settings.get("replay_index_mode", "auto")',
    'settings["replay_index_mode"]',
)
auto(
    "AutomaticIndex.test_watermark_drains_both_queues",
    "offer an hour before flushing its batch",
    "recorder",
    "Recorder._flush_batch",
    "        self.flush(batch)\n",
    "        if self._index_before is not None and any(\n"
    '            row.get("type") == "watermark" and row["t"] >= self._index_before + HOUR\n'
    "            for row in batch\n"
    "        ):\n"
    "            self.auto_index.submit(self._index_before)\n"
    "        self.flush(batch)\n",
)
auto(
    "AutomaticIndex.test_watermark_drains_both_queues",
    "close from any new-hour row",
    "recorder",
    "Recorder._flush_batch",
    'if row.get("type") == "watermark":',
    "if True:",
)
auto(
    "AutomaticIndex.test_pending_start_can_still_write_to_the_old_hour",
    "close while the original start row can still append",
    "recorder",
    "Recorder._flush_batch",
    "self.pending_start is None and ",
    "",
)
auto(
    "AutomaticIndex.test_only_this_run_and_no_retry",
    "offer an hour from before the run",
    "recorder",
    "Recorder._append",
    "if hour >= self._index_before:",
    "if True:",
)
auto(
    "AutomaticIndex.test_failed_start_hour_is_not_offered",
    "offer an hour before its first append succeeds",
    "recorder",
    "Recorder._append",
    "            self.written = append(path, rows, self.written, start=start)\n",
    "            self._index_hours.add(\n"
    "                int(datetime(*map(int, path.parts[-5:-1]), tzinfo=UTC).timestamp()) * 1000\n"
    "            )\n"
    "            self.written = append(path, rows, self.written, start=start)\n",
)
auto(
    "AutomaticIndex.test_only_this_run_and_no_retry",
    "retry a skipped hour",
    "recorder",
    "Recorder._flush_batch",
    "self._index_hours.remove(hour)",
    "pass",
)
auto(
    "AutomaticIndex.test_removed_hour_stays_removed",
    "retry an evicted hour",
    "recorder",
    "Recorder._flush_batch",
    "self._index_hours.remove(hour)",
    "pass",
)
auto(
    "AutomaticIndex.test_only_this_run_and_no_retry",
    "discard a build failure",
    "auto_index",
    "AutoIndex._run",
    "reason = skip_reason(exc)",
    "reason = None",
)
auto(
    "AutomaticIndex.test_only_this_run_and_no_retry",
    "omit the last build result",
    "auto_index",
    "AutoIndex.status",
    "last_build=self.last_build",
    "last_build=None",
)
auto(
    "AutomaticIndex.test_recorder_joins_its_builder_at_shutdown",
    "leave the builder running after shutdown",
    "recorder",
    "Recorder.stop",
    "self.auto_index.stop()",
    "pass",
)
auto(
    "AutomaticIndex.test_real_clock_refuses_an_open_hour",
    "index an active UTC hour",
    "index",
    "build_automatic",
    "if not closed(hour):",
    "if False:",
)
auto(
    "AutomaticIndex.test_auto_refuses_cache_inside_recording",
    "allow an automatic cache inside the recording",
    "index",
    "build_automatic",
    "cache = folder(cache, root)",
    "cache = Path(cache).resolve()",
)
auto(
    "AutomaticIndex.test_growing_following_hour_and_archival",
    "tie the build to a newly created following hour",
    "index",
    "build_automatic",
    "{hour: key}",
    "{hour: key, hour + HOUR: identity(root, hour + HOUR)}",
)
auto(
    "AutomaticIndex.test_neighbor_removed_before_publication",
    "tie the build to a disappearing following hour",
    "index",
    "build_automatic",
    "{hour: key}",
    "{hour: key, hour + HOUR: identity(root, hour + HOUR)}",
)
auto(
    "AutomaticIndex.test_growing_following_hour_and_archival",
    "rebuild a moved archive in auto mode",
    "index",
    "build_automatic",
    " or key[0] != segment(root, hour)",
    "",
)
auto(
    "AutomaticIndex.test_growing_following_hour_and_archival",
    "change the source while building",
    "index",
    "generate",
    'with path.open("rb") as raw,',
    'with path.open("wb") as raw,',
)
auto(
    "Eviction.test_oldest_owned_hours_only",
    "omit automatic eviction at the size limit",
    "index",
    "AutomaticBudget.require",
    "if need <= 0:\n            return",
    "if True:\n            return",
)
auto(
    "Eviction.test_oldest_owned_hours_only",
    "evict a newer hour before an older one",
    "index",
    "owned_hours",
    "sorted(groups.items())",
    "sorted(groups.items(), reverse=True)",
)
auto(
    "Eviction.test_oldest_owned_hours_only",
    "evict an unrelated file with an index-like name",
    "index",
    "owned_hours",
    "stream.read(len(header)) == header",
    "True",
)
for kept, dropped in (
    ("ValueError, OverflowError", "OSError"),
    ("ValueError, OSError", "OverflowError"),
    ("OSError, OverflowError", "ValueError"),
):
    auto(
        "Eviction.test_unconvertible_hour_name_is_kept",
        f"stop eviction on {dropped} from an odd hour name",
        "index",
        "owned_hours",
        "except ValueError, OSError, OverflowError:",
        f"except {kept}:",
    )
auto(
    "Eviction.test_unpublished_and_foreign_artifact_ownership",
    "keep an identifiable artifact whose build stopped before publication",
    "index",
    "owned_hours",
    "stream.read(len(header)) == header",
    "False",
)
auto(
    "Eviction.test_replaced_publication_cannot_delete_the_replacement",
    "delete a replaced publication",
    "index",
    "AutomaticBudget.require",
    "if stamp(path) != key:",
    "if False:",
)
auto(
    "Eviction.test_foreign_publication_before_build",
    "start an automatic build over a file the program did not write",
    "index",
    "build_automatic",
    "replaceable(cache, hour)",
    "pass",
)
auto(
    "Eviction.test_foreign_publication_during_build",
    "replace a file that appeared during an automatic build",
    "index",
    "generate",
    "require_owner(root, replaceable(cache, hour))",
    "pass",
)
auto(
    "Eviction.test_disk_preflight_before_creating_cache",
    "create a cache without space for the build",
    "index",
    "build_automatic",
    "initial.require_free(estimate + marker)",
    "pass",
)
auto(
    "Eviction.test_reserve_cannot_spend_evictions",
    "spend the free space returned by eviction",
    "index",
    "AutomaticBudget.require",
    "self.disk_credit += max(self.free() - before, self.reclaimed - reclaimed)",
    "self.disk_credit += self.reclaimed - reclaimed",
)
auto(
    "BuilderProcess.test_launch_passes_hidden_priority_flags",
    "launch the child without hidden low-priority flags",
    "auto_index",
    "launch",
    "creationflags=FLAGS",
    "creationflags=0",
)
auto(
    "BuilderProcess.test_child_lowers_posix_priority_and_watches_recorder",
    "start a POSIX build at normal priority",
    "auto_index",
    "child",
    "os.nice(10)",
    "pass",
)
auto(
    "BuilderProcess.test_priority_and_external_stop_after_ready",
    "start another build before the first ends",
    "auto_index",
    "AutoIndex._run",
    "reason = self._build(hour)",
    "threading.Thread(target=self._build, args=(hour,), daemon=True).start()\n                continue",
)
auto(
    "BuilderProcess.test_priority_and_external_stop_after_ready",
    "ignore a child stopped from outside",
    "auto_index",
    "AutoIndex._build",
    "if returncode:",
    "if False:",
)
auto(
    "BuilderProcess.test_priority_and_external_stop_after_ready",
    "drop the eviction count",
    "auto_index",
    "AutoIndex._build",
    "self.evicted += 1",
    "pass",
)
auto(
    "BuilderProcess.test_child_lowers_posix_priority_and_watches_recorder",
    "let the child outlive the recorder pipe",
    "auto_index",
    "child",
    "threading.Thread(target=watch_parent, daemon=True).start()",
    "pass",
)
auto(
    "BuilderProcess.test_recorder_keeps_flushing_during_a_build",
    "wait for a running build on the journal writer thread",
    "recorder",
    "Recorder._flush_batch",
    "self.auto_index.submit(hour)",
    "self.auto_index._build(hour)",
)
auto(
    "BuilderProcess.test_stop_while_child_is_being_created",
    "miss a child created during shutdown",
    "auto_index",
    "AutoIndex._build",
    "if self.stopping.is_set():",
    "if False:",
)

CASES.append(
    (
        "omit the auto index cost warning from the README",
        "tests.test_packaging",
        "README.md",
        "processor time and disk space",
        "local resources",
        "test_packaging.Package.test_auto_index_warning_in_readme",
    )
)
