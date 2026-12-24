import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from polywitness.demo.generate import recording, wallet
from polywitness.mcp.server import run
from polywitness.mcp.tools import TOOLS, Tools
from polywitness.tape.recorder import FORMAT_VERSION
from tests import FLAGS
from tests.wallet.fakev2 import ADDRESS, SIBLING, Venue, position, reward


def request(method, **params):
    return {"jsonrpc": "2.0", "method": method, "params": params}


def call(name, **args):
    return request("tools/call", name=name, arguments=args)


class Stdio(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.address = wallet(self.root)

    def send(self, lines, *options, expected_lines=None):
        data = b""
        for i, item in enumerate(lines):
            if isinstance(item, dict):
                if not item["method"].startswith("notifications/"):
                    item["id"] = i
                data += json.dumps(item).encode() + b"\n"
            else:
                data += item
        env = dict(os.environ, POLYWITNESS_OFFLINE="1", POLYWITNESS_HOME=str(self.root))
        process = subprocess.run(
            [sys.executable, "-m", "polywitness", "mcp", *options],
            creationflags=FLAGS,
            input=data,
            capture_output=True,
            env=env,
            timeout=10,
        )
        replies = process.stdout.splitlines()
        if expected_lines is not None:
            self.assertEqual(len(replies), expected_lines, process.stderr)
        self.assertEqual(process.returncode, 0, process.stderr)
        return [json.loads(line) for line in replies]

    def test_empty_arguments(self):
        tools = Tools(self.root, Mock(get=Mock(return_value=[])))
        reply = tools.call("list_markets", None)
        self.assertFalse(reply.get("isError"), reply)
        self.assertEqual(reply, tools.call("list_markets", {}))
        text = tools.call("list_markets", ["x"])["content"][0]["text"]
        self.assertIn("arguments must be an object", text)

    def test_unknown_arguments(self):
        tools = Tools(self.root)
        for name, args, named in (
            ("audit_wallet", dict(address=self.address, claim=5), "claim"),
            ("list_markets", dict(asset="1"), "asset"),
            ("get_activity", dict(address=self.address, offset=5), "cursor instead of offset"),
        ):
            with self.subTest(tool=name):
                result = tools.call(name, args)
                self.assertTrue(result["isError"])
                text = result["content"][0]["text"]
                self.assertIn("unknown argument", text)
                self.assertIn(named, text)
        self.assertFalse(tools.call("audit_wallet", dict(address=self.address))["isError"])

    def test_protocol(self):
        replies = self.send(
            [
                request("initialize", protocolVersion="2024-11-05"),
                request("notifications/initialized"),
                request("tools/list"),
                b"{\n",
                request("other"),
                call("audit_wallet", address=self.address),
                call("audit_wallet", address="0x" + "0" * 40),
                call("get_book", asset="1"),
            ]
        )
        self.assertEqual(len(replies), 7)
        self.assertEqual(replies[0]["result"]["protocolVersion"], "2024-11-05")
        tools = replies[1]["result"]["tools"]
        self.assertEqual(len(tools), 11)
        self.assertEqual(
            {t["name"] for t in tools},
            set(
                "get_wallet_summary get_positions get_closed_positions get_activity get_trades audit_wallet get_tape_health get_book get_book_at list_markets analyze_recording".split()
            ),
        )
        self.assertEqual([r["error"]["code"] for r in replies[2:4]], [-32700, -32601])
        self.assertIn("floor_net", replies[4]["result"]["content"][0]["text"])
        self.assertIn("collect", replies[5]["result"]["content"][0]["text"])
        self.assertTrue(all(r["result"].get("isError") for r in replies[5:]))

    def test_recording(self):
        replies = self.send(
            [
                call("get_book", asset="1"),
                call("get_book_at", asset="1", t=1600),
                call("list_markets"),
                call("analyze_recording"),
                call("get_tape_health"),
            ],
            "--recording",
            str(recording(self.root)),
        )
        data = [json.loads(r["result"]["content"][0]["text"]) for r in replies]
        self.assertEqual([r["state"] for r in data[:2]], ["ok", "dirty"])
        self.assertEqual(data[-1]["assets"], 2)

    def test_wallet_output_precision(self):
        from polywitness.wallet.forensics import audit

        receipt = audit([reward(1, usdc_size=0.1), reward(2, usdc_size=0.2)])
        tools = Tools(self.root)
        for name in ("audit_wallet", "get_wallet_summary"):
            with self.subTest(name=name), patch.object(tools, "invoke", return_value=receipt):
                result = tools.call(name, {"address": self.address})
                self.assertEqual(json.loads(result["content"][0]["text"])["rewards"], 0.3)
                self.assertEqual(receipt["rewards"], 0.1 + 0.2)

    def test_wallet_tools_refuse_nonfinite_numbers(self):
        tools = Tools(self.root)
        for name in ("get_wallet_summary", "audit_wallet"):
            for value in (float("nan"), float("inf"), float("-inf")):
                with (
                    self.subTest(name=name, value=value),
                    patch.object(
                        tools, "invoke", return_value={"nested": [{"position_pnl": value}]}
                    ),
                ):
                    result = tools.call(name, {"address": self.address})
                    self.assertTrue(result["isError"])
                    self.assertIn("nonfinite", result["content"][0]["text"].lower())

    def test_corrupt_recording(self):
        from polywitness.tape.recorder import segment

        path = segment(self.root / "archive", 0)
        path.parent.mkdir(parents=True)
        path.write_bytes(bytes.fromhex("1f8b0800000000000003ffffffff"))
        replies = self.send(
            [
                call("analyze_recording"),
                call("get_tape_health"),
                call("get_book_at", asset="1", t=1),
            ],
            "--recording",
            str(self.root),
            expected_lines=3,
        )
        for reply in replies:
            self.assertNotIn("error", reply)
            self.assertTrue(reply["result"].get("isError"))
            message = json.loads(reply["result"]["content"][0]["text"])
            self.assertEqual(message.get("reason"), "invalid_recording")

    def test_invalid_event_and_version(self):
        from polywitness.tape.recorder import append, segment

        for row, reason in (
            (
                dict(
                    v=FORMAT_VERSION,
                    t=1,
                    type="event",
                    asset="1",
                    event=dict(kind="timer"),
                    state="ok",
                    previous="ok",
                ),
                "invalid_recording",
            ),
            (dict(v=FORMAT_VERSION + 1, t=1, type="watermark"), "format_version"),
        ):
            with self.subTest(reason=reason):
                root = self.root / reason
                append(segment(root / "archive", 0), [row])
                replies = self.send(
                    [
                        call("get_tape_health"),
                        call("analyze_recording"),
                        call("get_book_at", asset="1", t=1),
                        request("ping"),
                    ],
                    "--recording",
                    str(root),
                    expected_lines=4,
                )
                self.assertEqual(replies[-1]["result"], {})
                for reply in replies[:-1]:
                    self.assertTrue(reply["result"]["isError"])
                    self.assertEqual(
                        json.loads(reply["result"]["content"][0]["text"])["reason"], reason
                    )

    def test_damaged_wallet_receipt(self):
        from polywitness.wallet.collector import directory, file_for

        path = file_for(directory(self.root, self.address), "positions")
        path.write_bytes(b"{")
        reply, pong = self.send([call("audit_wallet", address=self.address), request("ping")])
        self.assertEqual(pong["result"], {})
        report = json.loads(reply["result"]["content"][0]["text"])
        self.assertTrue(report["incomplete_walk_warning"])
        self.assertFalse(report["complete"])
        self.assertIsNone(report.get("generation"))
        self.assertIn("unreadable_file", [r["reason"] for r in report["reasons"]])

    def test_wallet_claim_difference(self):
        (reply,) = self.send([call("audit_wallet", address=self.address, claimed_pnl=0)])
        report = json.loads(reply["result"]["content"][0]["text"])
        self.assertIs(report.get("claim_differs"), True)
        self.assertFalse(report["incomplete_walk_warning"])
        self.assertIn("claim_difference", [r["reason"] for r in report["reasons"]])

    def bad_ids(self):
        return [
            b'{"jsonrpc":"2.0","method":"ping","id":' + value + b"}\n"
            for value in (b"1e400", b"{}", b"NaN", b"true", b"[]", b"Infinity", b"-Infinity")
        ]

    def test_invalid_ids_stdio(self):
        replies = self.send(
            [request("ping"), *self.bad_ids(), request("ping")],
            expected_lines=len(self.bad_ids()) + 2,
        )
        self.assertEqual(replies[0]["result"], {})
        self.assertEqual(replies[-1]["result"], {})
        for reply in replies[1:-1]:
            self.assertIsNone(reply["id"])
            self.assertEqual(reply.get("error", {}).get("code"), -32600)

    def local_lines(self, lines, tools=None):
        stream = Mock(buffer=io.BytesIO(b"".join(lines)))
        with patch("sys.stdin", stream), patch("sys.stdout", new_callable=io.StringIO) as out:
            self.assertEqual(run(tools), 0)
        return [json.loads(line) for line in out.getvalue().splitlines()]

    def test_id_types(self):
        ids = [None, "test", 1.5, -10]
        valid = [json.dumps(dict(request("ping"), id=i)).encode() + b"\n" for i in ids]
        with patch("polywitness.mcp.server.logging.exception"):
            replies = self.local_lines([*self.bad_ids(), *valid])
        self.assertEqual(
            [r.get("error", {}).get("code") for r in replies[: -len(ids)]],
            [-32600] * len(self.bad_ids()),
        )
        self.assertEqual([r["id"] for r in replies[-len(ids) :]], ids)

    def test_tool_exception_id(self):
        tools = Mock()
        tools.call.side_effect = RuntimeError("tool failure")
        lines = [
            json.dumps(dict(req, id=i)).encode() + b"\n"
            for i, req in [(7, call("list_markets")), ("next", request("ping"))]
        ]
        with self.assertLogs(level="ERROR"):
            replies = self.local_lines(lines, tools)
        self.assertEqual(replies[0]["error"]["code"], -32603)
        self.assertEqual(replies[0]["id"], 7)
        self.assertEqual(replies[1]["id"], "next")
        self.assertEqual(replies[1]["result"], {})

    def test_unserializable_result(self):
        tools = Mock()
        tools.call.return_value = {"bad": float("nan")}
        lines = [
            json.dumps(dict(req, id=i)).encode() + b"\n"
            for i, req in enumerate([call("list_markets"), request("ping")], 41)
        ]
        with self.assertLogs(level="ERROR"):
            try:
                replies = self.local_lines(lines, tools)
            except (ValueError, TypeError) as exc:
                self.fail(f"result serialization escaped the request guard: {exc}")
        self.assertEqual(replies[0]["error"]["code"], -32603)
        self.assertEqual(replies[0]["id"], 41)
        self.assertEqual(replies[1]["result"], {})
        self.assertEqual(replies[1]["id"], 42)

    def test_total_drain_limit(self):
        # Produce a long stream without materializing the whole line.
        class LongLine:
            remaining = 65 * 1024**2
            tail = io.BytesIO(b'\n{"jsonrpc":"2.0","method":"ping","id":42}\n')

            def readline(self, size):
                if not self.remaining:
                    return self.tail.readline(size)
                count = min(self.remaining, size)
                self.remaining -= count
                return b"x" * count

        stream = LongLine()
        with (
            patch("sys.stdin", Mock(buffer=stream)),
            patch("sys.stdout", new_callable=io.StringIO) as out,
        ):
            self.assertEqual(run(None), 0)
        self.assertEqual(stream.remaining, 1024**2)
        replies = [json.loads(line) for line in out.getvalue().splitlines()]
        self.assertEqual(len(replies), 1)
        self.assertEqual(replies[0]["error"]["code"], -32600)
        self.assertIsNone(replies[0]["id"])

    def test_oversized_request(self):
        ping = json.dumps(dict(request("ping"), id=5)).encode()
        long_line = ping.ljust(2 * 1024**2) + b"\n"
        normal = ping + b"\n"
        for replies in (
            self.send([long_line, normal], expected_lines=2),
            self.local_lines([long_line, normal]),
        ):
            self.assertEqual(len(replies), 2)
            self.assertEqual(replies[0].get("error", {}).get("code"), -32600)
            self.assertIsNone(replies[0]["id"])
            self.assertEqual(replies[1]["result"], {})
        self.assertEqual(self.local_lines([ping.ljust(1024**2) + b"\n"])[0]["result"], {})
        self.assertEqual(self.local_lines([long_line[:-1]])[0]["error"]["code"], -32600)

    def test_cursor(self):
        tools = Tools(self.root)
        venue = Venue()
        tools.client = venue.client
        venue.accounts[ADDRESS] = [SIBLING]
        for name in ("activity", "trades"):
            venue.add(reward(2, proxy_wallet=SIBLING), reward(1), route=name)
        for status in ("OPEN", "CLOSED"):
            venue.put(position(1, 1), position(2, 2), status=status)
        for tool in TOOLS[1:5]:
            name = tool["name"]
            props = tool["inputSchema"]["properties"]
            self.assertIn("cursor", props)
            self.assertNotIn("offset", props)
            self.assertTrue(tools.call(name, dict(address=ADDRESS, offset=0))["isError"])
            key = "positions" if name.endswith("positions") else name[4:]
            if key == "positions":
                self.assertIn("oldest", tool["description"])

            def page(**params):
                result = tools.call(name, dict(address=ADDRESS, **params))
                self.assertFalse(result["isError"])
                return json.loads(result["content"][0]["text"])

            first = page(limit=1)
            self.assertEqual(set(first), {"address", "count", "next_cursor", key})
            self.assertIsNotNone(first["next_cursor"])
            if key != "positions":
                self.assertEqual(first[key][0]["proxy_wallet"], SIBLING)
            second = page(limit=1, cursor=first["next_cursor"])
            self.assertIsNone(second["next_cursor"])
            self.assertNotEqual(first[key], second[key])
            page(limit=500)
            self.assertEqual(venue.calls[-1][1]["limit"], "200")
            self.assertNotIn("end", venue.calls[-1][1])
