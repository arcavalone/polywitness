import asyncio
import threading
import unittest

from polywitness.config import load
from polywitness.http import RemoteError, Response
from polywitness.tape.discovery import Discovery
from polywitness.tape.restlane import LIMITS, Lane

from .helpers import Clock, until


class Remote:
    def __init__(self):
        self.calls = 0
        self.done = threading.Event()
        self.response = Response(200, b"[1]", {})

    def request(self, url, body):
        self.calls += 1
        self.done.wait(2)
        if isinstance(self.response, Exception):
            raise self.response
        return self.response


class Requests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.remote = Remote()
        self.addCleanup(self.remote.done.set)
        self.clock = Clock()
        self.lane = Lane(self.remote, self.clock)

    async def start_calls(self):
        tasks = [asyncio.create_task(self.lane.request("gamma", "query")) for i in range(5)]
        await until(lambda: self.remote.calls > 0)
        await asyncio.sleep(0.01)
        return tasks

    async def test_shared(self):
        tasks = await self.start_calls()
        self.remote.done.set()
        results = await asyncio.gather(*tasks, return_exceptions=True)
        self.assertEqual(self.remote.calls, 1)
        self.assertEqual(results, [[1]] * 5)
        await self.lane.request("gamma", "query")
        self.assertEqual(self.remote.calls, 2)

    async def test_error(self):
        self.remote.response = OSError("down")
        tasks = await self.start_calls()
        self.remote.done.set()
        values = await asyncio.gather(*tasks, return_exceptions=True)
        self.assertTrue(all(isinstance(e, OSError) for e in values))
        self.assertEqual(len(self.lane.active), 0)

    async def test_cancel(self):
        warnings = []
        asyncio.get_running_loop().set_exception_handler(
            lambda loop, context: warnings.append(context)
        )
        tasks = await self.start_calls()
        tasks[-1].cancel()
        await asyncio.sleep(0)
        self.assertFalse(tasks[0].done())
        tasks[0].cancel()
        values = await asyncio.gather(*tasks, return_exceptions=True)
        self.assertFalse(warnings)
        self.assertEqual([str(e) for e in values[1:-1]], ["leader_cancelled"] * 3)
        self.assertEqual(len(self.lane.active), 0)
        self.remote.done.set()
        self.assertEqual(await self.lane.request("gamma", "query"), [1])

    async def test_families(self):
        self.remote.done.set()
        for name, (_, cap) in LIMITS.items():
            for i in range(cap):
                await self.lane.request(name, "query")
            with self.assertRaisesRegex(RuntimeError, "over_budget"):
                await self.lane.request(name, "query")

    async def test_concurrent_backoff(self):
        for order in [(120, 1), (1, 120)]:
            gates = {n: threading.Event() for n in order}
            entered = {n: threading.Event() for n in order}

            def delayed(n, body):
                entered[n].set()
                gates[n].wait(2)
                return Response(429, b"limit", {"Retry-After": str(n)})

            self.remote.request = delayed
            lane = Lane(self.remote, Clock(10))
            with self.assertLogs("polywitness"):
                calls = {n: asyncio.create_task(lane.request("gamma", n)) for n in order}
                await until(lambda: all(event.is_set() for event in entered.values()))
                for n in order:
                    gates[n].set()
                    with self.assertRaises(RemoteError):
                        await calls[n]
            self.assertEqual(lane.until["gamma"], 130)

    async def test_real_backoff(self):
        self.remote.done.set()
        lane = Lane(self.remote)
        self.remote.response = Response(429, b"limit", {"Retry-After": "1"})
        with self.assertLogs("polywitness"), self.assertRaises(RemoteError):
            await lane.request("gamma", "query")
        self.remote.response = Response(200, b"[]", {})
        with self.assertRaisesRegex(RuntimeError, "backoff"):
            await lane.request("gamma", "query")
        await asyncio.sleep(1.05)
        self.assertEqual(await lane.request("gamma", "query"), [])

    async def test_retry(self):
        self.remote.done.set()
        self.remote.response = Response(429, b"limit", {"Retry-After": "15"})
        with self.assertLogs("polywitness"), self.assertRaises(RemoteError):
            await self.lane.request("book", "query")
        self.clock.step(10)
        self.remote.response = Response(200, b"[]", {})
        with self.assertRaisesRegex(RuntimeError, "backoff"):
            await self.lane.request("book", "query")


class Watch(unittest.IsolatedAsyncioTestCase):
    async def test_sources(self):
        cfg = load(
            overrides={
                "tape.discovery.top_n": 1,
                "tape.discovery.watch_slugs": ["demo-one"],
                "tape.discovery.watch_tokens": ["5"],
            }
        )["tape"]
        calls = []

        class Listing:
            async def request(self, family, url):
                calls.append(url)
                if len(calls) > 2:
                    return []
                return [
                    {"clobTokenIds": '["1","2"]' if "order=volume24hr" in url else ["3", "4"]}
                ]

        watch = Discovery(cfg, Listing(), idle=10)
        self.assertEqual(set(await watch.refresh(0)), set("12345"))
        self.assertIn("limit=1", calls[0])
        self.assertIn("slug=demo-one", calls[1])
        watch.touch("1", 9)
        self.assertEqual(set(await watch.refresh(10, ["5"])), {"1"})
        self.assertEqual(await watch.refresh(20), {})

    async def test_long_list(self):
        cfg = load(
            overrides={
                "tape.discovery.top_n": 0,
                "tape.discovery.watch_slugs": [f"demo-{i}" for i in range(7)],
            }
        )["tape"]
        remote = Remote()
        remote.response = Response(200, b"[]", {})
        remote.done.set()
        watch = Discovery(cfg, Lane(remote))
        try:
            await watch.refresh(0)
        except RuntimeError as error:
            self.fail(str(error))
        self.assertEqual(remote.calls, 7)

    async def test_expiry_and_cap(self):
        cfg = load(
            overrides={
                "tape.discovery.top_n": 0,
                "tape.discovery.watch_slugs": ["demo-first"],
                "tape.max_conns": 1,
                "tape.max_assets_per_conn": 2,
            }
        )["tape"]

        class Listing:
            async def request(self, *args):
                return [{"endDate": "1970-01-01T00:00:00Z", "clobTokenIds": ["1", "2", "3"]}]

        watch = Discovery(cfg, Listing())
        self.assertEqual(set(await watch.refresh(599)), {"2", "3"})
        self.assertEqual(await watch.refresh(600), {})
        self.assertEqual(await watch.refresh(601), {})
