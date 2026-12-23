"""FIFO serialization for feed frames, control operations and checkpoint fences."""

import json
import threading
import time
from collections import Counter, deque
from concurrent.futures import Future

from .book import Book, apply_event, events, serving_state
from .recorder import FORMAT_VERSION, HOUR
from .ring import Ring, unavailable


def milliseconds():
    return time.time_ns() // 1_000_000


RESOLUTION_RESERVE = 64
MAX_LEAD_MS = 5


def resolution_ids(message):
    primary = message.get("assets_ids", [])
    if not isinstance(primary, list):
        return None
    ids = primary or message.get("asset_ids", [])
    if isinstance(ids, list) and all(isinstance(asset, str) for asset in ids):
        return ids
    return None


def resolution_targets(raw):
    # Only inspect overflow candidates. An unclassified oversized message
    # cannot use the reserve and must fail closed if it was a resolution.
    if len(raw) > 65536:
        return None
    try:
        data = json.loads(raw)
    except ValueError, TypeError, RecursionError:
        return set()
    targets = set()
    for msg in data if isinstance(data, list) else [data]:
        if not isinstance(msg, dict) or msg.get("event_type") != "market_resolved":
            continue
        ids = resolution_ids(msg)
        if ids is None:
            continue
        targets.update(("asset", asset) for asset in ids)
        if isinstance(msg.get("market"), str) and msg["market"]:
            targets.add(("market", msg["market"]))
    return targets


