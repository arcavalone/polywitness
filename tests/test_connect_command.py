import contextlib
import importlib.util
import io
import os
import queue
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from polywitness.connect import command, serve
from polywitness.connect.phone import Phone, Store


class CommandTests(unittest.TestCase):
    def test_executable(self):
        with patch.object(serve.os, "get_exec_path", return_value=[".", str(Path.cwd())]):
            with self.assertRaises(serve.Problem):
                serve.Runner()

    def test_runner(self):
        run = object.__new__(serve.Runner)
        run.exe = "unused"
        with (
            patch.object(serve, "Foreground") as fg,
            patch.object(serve.subprocess, "check_output", return_value=b"{}") as status,
        ):
            good = ("serve", "--https=8443", "http://127.0.0.1:5123")
            for args in [
                ("funnel",),
                ("reset",),
                good + ("--bg",),
                good + ("x",),
                ("serve", "--https=80", good[2]),
                good[:2] + ("http://localhost:123",),
            ]:
                with self.assertRaises(serve.Problem):
                    run.launch(args, deadline=1000)
                with self.assertRaises(serve.Problem):
                    run.status(args)
            fg.assert_not_called()
            status.assert_not_called()
            run.launch(good, deadline=1000)
            fg.assert_called_once_with(["unused", *good], deadline=1000)
            for args in (serve.DEVICE, serve.STATUS):
                run.status(args)
            self.assertEqual(status.call_count, 2)
            status.return_value = b"null"
            self.assertEqual(run.status(serve.STATUS), {})
            with self.assertRaises(serve.Problem):
                run.status(serve.DEVICE)
            status.return_value = b'{"BackendState":"Running","Self":null}'
            with self.assertRaisesRegex(serve.Problem, "No active private DNS"):
                serve.Serve(run).inspect()

    def test_forget(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = Store(tmp)
            store.save(Phone("localhost", "test", "value", 0))
            with patch.object(command, "Runner") as runner:
                self.assertEqual(command.main(tmp, {}, 15, True, False), 0)
                runner.assert_not_called()
                self.assertIsNone(store.load())

    def test_missing_extra(self):
        import sys

        with (
            patch.dict(
                sys.modules,
                {"polywitness.connect.session": None, "polywitness.connect.server": None},
            ),
            patch.object(command, "Runner") as runner,
        ):
            import builtins

            original = builtins.__import__

            def missing(name, *args, **kwargs):
                if name == "server":
                    raise ModuleNotFoundError(name="cryptography")
                return original(name, *args, **kwargs)

            with (
                patch("builtins.__import__", side_effect=missing),
                contextlib.redirect_stdout(io.StringIO()) as out,
            ):
                self.assertEqual(command.main(".", {}, 15, False, False), 1)
            self.assertIn("polywitness[connect]", out.getvalue())
            runner.assert_not_called()

    @unittest.skipIf(
        not os.getenv("CI") and importlib.util.find_spec("cryptography") is None,
        "requires the optional cryptography extra",
    )
    def test_end_during_start(self):
        settings = {"wallet": {"default_fee_rate": 0}}
        ended = (0, "Phone access ended.\n")
        for case, expected in (
            ("before", ended),
            ("launch", ended),
            ("waiting", ended),
            ("failure", (1, "Phone access unavailable: launch failed\n")),
            ("cleanup", (1, "Phone access unavailable: stop failed\n")),
        ):
            with self.subTest(case=case), tempfile.TemporaryDirectory() as tmp:
                run, guard, server = Mock(), Mock(), Mock()
                run.status.return_value = {
                    "BackendState": "Running",
                    "Self": {"DNSName": "demo.invalid."},
                }
                service = serve.Serve(run)
                if case == "before":
                    service.request_stop()
                elif case == "waiting":
                    guard.child.stdout.readline.return_value = b""
                    service.ready.wait = Mock(
                        side_effect=lambda timeout: service.request_stop()
                    )
                elif case == "cleanup":
                    guard.stop.side_effect = serve.Problem("stop failed")

                def launch(*args, **kwargs):
                    if case == "failure":
                        raise serve.Problem("launch failed")
                    if case != "waiting":
                        service.request_stop()
                    return guard

                run.launch.side_effect = launch
                with (
                    patch.object(command, "Runner", return_value=run),
                    patch.object(command, "Serve", return_value=service),
                    patch("polywitness.connect.server.adapter", return_value=server) as adapter,
                    contextlib.redirect_stdout(io.StringIO()) as out,
                ):
                    result = command.main(tmp, settings, 15, False, True)
                self.assertTrue(adapter.call_args.args[1].ended)
                server.server_close.assert_called_once_with()
                server.serve_forever.assert_not_called()
                if case in ("launch", "waiting", "cleanup"):
                    guard.stop.assert_called_once_with()
                self.assertEqual((result, out.getvalue()), expected)

    @unittest.skipIf(
        not os.getenv("CI") and importlib.util.find_spec("cryptography") is None,
        "requires the optional cryptography extra",
    )
    def test_shutdown(self):
        for case in ("normal", "start", "died", "exception", "stop", "expired"):
            s, service, server = Mock(), Mock(), Mock()
            events = queue.Queue()
            events.put("end")
            order = []
            s.phone = True
            s.ended = case == "expired"
            s.pairing_failed = False
            s.end.side_effect = lambda: order.append("end")
            server.server_close.side_effect = lambda: order.append("close")

            def stop():
                order.append("stop")
                if case == "stop":
                    raise serve.Problem("stop failed")

            service.stop.side_effect = stop
            service.alive.return_value = case not in ("died", "expired")
            if case == "start":
                service.start.side_effect = serve.Problem("failed")
            if case == "exception":
                service.alive.side_effect = RuntimeError()
            with (
                contextlib.redirect_stdout(io.StringIO()),
                contextlib.nullcontext()
                if case in ("normal", "expired")
                else self.assertRaises(RuntimeError),
            ):
                command.run_window(None, s, service, server, events)
            self.assertLess(order.index("end"), order.index("stop"))
            self.assertLess(order.index("stop"), order.index("close"))
