"""Gamma listings and explicit watches with bounded idle retention."""

import asyncio
import json
from collections import OrderedDict
from datetime import datetime
from urllib.parse import urlencode

GAMMA = "https://gamma-api.polymarket.com/markets"


def unpack(value):
    if isinstance(value, str):
        value = json.loads(value)
    return value or []


def ended(info, now):
    end = info.get("endDate")
    if end:
        try:
            return datetime.fromisoformat(end).timestamp() + 600 <= now
        except ValueError:
            pass
    return False


class Discovery:
    def __init__(self, cfg, lane, idle=1800):
        self.options = cfg["discovery"]
        self.cap = cfg["max_assets_per_conn"] * cfg["max_conns"]
        self.idle = idle
        self.lane = lane
        self.live = OrderedDict()
        self.retired = set()

    def touch(self, asset, now):
        if asset in self.live:
            self.live[asset] = (now, self.live[asset][1])
            self.live.move_to_end(asset)

    async def refresh(self, now, resolved=()):
        self.retired.update(resolved)
        queries = []
        n = self.options["top_n"]
        if n:
            queries.append(
                dict(
                    active="true",
                    closed="false",
                    order="volume24hr",
                    ascending="false",
                    limit=n,
                )
            )
        queries.extend({"slug": s} for s in self.options["watch_slugs"])
        wanted = {}
        for i, params in enumerate(queries):
            # Pace long watchlists after the initial burst, without bypassing the lane.
            if i >= 5:
                await asyncio.sleep(0.21)
            rows = await self.lane.request("gamma", GAMMA + "?" + urlencode(params))
            for row in reversed(rows):
                info = {
                    "market": row.get("conditionId"),
                    "slug": row.get("slug"),
                    "title": row.get("question"),
                    "endDate": row.get("endDate"),
                }
                for token in unpack(row.get("clobTokenIds")):
                    asset = str(token)
                    if row.get("resolved") or ended(info, now):
                        self.retired.add(asset)
                    else:
                        wanted[asset] = info
        for asset in self.options["watch_tokens"]:
            wanted.setdefault(asset, self.live.get(asset, (0, {}))[1])
        for asset, meta in wanted.items():
            self.live[asset] = (now, meta)
            self.live.move_to_end(asset)
        for asset, (last, meta) in list(self.live.items()):
            if asset in self.retired or ended(meta, now) or now - last >= self.idle:
                del self.live[asset]
        while len(self.live) > self.cap:
            self.live.popitem(last=False)
        return {a: meta for a, (_, meta) in self.live.items()}