class Tape:
    def __init__(self, settings, recorder=None, clock=milliseconds):
        self.cfg = settings
        self.recorder = recorder
        self.clock = clock
        self.ring = Ring(settings["ring_min"] * 60000, settings["ring_bytes"])
        self.books = {}
        self.sessions = {}
        self.retired = {}
        self.markets = {}
        self.trades = deque(maxlen=50000)
        self.counts = Counter()
        self.close_codes = Counter()
        self.gaps = deque(maxlen=4096)
        self.lock = threading.RLock()
        self.wake = threading.Condition()
        self.queue = deque()
        self.queued_frames = 0
        self.losses = {}
        self.received = self.applied = 0
        self.closed_through = -1
        self.busy = False
        self.high_water = 0
        self.thread = None

    def start(self):
        self.thread = threading.Thread(target=self._worker, daemon=True)
        self.thread.start()

    def stop(self):
        if self.thread:
            self.submit(None).result(5)
            self.thread.join(5)

    def submit(self, action, *args):
        future = None if action == self.frame else Future()
        with self.wake:
            self.received = max(self.clock(), self.received, self.closed_through + 1)
            if action == self.frame:
                cap = self.cfg["frame_queue_cap"]
                full = self.queued_frames >= cap
                targets = resolution_targets(args[2]) if full else None
                if full and (not targets or self.queued_frames >= cap + RESOLUTION_RESERVE):
                    key = args[:2]
                    loss = self.losses.setdefault(
                        key, dict(start=self.received, dropped=0, targets=set())
                    )
                    # Bound target bookkeeping even for a flood of distinct IDs.
                    if loss["targets"] is not None:
                        if targets is None or any(len(value) > 256 for _, value in targets):
                            loss["targets"] = None
                        else:
                            loss["targets"].update(targets)
                            if len(loss["targets"]) > 256:
                                loss["targets"] = None
                    loss.update(end=self.received, dropped=loss["dropped"] + 1)
                    if loss["dropped"] == 1:
                        # Journal an open interval immediately. Only the worker
                        # knows when it closes and how many frames were lost.
                        self.write(
                            self.received,
                            "gap",
                            slot=key[0],
                            session=key[1],
                            start=self.received,
                            reason="reader_overflow",
                            dropped=1,
                            open=True,
                        )
                    return False
                self.queued_frames += 1
            if self.losses:
                self._flush_losses()
            self.queue.append((self.received, action, args, future))
            self.high_water = max(self.high_water, len(self.queue))
            self.wake.notify()
        return future

    def _flush_losses(self):
        # Under wake, fence losses before the next accepted frame or control.
        for key, loss in sorted(self.losses.items(), key=lambda item: item[1]["end"]):
            args = (*key, loss["start"], loss["dropped"], loss["targets"])
            self.queue.append((loss["end"], self._overflow, args, None))
        self.losses.clear()

    def _overflow(self, t, slot, session, start, dropped, targets):
        self.counts["dropped_frames"] += dropped
        if self.sessions.get(slot) != session:
            return
        gap = self.write(
            t,
            "gap",
            slot=slot,
            session=session,
            start=start,
            reason="reader_overflow",
            dropped=dropped,
        )
        self.gaps.append(gap)
        for asset, book in self.books.items():
            if targets is None:
                affected = book.session == session
            else:
                affected = ("asset", asset) in targets or (
                    "market",
                    book.meta.get("market"),
                ) in targets
            if affected and not book.resolved:
                self.move(t, asset, {"kind": "resolution_unknown"})
            if book.session == session:
                self.ring.status[asset].down_since(start, t)
                self.resync(t, asset, session)

    def _worker(self):
        while True:
            with self.wake:
                self.wake.wait_for(lambda: bool(self.queue))
                t, action, args, future = self.queue.popleft()
                if action == self.frame:
                    self.queued_frames -= 1
                if not self.queue and self.losses:
                    self._flush_losses()
                self.busy = True
            try:
                with self.lock:
                    self.applied = t
                    answer = action(t, *args) if action else None
            except Exception as exc:
                self.counts["worker_errors"] += 1
                if future and not future.cancelled():
                    future.set_exception(exc)
            else:
                if future and not future.cancelled():
                    future.set_result(answer)
            finally:
                with self.wake:
                    self.busy = False
            if not action:
                return

    def write(self, t, kind, **data):
        row = {"v": FORMAT_VERSION, "t": t, "type": kind, **data}
        if kind in ("event", "checkpoint"):
            self.ring.add(row)
        if self.recorder is not None:
            self.recorder.put(row)
        return row

    def checkpoint(self, t, assets=None):
        for asset in self.books if assets is None else assets:
            if asset in self.retired:
                continue
            book = self.books[asset]
            self.write(
                t, "checkpoint", asset=asset, book=book.snapshot(), state=serving_state(book, t)
            )

    def track(self, t, asset, meta=None):
        if asset in self.retired:
            self.retired.pop(asset)
            self.checkpoint(t, [asset])
        if asset not in self.books:
            self.books[asset] = Book(asset, self.cfg["bba_grace_ms"])
            self.checkpoint(t, [asset])
        if meta:
            self.move(t, asset, {"kind": "metadata", "meta": meta})
            if meta.get("market"):
                self.markets[meta["market"]] = meta

    def move(self, t, asset, event):
        book = self.books[asset]
        if event["kind"] == "retire":
            self.retired[asset] = t
        # At expiry a fresh calculation already says dirty. Compare with
        # the state last announced to live history before this transition.
        history = self.ring.status[asset]
        before = history.changes[-1][1] if history.changes else serving_state(book, t)
        result = apply_event(book, event, t)
        if event["kind"] == "timer" and not result:
            return
        if result:
            self.counts[result] += 1
        state = serving_state(book, t)
        history.note(t, state)
        self.write(
            t,
            "event",
            asset=asset,
            event=event,
            session=book.session,
            bba=result,
            state=state,
            previous=before,
        )
        if event["kind"] == "last_trade_price":
            self.trades.append({**event, "t": t})

    def up(self, t, slot, session, assets):
        self.sessions[slot] = session
        self.write(t, "online", slot=slot, session=session)
        self.subscribe(t, slot, session, assets)

    def subscribe(self, t, slot, session, assets):
        if self.sessions.get(slot) != session:
            return
        for asset in assets:
            self.track(t, asset)
            self.move(t, asset, {"kind": "up", "session": session})

    def resync(self, t, asset, session):
        if asset in self.books and self.books[asset].session == session:
            self.move(t, asset, {"kind": "resync"})

    def down(self, t, slot, session, code=0, reason="disconnect", since=None):
        if self.sessions.get(slot) != session:
            return
        del self.sessions[slot]
        start = t if since is None else min(since, t)
        gap = self.write(
            t,
            "gap",
            slot=slot,
            session=session,
            close_code=int(code or 0),
            reason=reason,
            start=start,
        )
        self.gaps.append(gap)
        self.close_codes[str(code or 0)] += 1
        for asset, book in self.books.items():
            if book.session == session:
                self.ring.status[asset].down_since(start, t)
                self.move(t, asset, {"kind": "down"})

    def frame(self, t, slot, session, raw):
        if self.sessions.get(slot) != session:
            return
        try:
            data = json.loads(raw)
        except ValueError, TypeError:
            self.counts["bad_msg"] += 1
            return
        messages = data if isinstance(data, list) else [data]
        for message in messages:
            for event in events(message):
                kind = event["kind"]
                if kind == "new_market":
                    self.markets[str(event.get("market"))] = event
                elif kind == "market_resolved":
                    ids = resolution_ids(event)
                    if ids is None:
                        self.counts["unknown"] += 1
                        continue
                    for asset, book in self.books.items():
                        if asset in ids or (
                            event.get("market") and event["market"] == book.meta.get("market")
                        ):
                            self.move(t, asset, event)
                elif kind == "unknown":
                    self.counts["unknown"] += 1
                else:
                    asset = str(event.get("asset_id"))
                    if asset in self.books and self.books[asset].session == session:
                        self.move(t, asset, event)
                    else:
                        self.counts["ignored"] += 1
        self.counts["frames"] += 1

    def tick(self, t):
        for asset, book in self.books.items():
            if book.suspect:
                self.move(t, asset, {"kind": "timer"})
            self.ring.status[asset].note(t, serving_state(book, t))
        self.ring.prune(t)
        for asset, when in list(self.retired.items()):
            if t - when > self.ring.window:
                book = self.books.pop(asset)
                self.retired.pop(asset)
                self.ring.status.pop(asset, None)
                market = book.meta.get("market")
                if not any(other.meta.get("market") == market for other in self.books.values()):
                    self.markets.pop(market, None)
        self.write(t, "watermark")

    def backlogged(self):
        # Callers hold the state lock. The worker releases wake before taking it.
        with self.wake:
            return bool(self.queue or self.busy)

    def query_time(self, t=None):
        # Sample before checking the queue. While holding the state lock,
        # close the queried millisecond atomically with respect to submit().
        wall = self.clock()
        now = max(wall, self.applied)
        with self.wake:
            if self.backlogged():
                return None
            fence = now if t is None else t
            if self.closed_through < fence <= now:
                # A successful answer reserves fence + 1 for the next arrival.
                # Leave the fence untouched until that stamp fits in this hour.
                if fence + 1 > wall + MAX_LEAD_MS or (fence + 1) // HOUR > wall // HOUR:
                    return None
                self.closed_through = fence
            return now

    def at(self, asset, t, levels=None):
        with self.lock:
            now = self.query_time(t)
            if now is None:
                return unavailable(t, "reader_backlog")
            if t > now:
                return unavailable(t, "future")
            if t < now - self.ring.window:
                return unavailable(t, "aged_out")
            return self.ring.at(asset, t, levels)

    def health(self):
        return dict(
            assets=len(self.books) - len(self.retired),
            sessions=len(self.sessions),
            counts=dict(self.counts),
            close_codes=dict(self.close_codes),
            backlog=len(self.queue),
            high_water=self.high_water,
            ring_bytes=self.ring.bytes,
        )
