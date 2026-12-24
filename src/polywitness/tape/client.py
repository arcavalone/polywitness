import threading
from collections import defaultdict, deque
from concurrent.futures import Future
from contextvars import Context
from urllib.parse import urlencode, urlsplit

from ..http import Urllib, time_left
from .api import ROUTES, depth_limit
from .recorder import DECODE_ERRORS, InvalidRecording, decode_reason, stamp, transient_read
from .ring import unavailable


class Client:
    def __init__(self, url, transport=None):
        parts = urlsplit(url)
        if (
            parts.scheme != "http"
            or parts.hostname not in ("localhost", "127.0.0.1", "::1", "tape")
            or parts.path not in ("", "/")
            or parts.query
            or parts.fragment
            or parts.username is not None
        ):
            raise ValueError("expected local tape URL")
        self.url = url.rstrip("/")
        self.transport = transport or Urllib()

    def get(self, route, params=None, *, on_response=None):
        if route not in ROUTES:
            raise ValueError("unknown tape route")
        response = self.transport.request(
            self.url + "/" + route + "?" + urlencode(params or {}), timeout=time_left(3)
        )
        if on_response is not None:
            on_response()
        return response.json()


STATE_LIMIT = 4096
TRADE_LIMIT = 50000


class Recording:
    """Immutable local source with a lazy per-recording catalogue."""

    def __init__(self, root, *, index=None, index_mode="auto"):
        from .replay import Replay

        self.root = root
        self.replay = Replay(root, index=index, index_mode=index_mode)
        self.start = None
        self.end = None
        self.lock = threading.Lock()
        self.loading = None
        self.assets = {}
        self.resolved = set()
        self.states = {}
        self.trades = []
        self.truncated = False

    def index(self):
        from .recorder import read, segments

        # Build privately so readers cannot observe a partial index.
        assets, resolved, unknown = {}, set(), set()
        states = defaultdict(lambda: deque(maxlen=STATE_LIMIT))
        trades = deque(maxlen=TRADE_LIMIT)
        truncated = False
        start = end = None
        for path in segments(self.root):
            source = (path, stamp(path))
            try:
                for i, row in enumerate(read(path)):
                    if i % 1024 == 0:
                        time_left()
                    end = row["t"]
                    if start is None:
                        start = end
                    asset = row.get("asset")
                    if row["type"] == "checkpoint":
                        assets[asset] = row["book"]["meta"]
                        if row["book"].get("resolution_unknown"):
                            unknown.add(asset)
                        if row["book"].get("resolved"):
                            resolved.add(asset)
                    if row["type"] == "event":
                        event = row["event"]
                        if event["kind"] == "metadata":
                            assets[asset] = event["meta"]
                        if event["kind"] == "market_resolved":
                            resolved.add(asset)
                        if event["kind"] == "resolution_unknown":
                            unknown.add(asset)
                        if event["kind"] == "last_trade_price":
                            truncated |= len(trades) == trades.maxlen
                            trades.append({**event, "t": end})
                        if row.get("state") != row.get("previous"):
                            changes = states[asset]
                            truncated |= len(changes) == changes.maxlen
                            changes.append((end, row["state"]))
            except DECODE_ERRORS as exc:
                if transient_read(exc):
                    if type(exc) is OSError and exc.errno is None:
                        # Unclassified stream failures get the same structured
                        # response, without poisoning the identity cache.
                        raise InvalidRecording() from exc
                    raise
                raise InvalidRecording(source, decode_reason(exc)) from exc
        if end is None:
            raise ValueError("empty recording")
        self.assets, self.resolved, self.states, self.trades = assets, resolved, states, trades
        self.truncated = truncated
        self.unknown = unknown - resolved
        self.start = start
        self.end = end

    def _failed(self, ready, exc):
        with self.lock:
            self.loading = None
        ready.set_exception(exc)

    def _build(self, ready):
        try:
            self.index()
        except InvalidRecording as exc:
            if exc.source is None:
                self._failed(ready, exc)
            else:
                ready.set_result((*exc.source, decode_reason(exc)))
        except Exception as exc:
            self._failed(ready, exc)
        else:
            ready.set_result(None)

    def ensure_index(self):
        # A recording is immutable. Share a single scan across callers, even
        # when the first caller's deadline expires before publication.
        with self.lock:
            ready = self.loading
            # A completed failure retains only the original file identity.
            failed = ready.result() if ready is not None and ready.done() else None
            if failed is not None:
                path, previous, _ = failed
                try:
                    if stamp(path) != previous:
                        ready = None
                except OSError:
                    ready = None
            leader = ready is None
            if leader:
                self.loading = ready = Future()
        if leader:
            # Waiters can observe their own deadline during thread startup.
            try:
                worker = threading.Thread(
                    target=Context().run, args=(self._build, ready), daemon=True
                )
                worker.start()
            except Exception as exc:
                self._failed(ready, exc)
        failed = ready.result(timeout=time_left())
        if failed is not None:
            raise InvalidRecording(reason=failed[2])

    def get(self, route, params=None):
        params = params or {}
        asset = params.get("asset", "")
        levels = depth_limit(params)
        if route == "book_at":
            return self.replay.at(asset, int(params["t"]), levels)
        self.ensure_index()
        if route == "health":
            return dict(
                source="recording",
                first_ms=self.start,
                last_ms=self.end,
                assets=len(self.assets),
                catalogue_truncated=self.truncated,
                **self.replay.health(),
            )
        if route == "markets":
            return {"assets": self.assets}
        if route == "book":
            return self.replay.at(asset, self.end, levels)
        if route == "resolved":
            if self.unknown:
                return unavailable(self.end, "resolution_unknown")
            return sorted(self.resolved)
        if route == "trades":
            return [r for r in self.trades if not asset or r["asset_id"] == asset]
        if route == "states":
            return {a: list(log) for a, log in self.states.items()}
        raise ValueError("unknown route")


def source(url, recording, *, index=None, index_mode="auto"):
    if url:
        return Client(url)
    if recording:
        return Recording(recording, index=index, index_mode=index_mode)
    return None
