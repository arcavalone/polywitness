"""Per-family budgets. Only simultaneous requests share an answer."""

import asyncio
import json
import logging
import threading
import time
from collections import defaultdict

from ..http import TokenBucket, Urllib, parse_retry_after

LIMITS = {"books": (2, 2), "book": (1, 1), "gamma": (5, 5), "data": (6 / 3600, 6)}


class Lane:
    def __init__(self, transport=None, clock=time.monotonic):
        self.transport = transport or Urllib()
        self.clock = clock
        self.buckets = {
            name: TokenBucket(rate, cap, clock) for name, (rate, cap) in LIMITS.items()
        }
        self.active = {}
        self.backoff_lock = threading.Lock()
        self.until = defaultdict(float)
        self.failures = defaultdict(int)

    async def request(self, family, url, body=None):
        payload = None if body is None else json.dumps(body, sort_keys=True).encode()
        key = (family, url, payload)
        if key in self.active:
            shared = self.active[key]
            await asyncio.wait({shared})
            return shared.result()
        future = asyncio.get_running_loop().create_future()
        self.active[key] = future
        try:
            with self.backoff_lock:
                if self.clock() < self.until[family]:
                    raise RuntimeError("backoff")
            if self.buckets[family].take():
                raise RuntimeError("over_budget")
            result = await asyncio.to_thread(self._fetch, family, url, payload)
            future.set_result(result)
            return result
        except (Exception, asyncio.CancelledError) as exc:
            future.set_exception(
                RuntimeError("leader_cancelled")
                if isinstance(exc, asyncio.CancelledError)
                else exc
            )
            future.exception()
            raise
        finally:
            if self.active.get(key) is future:
                del self.active[key]

    def _fetch(self, family, url, payload):
        reply = self.transport.request(url, payload)
        failed = reply.status == 429 or reply.status >= 500
        retry = parse_retry_after(reply.headers, reply.body) if failed else None
        with self.backoff_lock:
            if failed:
                self.failures[family] += 1
                delay = retry or 2 ** min(self.failures[family], 9)
                self.until[family] = max(self.until[family], self.clock() + delay)
            else:
                self.failures[family] = 0
        if failed:
            logging.getLogger("polywitness").warning(
                json.dumps(dict(family=family, status=reply.status, retry_s=delay))
            )
        return reply.json()
