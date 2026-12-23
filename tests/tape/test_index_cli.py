import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from polywitness.cli import main
from polywitness.config import load
from polywitness.paths import replay_cache
from polywitness.tape import index
from polywitness.tape.client import Recording
from polywitness.tape.core import Tape
from polywitness.tape.recorder import HOUR, append, segment
from polywitness.tape.replay import Replay

from .helpers import Capture, snapshot


class IndexCommands(unittest.TestCase):
    def setUp(self):
        self.enterContext(
            patch.object(index, "disk_usage", return_value=SimpleNamespace(free=10**10))
        )
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.recording = root / "recording"
        self.cache = root / "explicit cache"
        self.config = root / "settings.toml"
        self.config.write_text(
            f"[tape]\nreplay_index = {json.dumps(str(self.cache))}\n"
            "disk_floor_bytes = 101\ndisk_resume_margin_bytes = 23\n",
            encoding="utf8",
        )
        self.enterContext(patch.dict(os.environ, POLYWITNESS_HOME=str(root)))
        for key in (
            "REPLAY_INDEX",
            "REPLAY_INDEX_MODE",
            "DISK_FLOOR_BYTES",
            "DISK_RESUME_MARGIN_BYTES",
        ):
            os.environ.pop("POLYWITNESS_TAPE_" + key, None)
        self.write_hour(0)
        self.source_args = ["--recording", str(self.recording)]
        self.cache_args = ["--cache", str(self.cache)]

    def write_hour(self, hour):
        rows = Capture()
        tape = Tape(load(env={})["tape"], rows)
        tape.up(hour, 1, "a", ["1"])
        tape.frame(hour + 1, 1, "a", json.dumps(snapshot()))
        tape.checkpoint(hour + 2)
        append(segment(self.recording, hour), rows)

    def invoke(self, *args, status=0):
        errors = io.StringIO()
        output = io.StringIO()
        with redirect_stderr(errors), redirect_stdout(output):
            try:
                code = main(["--config", str(self.config), *args])
            except SystemExit as exc:
                code = exc.code
        self.assertEqual(code, status, errors.getvalue())
        return output.getvalue(), errors.getvalue()

    def test_required_paths(self):
        for action in ("build", "verify", "inspect", "remove"):
            missing = "--recording" if action in ("build", "verify") else "--cache"
            with (
                self.subTest(action=action, missing=missing),
                patch("polywitness.cli.dispatch") as dispatch,
                redirect_stderr(io.StringIO()) as errors,
            ):
                with self.assertRaises(SystemExit) as caught:
                    main(["tape", "index", action])
                self.assertEqual(caught.exception.code, 2)
                self.assertIn(missing, errors.getvalue())
                dispatch.assert_not_called()

    def test_config(self):
        self.assertEqual(load(env={})["tape"]["replay_index"], "")
        self.assertEqual(load(self.config, env={})["tape"]["replay_index"], str(self.cache))
        self.assertEqual(
            load(self.config, env={"POLYWITNESS_TAPE_REPLAY_INDEX": ""})["tape"][
                "replay_index"
            ],
            "",
        )

    def test_mode_layers(self):
        key = "tape.replay_index_mode"
        env = {"POLYWITNESS_TAPE_REPLAY_INDEX_MODE": "off"}
        self.assertEqual(load(env={})["tape"]["replay_index_mode"], "auto")
        self.config.write_text('[tape]\nreplay_index_mode = "manual"\n', encoding="utf8")
        self.assertEqual(load(self.config, env={})["tape"]["replay_index_mode"], "manual")
        self.assertEqual(load(self.config, env=env)["tape"]["replay_index_mode"], "off")
        self.assertEqual(
            load(self.config, {key: "auto"}, env)["tape"]["replay_index_mode"], "auto"
        )
        self.config.write_text('[tape]\nreplay_index_mode = "paused"\n', encoding="utf8")
        for file, flags, variables in (
            (self.config, {}, {}),
            (None, {}, dict.fromkeys(env, "paused")),
            (None, {key: "paused"}, {}),
        ):
            with self.assertRaisesRegex(ValueError, "replay_index_mode"):
                load(file, flags, variables)

    def assert_warning(self, errors):
        for text in (
            "current hour as it grows",
            "separate cache for each recording",
            "processor time and disk space",
            "separately at low priority",
            "size limit",
            "oldest index files are removed",
            "Recordings are never removed",
            "--replay-index-mode manual",
            "--replay-index-mode off",
        ):
            self.assertIn(text, errors)

    def test_mode_notice_and_flag(self):
        report, errors = self.invoke("tape", "index", "mode", *self.source_args)
        self.assertEqual(json.loads(report), dict(mode="auto", cache=str(self.cache)))
        self.assert_warning(errors)
        with patch("polywitness.tape.app.serve") as serve:
            _, errors = self.invoke("tape", "run", *self.source_args)
            self.assertIn("mode is auto", errors)
            self.assert_warning(errors)
            for mode in ("manual", "off", "auto"):
                with self.subTest(mode=mode):
                    with patch.dict(os.environ, POLYWITNESS_TAPE_REPLAY_INDEX_MODE="manual"):
                        _, errors = self.invoke(
                            "tape", "run", *self.source_args, "--replay-index-mode", mode
                        )
                    self.assertEqual(serve.call_args.args[0]["replay_index_mode"], mode)
                    self.assertIn(f"mode is {mode}", errors)
                    self.assert_warning(errors)
        self.invoke("tape", "run", "--replay-index-mode", "paused", status=2)

    def test_off_refuses_build_and_reads(self):
        with patch.dict(os.environ, POLYWITNESS_TAPE_REPLAY_INDEX_MODE="off"):
            _, error = self.invoke("tape", "index", "build", *self.source_args, status=2)
        self.assertIn("set replay_index_mode to manual or auto", error)
        self.assertFalse(self.cache.exists())
        self.invoke("tape", "index", "build", *self.source_args, *self.cache_args)
        reader = Replay(self.recording, index=self.cache, index_mode="off")
        with patch.object(index, "verified", wraps=index.verified) as verified:
            self.assertEqual(reader.at("1", 2)["state"], "ok")
            verified.assert_not_called()
        health = reader.health()["replay_index"]
        self.assertEqual(health["mode"], "off")
        self.assertEqual(health["used"], 0)
        self.assertEqual(health["fallback"], {})

    def test_damaged_json_reason(self):
        segment(self.recording, HOUR, compressed=False).parent.mkdir(parents=True)
        segment(self.recording, HOUR, compressed=False).write_bytes(b'{"v":2,"t":\n')
        _, progress = self.invoke("tape", "index", "build", *self.source_args, status=2)
        self.assertIn(f"Skipping {index.label(HOUR)} UTC: invalid recording JSON\n", progress)
        self.assertNotIn("column", progress)

    def test_selection_and_reserve(self):
        hours = ["1970-01-01T00", "1970-01-01T01"]
        selection = ["--hour", hours[0], "--hour", hours[1]]
        other = self.cache.with_name("other")
        with patch("polywitness.tape.index.build", return_value={}) as build:
            self.invoke(
                "tape", "index", "build", *self.source_args, "--cache", str(other), *selection
            )
            build.assert_called_once()
            self.assertEqual(build.call_args.args, (self.recording, other, hours))
            self.assertEqual(build.call_args.kwargs.get("floor"), 124)
        other.mkdir()
        with patch("polywitness.tape.index.remove", return_value={}) as remove:
            self.invoke("tape", "index", "remove", "--cache", str(other), *selection)
            remove.assert_called_once_with(other, hours)

    def test_missing_folders_are_named(self):
        missing = str(self.recording.with_name("missing"))
        for action in ("inspect", "remove"):
            with self.subTest(action=action):
                _, error = self.invoke("tape", "index", action, "--cache", missing, status=2)
                self.assertIn(f"no replay index at {missing}", error)
        _, error = self.invoke(
            "tape", "index", "verify", *self.source_args, "--cache", missing, status=2
        )
        self.assertIn(f"no replay index at {missing}", error)
        for action in ("build", "verify"):
            with self.subTest(action=action):
                _, error = self.invoke(
                    "tape", "index", action, "--recording", missing, *self.cache_args, status=2
                )
                self.assertIn(f"no recording folder at {missing}", error)

    def test_commands(self):
        build, progress = self.invoke(
            "tape", "index", "build", *self.source_args, *self.cache_args
        )
        self.assertTrue(json.loads(build))
        self.assertIn("estimat", progress.lower())
        self.assertGreater(len(progress.splitlines()), 1)
        for action, args in (("inspect", []), ("verify", self.source_args), ("remove", [])):
            report, _ = self.invoke("tape", "index", action, *args, *self.cache_args)
            self.assertTrue(json.loads(report))
        reader = Recording(self.recording, index=self.cache)
        self.assertEqual(reader.get("book_at", {"asset": "1", "t": 2})["state"], "ok")
        self.assertTrue(reader.get("health")["replay_index"]["fallback"])

    def test_build_skips_bad_hours(self):
        append(segment(self.recording, HOUR), [dict(v=1, t=HOUR, type="watermark")])
        self.write_hour(2 * HOUR)
        append(segment(self.recording, 3 * HOUR), [])
        self.write_hour(4 * HOUR)
        _, progress = self.invoke(
            "tape", "index", "build", *self.source_args, *self.cache_args, status=2
        )
        report, _ = self.invoke("tape", "index", "inspect", *self.cache_args)
        hours = [index.label(h * HOUR) for h in range(5)]
        self.assertEqual(list(json.loads(report)["hours"]), [hours[0], hours[2], hours[4]])
        self.assertIn(f"Skipping {hours[1]} UTC: unsupported recording version", progress)
        self.assertIn(f"Skipping {hours[3]} UTC: empty recording", progress)
        self.assertEqual(len(list(self.cache.glob("*.pwi"))), 3)
        self.assertFalse(list(self.cache.glob("*.tmp")))

        full = Replay(self.recording, index_mode="off")
        indexed = Replay(self.recording, index=self.cache)
        expected = full.at("1", 4 * HOUR + 2)
        self.assertEqual(expected["state"], "ok")
        self.assertEqual(indexed.at("1", 4 * HOUR + 2), expected)
        self.assertEqual(indexed.health()["replay_index"]["used"], 1)
        self.assertEqual(indexed.health()["replay_index"]["fallback"], {})

        self.assertEqual(indexed.at("1", HOUR + 2), full.at("1", HOUR + 2))
        self.assertEqual(indexed.health()["replay_index"]["used"], 1)
        self.assertEqual(indexed.health()["replay_index"]["fallback"], {"missing": 1})

    def test_build_skips_invalid_date_folders(self):
        dates = ("1970/02/30/01", "archive/1971/ab/cd/01")
        for date in dates:
            # Both representations of a bad folder must be reported only once.
            for filename in ("tape.jsonl", "tape.jsonl.gz"):
                append(self.recording / date / filename, [])
        ignored = self.recording / "1972/ab/cd/01" / "tape.jsonl.bak"
        ignored.parent.mkdir(parents=True)
        ignored.write_bytes(b"")
        later = "1973-01-01T00"
        self.write_hour(index.parse(later))

        _, progress = self.invoke("tape", "index", "build", *self.source_args, status=2)
        for date in dates:
            self.assertEqual(progress.count(f"Skipping {date}: invalid date folder\n"), 1)
        self.assertNotIn("1972/ab/cd/01", progress)
        report, _ = self.invoke("tape", "index", "verify", *self.source_args)
        self.assertEqual(list(json.loads(report)["hours"]), [index.label(0), later])
        self.assertFalse(list(self.cache.glob("*.tmp")))

    def test_build_only_invalid_date_folders(self):
        segment(self.recording, 0).unlink()
        date = "1970/02/30/01"
        append(self.recording / date / "tape.jsonl.gz", [])
        _, progress = self.invoke("tape", "index", "build", *self.source_args, status=2)
        self.assertIn(f"Skipping {date}: invalid date folder\n", progress)
        self.assertFalse(self.cache.exists())

    def test_build_skips_timestamp_range_errors(self):
        date = "0001/01/01/00"
        append(self.recording / date / "tape.jsonl.gz", [])
        parse = index.parse
        # Supported timestamp ranges depend on the platform.
        for error in (
            OSError("timestamp out of range"),
            OverflowError("timestamp out of range"),
        ):

            def parse_hour(text):
                if text == "0001-01-01T00":
                    raise error
                return parse(text)

            with (
                self.subTest(error=type(error).__name__),
                patch.object(index, "parse", side_effect=parse_hour),
            ):
                try:
                    _, progress = self.invoke(
                        "tape", "index", "build", *self.source_args, status=2
                    )
                except OverflowError as exc:
                    self.fail(f"date parsing stopped the build: {exc}")
                self.assertIn(f"Skipping {date}: invalid date folder\n", progress)
                self.assertTrue(self.cache.exists())

    def test_explicit_malformed_hour_is_strict(self):
        append(self.recording / "1970/02/30/01" / "tape.jsonl.gz", [])
        for invalid in ("1970-02-30T01", "1970-ab-cdT01", "1970-1-01T00"):
            with self.subTest(hour=invalid):
                _, progress = self.invoke(
                    "tape",
                    "index",
                    "build",
                    *self.source_args,
                    "--hour",
                    index.label(0),
                    "--hour",
                    invalid,
                    status=2,
                )
                self.assertNotIn("Skipping", progress)
                self.assertFalse(self.cache.exists())
        report, progress = self.invoke(
            "tape", "index", "build", *self.source_args, "--hour", index.label(0)
        )
        self.assertEqual(list(json.loads(report)["hours"]), [index.label(0)])
        self.assertNotIn("Skipping", progress)

    def test_verify_stale(self):
        self.invoke("tape", "index", "build", *self.source_args, *self.cache_args)
        append(segment(self.recording, 0), [dict(v=2, t=3, type="watermark")])
        with redirect_stderr(io.StringIO()), redirect_stdout(io.StringIO()):
            with self.assertRaises(SystemExit) as caught:
                main(
                    [
                        "--config",
                        str(self.config),
                        "tape",
                        "index",
                        "verify",
                        *self.source_args,
                        *self.cache_args,
                    ]
                )
            self.assertEqual(caught.exception.code, 2)

    def test_consumers(self):
        self.invoke("tape", "index", "build", *self.source_args, *self.cache_args)
        self.check_consumers("auto", self.cache)

    def test_default_consumers_in_manual(self):
        self.config.write_text(
            '[tape]\nreplay_index_mode = "manual"\ndisk_floor_bytes = 0\n'
            "disk_resume_margin_bytes = 0\n",
            encoding="utf8",
        )
        report, _ = self.invoke("tape", "index", "mode", *self.source_args)
        cache = Path(json.loads(report)["cache"])
        self.assertEqual(cache.parent, self.recording.parent / "replay-index")
        self.assertNotEqual(cache, replay_cache(self.recording.with_name("other")))
        self.assertFalse(cache.is_relative_to(self.recording))
        self.assertEqual(cache, replay_cache(self.recording / ".." / self.recording.name))
        self.invoke("tape", "index", "build", *self.source_args)
        self.invoke("tape", "index", "verify", *self.source_args)
        self.check_consumers("manual", cache)

    def check_consumers(self, mode, cache):
        with patch("polywitness.mcp.server.run", return_value=0) as run:
            self.invoke("mcp", *self.source_args)
            mcp = run.call_args.args[0].tape
        with patch("polywitness.web.server.serve", return_value=0) as serve:
            self.invoke("dash", *self.source_args)
            dashboard = serve.call_args.args[2]

        class BeforeListen(Exception):
            pass

        with (
            patch("polywitness.tape.app.guard"),
            patch("polywitness.tape.app.Server", side_effect=BeforeListen) as server,
            self.assertRaises(BeforeListen),
        ):
            self.invoke("tape", "run", *self.source_args)
        api = server.call_args.args[1]
        if mode == "auto":
            self.assertEqual(api.tape.recorder.auto_index.cache, cache)
        params = {"asset": "1", "t": 2}
        plain = Recording(self.recording, index_mode="off")
        expected = plain.get("book_at", params)
        self.assertEqual(plain.get("health").get("replay_index", {}).get("used"), 0)
        for name, client in (("server", api), ("dashboard", dashboard), ("mcp", mcp)):
            with self.subTest(client=name):
                self.assertEqual(client.get("book_at", params), expected)
                health = client.get("health", {}).get("replay_index", {})
                self.assertEqual(health.get("mode"), mode)
                self.assertEqual(health.get("used"), 1)
                self.assertEqual(health.get("fallback"), {})
                self.assertEqual(
                    (api.replay if name == "server" else client.replay).index, cache
                )
