"""One reader per shard. Only the ordered state worker decodes data frames."""

import asyncio
import json
import logging
import random
import time
import uuid
from collections import deque
from dataclasses import dataclass, field

from ..http import AGENT, guard

ENDPOINT = "wss://ws-subscriptions-clob.polymarket.com/ws/market"


@dataclass
class Shard:
    index: int
    wanted: set = field(default_factory=set)
    sent: set = field(default_factory=set)
    refresh: set = field(default_factory=set)
    task: asyncio.Task | None = None
    session: str | None = None
    pong: float = 0
    last: float = 0
    last_ms: int = 0


class Feed:
    def __init__(self, tape, url=ENDPOINT, ping=10, stale=20, backoff=0.25):
        self.tape = tape
        self.url = url
        self.ping = ping
        self.stale = stale
        self.backoff = backoff
        self.shards = []
        self.connect_lock = asyncio.Lock()
        self.next_start = 0
        self.recent = deque()
        self.last_refresh = {}
        self.stop = False

    def add(self, asset):
        for s in self.shards:
            if asset in s.wanted:
                return s
        shard = next((s for s in self.shards if asset in s.sent), None)
        if shard:
            shard.refresh.add(asset)
        else:
            limit = self.tape.cfg["max_assets_per_conn"]
            shard = next((s for s in self.shards if len(s.wanted | s.sent) < limit), None)
        if not shard:
            if len(self.shards) >= self.tape.cfg["max_conns"]:
                raise ValueError("shard capacity")
            shard = Shard(len(self.shards))
            self.shards.append(shard)
        shard.wanted.add(asset)
        return shard

    def drop(self, asset):
        for s in self.shards:
            if asset in s.wanted:
                s.wanted.remove(asset)
                s.refresh.discard(asset)
                self.tape.submit(self.tape.move, asset, {"kind": "retire"})

    def start(self):
        for shard in self.shards:
            if not shard.task or shard.task.done():
                shard.task = asyncio.create_task(self._run(shard))

    async def close(self):
        self.stop = True
        tasks = [s.task for s in self.shards if s.task]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    def budget(self, asset, now):
        while self.recent and self.recent[0] <= now - 1:
            self.recent.popleft()
        if len(self.recent) >= 2 or now - self.last_refresh.get(asset, -100) < 30:
            return False
        self.recent.append(now)
        self.last_refresh[asset] = now
        return True

    async def _reader(self, s, ws):
        async for raw in ws:
            s.last = time.monotonic()
            s.last_ms = self.tape.clock()
            if raw == "PONG":
                s.pong = s.last
            elif self.tape.submit(self.tape.frame, s.index, s.session, raw) is False:
                # A dropped frame can contain updates for any asset on the shard.
                # A snapshot can arrive before subscribe() finishes its send.
                s.refresh.update(s.wanted)

    async def sync(self, s, ws, initial=False):
        session = s.session
        gone = s.sent - s.wanted
        for asset in sorted(s.sent & s.refresh):
            if self.budget(asset, time.monotonic()):
                gone.add(asset)
                s.refresh.discard(asset)
                self.tape.submit(self.tape.resync, asset, session)
        if gone:
            await ws.send(json.dumps(dict(operation="unsubscribe", assets_ids=sorted(gone))))
            if s.session != session or ws.close_code is not None:
                return
            s.sent -= gone
            s.refresh.difference_update(gone)
        new = s.wanted - s.sent
        if new:
            message = (
                dict(type="market", custom_feature_enabled=True)
                if initial
                else dict(operation="subscribe")
            )
            await ws.send(json.dumps(dict(assets_ids=sorted(new), **message)))
            if s.session != session or ws.close_code is not None:
                return
            s.sent.update(new)
            self.tape.submit(
                self.tape.up if initial else self.tape.subscribe,
                s.index,
                session,
                new & s.wanted,
            )

    def heartbeat(self, s, now):
        return now - s.pong > self.stale or now - s.last > 30

    async def _session(self, s, ws):
        s.pong = s.last = time.monotonic()
        s.last_ms = self.tape.clock()
        await self.sync(s, ws, True)
        reader = asyncio.create_task(self._reader(s, ws))
        last_ping = s.last
        try:
            while not reader.done() and s.wanted:
                now = time.monotonic()
                if self.heartbeat(s, now):
                    return "stale_pong"
                if now - last_ping >= self.ping:
                    await ws.send("PING")
                    last_ping = now
                await self.sync(s, ws)
                await asyncio.wait({reader}, timeout=min(0.1, self.ping / 3))
            if reader.done():
                await reader
            return "disconnect"
        finally:
            reader.cancel()
            await asyncio.gather(reader, return_exceptions=True)

    async def _run(self, s):
        from websockets.asyncio.client import connect

        guard(self.url)
        delay = self.backoff
        while s.wanted and not self.stop:
            async with self.connect_lock:
                await asyncio.sleep(max(0, self.next_start - time.monotonic()))
                self.next_start = time.monotonic() + self.tape.cfg["new_conn_spacing_s"]
            started = time.monotonic()
            s.session = uuid.uuid4().hex
            ws = None
            reason = "disconnect"
            try:
                async with connect(
                    self.url,
                    ping_interval=None,
                    proxy=None,
                    max_queue=self.tape.cfg["ws_max_queue"],
                    user_agent_header=AGENT,
                    close_timeout=2,
                ) as ws:
                    reason = await self._session(s, ws)
            except Exception as exc:
                logging.getLogger("polywitness").info("stream closed %s", type(exc).__name__)
            finally:
                if ws is not None:
                    since = s.last_ms if reason == "stale_pong" else None
                    # This FIFO barrier cannot overtake frames already handed off.
                    await asyncio.wrap_future(
                        self.tape.submit(
                            self.tape.down,
                            s.index,
                            s.session,
                            ws.close_code or 0,
                            reason,
                            since,
                        )
                    )
                s.sent.clear()
                s.refresh.clear()
                s.session = None
            if time.monotonic() - started > 60:
                delay = self.backoff
            await asyncio.sleep(random.uniform(0.8, 1.2) * delay)
            delay = min(30, delay * 2)
