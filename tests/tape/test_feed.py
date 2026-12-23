import asyncio
import json
import threading
import time
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from websockets.asyncio.server import serve

from polywitness.config import load
from polywitness.tape.core import Tape
from polywitness.tape.feed import Feed, Shard

from .helpers import Capture, snapshot, until


class Wire:
    close_code = None

    def __init__(self):
        self.messages = []
        self.hook = lambda: None

    async def send(self, msg):
        self.messages.append(json.loads(msg))
        self.hook()


class Streaming(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.rows = Capture()
        self.tape = Tape(load(overrides={"tape.new_conn_spacing_s": 0})["tape"], self.rows)
        self.tape.start()
        self.addCleanup(self.tape.stop)
        self.feed = Feed(self.tape, ping=0.03, stale=0.15, backoff=0.03)
        self.connections = []
        self.pings = 0
        self.respond = True
        self.block = asyncio.Event()
        self.block.set()

    async def server(self, ws):
        message = json.loads(await ws.recv())
        self.connections.append((ws, message["assets_ids"], time.monotonic()))
        await self.block.wait()
        await ws.send(json.dumps([snapshot(a) for a in message["assets_ids"]]))
        try:
            async for raw in ws:
                if raw == "PING":
                    self.pings += 1
                    if self.respond:
                        await ws.send("PONG")
        except Exception:
            pass

    async def launch(self, n):
        server = await serve(self.server, "127.0.0.1", 0)

        async def finish():
            self.block.set()
            await self.feed.close()
            server.close()
            await server.wait_closed()

        self.addAsyncCleanup(finish)
        self.feed.url = "ws://127.0.0.1:" + str(server.sockets[0].getsockname()[1])
        for i in range(n):
            self.feed.add(str(i))
        self.feed.start()
        await until(lambda: len(self.connections) >= len(self.feed.shards))

    async def test_shards(self):
        await self.launch(13)
        self.assertEqual(sorted(len(ids) for _, ids, _ in self.connections), [1, 12])

    async def test_ping(self):
        await self.launch(1)
        await asyncio.sleep(0.115)
        self.assertGreater(self.pings, 0)

    async def test_stale(self):
        self.respond = False
        await self.launch(1)
        await until(lambda: self.tape.counts["frames"] > 0)
        self.block.clear()
        await until(lambda: len(self.connections) >= 2, 1.5)
        self.assertEqual(self.connections[1][1], ["0"])
        await until(lambda: len(self.tape.sessions) == 1)
        self.assertFalse(self.tape.books["0"].synced)
        self.assertEqual(self.tape.gaps[0]["reason"], "stale_pong")
        self.block.set()
        await until(lambda: self.tape.books["0"].synced)

    async def test_close(self):
        await self.launch(1)
        await until(lambda: self.tape.counts["frames"] > 0)
        before = time.monotonic()
        await self.connections[0][0].close(1013)
        await until(lambda: len(self.connections) > 1)
        self.assertGreaterEqual(self.connections[1][2] - before, 0.02)
        self.assertEqual(self.tape.gaps[0].get("close_code"), 1013)
        self.assertEqual(self.tape.health()["close_codes"].get("1013"), 1)

    async def test_order(self):
        gate = threading.Event()
        self.tape.submit(lambda t: gate.wait(2))
        await self.launch(1)
        await until(lambda: len(self.tape.queue) >= 2)
        await self.connections[0][0].close(1013)
        await asyncio.sleep(0.05)
        self.assertFalse(self.tape.gaps)
        gate.set()
        await until(lambda: self.tape.gaps)
        kinds = [row.get("event", {}).get("kind", row["type"]) for row in self.rows]
        self.assertLess(kinds.index("book"), kinds.index("gap"))

    async def test_neighbors(self):
        s = self.feed.add("1")
        s.session = "a"
        wire = Wire()
        wire.hook = lambda: self.feed.add("2")
        await self.feed.sync(s, wire, True)
        await self.feed.sync(s, wire)
        self.assertEqual([x["assets_ids"] for x in wire.messages], [["1"], ["2"]])
        self.feed.drop("1")
        wire.hook = lambda: self.feed.add("1")
        await self.feed.sync(s, wire)
        self.assertEqual(
            [x["operation"] for x in wire.messages[-2:]], ["unsubscribe", "subscribe"]
        )
        await self.feed.sync(s, wire)
        self.assertEqual(len(wire.messages), 4)
        s.refresh.add("2")
        wire.hook = lambda: setattr(wire, "close_code", 1013)
        await self.feed.sync(s, wire)
        self.assertEqual(wire.messages[-1]["operation"], "unsubscribe")

    def test_budget(self):
        grant = self.feed.budget
        self.assertTrue(grant("1", 0))
        self.assertTrue(grant("2", 0.1))
        self.assertFalse(grant("3", 0.99))
        self.assertTrue(grant("3", 1))
        self.assertFalse(grant("1", 29))
        self.assertTrue(grant("1", 30))

    async def test_real_spacing(self):
        spacing = 0.125
        self.tape.cfg["new_conn_spacing_s"] = spacing
        self.feed.url = "ws://127.0.0.1"
        now = 0
        attempts = []

        async def sleep(delay):
            nonlocal now
            now += delay

        def connect(*args, **kwargs):
            attempts.append(now)
            # End each shard's run at its first connection attempt.
            raise asyncio.CancelledError

        with (
            patch("polywitness.tape.feed.time", SimpleNamespace(monotonic=lambda: now)),
            patch("polywitness.tape.feed.asyncio", SimpleNamespace(sleep=sleep)),
            patch("websockets.asyncio.client.connect", connect),
        ):
            for i in range(2):
                with self.assertRaises(asyncio.CancelledError):
                    await self.feed._run(Shard(i, {str(i)}))
        self.assertEqual(attempts, [0, spacing])

    async def test_overflow_requests_refresh(self):
        self.tape.cfg["frame_queue_cap"] = 1
        s = self.feed.add("1")
        s.session = "a"
        wire = Wire()
        await self.feed.sync(s, wire, True)
        gate = threading.Event()
        started = threading.Event()

        def block(t):
            started.set()
            gate.wait(3)

        self.tape.submit(block)
        await until(started.is_set)

        async def stream():
            for _ in range(4):
                yield json.dumps(snapshot())

        try:
            await self.feed._reader(s, stream())
            self.assertEqual(s.refresh, {"1"})
            await self.feed.sync(s, wire)
            self.assertEqual(
                [m["operation"] for m in wire.messages[1:]], ["unsubscribe", "subscribe"]
            )
        finally:
            gate.set()
        await until(lambda: not self.tape.backlogged())
        self.assertFalse(self.tape.books["1"].synced)
        self.assertEqual(self.tape.gaps[0]["dropped"], 3)

    async def test_overflow_during_subscribe(self):
        shard = self.feed.add("1")
        shard.session = "a"

        async def frame():
            yield json.dumps(snapshot())

        class Subscribing(Wire):
            async def send(inner, msg):
                await super().send(msg)
                await self.feed._reader(shard, frame())

        with patch.object(self.tape, "submit", return_value=False):
            await self.feed.sync(shard, Subscribing())
        self.assertEqual(shard.sent, {"1"})
        self.assertEqual(shard.refresh, {"1"})
