import asyncio
import time


class Clock:
    def __init__(self, t=1000):
        self.t = t

    def __call__(self):
        return self.t

    def step(self, n):
        self.t += n
        return self.t


class Capture(list):
    def put(self, row):
        self.append(row)


def snapshot(asset="1", **fields):
    return dict(
        {
            "event_type": "book",
            "asset_id": asset,
            "bids": [[0.4, 5]],
            "asks": [[0.6, 3]],
            "timestamp": 7000,
            "hash": "demo",
        },
        **fields,
    )


def change(asset="1", **fields):
    return {
        "event_type": "price_change",
        "price_changes": [
            {"asset_id": asset, "price": 0.45, "size": 2, "side": "BUY", **fields}
        ],
    }


async def until(condition, timeout=3):
    end = time.monotonic() + timeout
    while not condition():
        if time.monotonic() > end:
            raise AssertionError("condition did not become true")
        await asyncio.sleep(0.005)
