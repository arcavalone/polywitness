"""Durable local settings and a single, bounded polling worker per workspace."""

import json
import re
import sqlite3
import threading
import time
import uuid
from contextlib import contextmanager
from copy import deepcopy
from pathlib import Path

from . import notebook
from .monitor import (
    FRESH_MS,
    PERIODS,
    Limited,
    public_read,
    publication_gap,
    transition,
    unique,
    validate,
)

PACE_MS = 2000
LIMIT = 100


class Conflict(Exception):
    pass


def default_state(demo):
    return dict(
        version=1,
        demo=demo,
        space=uuid.uuid4().hex,
        revision=0,
        rules=[],
        minutes=5,
        alerts=[],
        nextAlert=1,
        latest={},
        cooldown=0,
        lastRead=0,
        issue=None,
        steps=0,
        workspace=None,
    )


def now_ms():
    return time.time_ns() // 1_000_000


def recover(text, demo):
    """Check the complete saved record before making any of it available."""

    def check(ok):
        if not ok:
            raise ValueError

    def timestamp(n):
        return type(n) is int and 0 <= n <= 8640000000000000

    def amount(n):
        return type(n) is int and abs(n) <= 10**14

    def met(rule, n):
        return (
            n >= rule["threshold"] if rule["direction"] == "above" else n <= rule["threshold"]
        )

    try:
        check(type(text) is str and len(text) <= 4000000)
        data = json.loads(text, object_pairs_hook=unique)
        check(type(data) is dict and data.keys() == default_state(demo).keys())
        check(type(data["version"]) is int and data["version"] == 1 and data["demo"] is demo)
        check(re.fullmatch("[0-9a-f]{32}", data["space"]))
        check(data["issue"] in (None, "provider", "storage"))
        check(
            all(
                timestamp(data[k])
                for k in ("steps", "lastRead", "cooldown", "revision", "nextAlert")
            )
        )
        check(data["nextAlert"] > 0)
        check(type(data["minutes"]) is int and data["minutes"] in PERIODS)
        check(type(data["rules"]) is list)
        if data["rules"]:
            validate(data["rules"], data["minutes"], demo)
        rules = {r["key"]: r for r in data["rules"]}
        check(type(data["latest"]) is dict and data["latest"].keys() <= rules.keys())
        for key, item in data["latest"].items():
            check(type(item) is dict and timestamp(item["checked"]))
            if item["state"] == "ready":
                check(item.keys() == {"state", "checked", "asOf", "value", "met"})
                check(
                    timestamp(item["asOf"]) and 0 <= item["checked"] - item["asOf"] <= FRESH_MS
                )
                check(amount(item["value"]) and item["met"] is met(rules[key], item["value"]))
            else:
                check(item.keys() == {"state", "checked", "through"})
                check(item["state"] in ("unavailable", "conflict", "stale"))
                check(item["through"] is None or timestamp(item["through"]))
        notices = data["alerts"]
        check(type(notices) is list and len(notices) <= LIMIT)
        for i, n in enumerate(notices, 1):
            check(
                type(n) is dict
                and n.keys()
                == {
                    "id",
                    "key",
                    "threshold",
                    "direction",
                    "read",
                    "value",
                    "previous",
                    "asOf",
                    "previousAt",
                    "received",
                }
            )
            check(
                type(n["read"]) is bool
                and timestamp(n["id"])
                and n["id"] == data["nextAlert"] - i > 0
            )
            validate(
                [{k: n[k] for k in ("key", "direction", "threshold")}], data["minutes"], demo
            )
            check(all(timestamp(n[k]) for k in ("received", "asOf", "previousAt")))
            check(0 <= n["received"] - n["asOf"] <= FRESH_MS)
            # Older alerts survive changes to the watch interval.
            check(0 < n["asOf"] - n["previousAt"] <= publication_gap(max(PERIODS)))
            check(amount(n["value"]) and amount(n["previous"]))
            check(met(n, n["value"]) and not met(n, n["previous"]))
        notebook.validate_store(data["workspace"], demo)
        return data
    except ValueError, TypeError, KeyError, RecursionError, OverflowError:
        raise ValueError("Damaged or incompatible workspace. Keep the original file.") from None


class Desk:
    def __init__(self, directory, demo, client=None, *, clock=now_ms, allow_public=False):
        self.demo = demo
        self.permitted = demo or allow_public
        self.clock = clock
        self.client = client
        self.lock = threading.RLock()
        self.closed = threading.Event()
        self.active = False
        self.failed = False
        self.busy = False
        self.due = {}
        self.instance = uuid.uuid4().hex
        # A writer transaction on a dedicated lease database is released by the
        # OS even after an interrupted exit. The state database commits separately.
        space = Path(directory) / ("sample" if demo else "public")
        space.mkdir(parents=True, exist_ok=True)
        self.lease = sqlite3.connect(
            space / "lease.sqlite", timeout=0, autocommit=True, check_same_thread=False
        )
        self.db = None
        try:
            self.lease.execute("begin immediate")
            self.db = sqlite3.connect(
                space / "research.sqlite", timeout=1, autocommit=True, check_same_thread=False
            )
            self.db.execute("pragma trusted_schema=off")
            if self.db.execute("pragma secure_delete=on").fetchone() != (1,):
                raise sqlite3.DatabaseError(
                    "This SQLite build cannot clear discarded workspace pages."
                )
            self.db.execute("pragma synchronous=full")
            self.db.execute(
                "create table if not exists state(id integer primary key check(id=1),data text not null)"
            )
            row = self.db.execute("select data from state where id=1").fetchone()
            if row is None:
                self.commit(default_state(demo))
            else:
                self.state = recover(row[0], demo)
        except BaseException:
            self.close()
            raise

    def close(self):
        self.closed.set()
        with self.lock:
            self.active = False
            if self.db is not None:
                self.db.close()
                self.db = None
            self.lease.close()

    def commit(self, data):
        if self.closed.is_set():
            raise Conflict
        payload = json.dumps(data, separators=(",", ":"), allow_nan=False)
        self.db.execute(
            "insert into state values(1,?) on conflict(id) do update set data=excluded.data",
            (payload,),
        )
        self.state = data

    def status(self):
        with self.lock:
            data = self.state
            return dict(
                instance=self.instance,
                active=self.active,
                busy=self.busy,
                permitted=self.permitted and not self.failed,
                nextDue=max(
                    min(self.due.values()),
                    data["cooldown"],
                    data["lastRead"] + (0 if self.demo else PACE_MS),
                )
                if self.active
                else None,
                **{
                    k: deepcopy(data[k])
                    for k in (
                        "space",
                        "demo",
                        "revision",
                        "rules",
                        "minutes",
                        "alerts",
                        "latest",
                        "issue",
                        "cooldown",
                    )
                },
            )

    def exchange(self, req):
        """Separate document revision. A transfer can never arm, pause or edit a watch."""
        state = self.state
        if (
            req.get("space") != state["space"]
            or req.get("instance") != self.instance
            or req.get("demo") is not self.demo
            or self.closed.is_set()
        ):
            raise Conflict
        store = state["workspace"] or notebook.initial()
        if req["action"] == "pull":
            if req.keys() != {"action", "space", "instance", "demo"}:
                raise ValueError("Unexpected fields.")
        else:
            if (
                self.failed
                or type(req.get("base")) is not int
                or req["base"] != store["generation"]
            ):
                raise Conflict
            updated = notebook.change(store, req, self.demo)
            if updated is not store:
                self.commit(dict(state, workspace=updated))
                store = updated
        return dict(
            instance=self.instance, space=state["space"], demo=self.demo, **deepcopy(store)
        )

    def apply(self, req):
        if not isinstance(req, dict):
            raise ValueError("Invalid request.")
        if req == {"action": "status"}:
            return self.status()
        with self.lock:
            if req.get("action") in ("pull", "publish", "restore", "erase"):
                return self.exchange(req)
            s = self.state
            if (
                req.get("instance") != self.instance
                or type(req.get("revision")) is not int
                or req["revision"] != s["revision"]
                or self.closed.is_set()
            ):
                raise Conflict
            action = req.get("action")
            fields = set(req) - {"action", "revision", "instance"}
            now = self.clock()
            data = deepcopy(s)
            if action == "arm" and fields == {"rules", "minutes"}:
                if (
                    not self.permitted
                    or self.failed
                    or self.active
                    or self.busy
                    or now < s["cooldown"]
                ):
                    raise Conflict
                validate(req["rules"], req["minutes"], self.demo)
                data.update(
                    rules=deepcopy(req["rules"]),
                    minutes=req["minutes"],
                    latest={},
                    steps=0,
                    issue=None,
                )
            elif action == "pause" and not fields:
                self.active = False
            elif action == "sample" and self.demo and not fields:
                if not self.active or self.busy:
                    raise Conflict
                self.demo_step(now)
                return self.status()
            elif action == "clear" and not fields:
                if self.active or self.busy:
                    raise Conflict
                data.update(rules=[], latest={}, alerts=[], steps=0, issue=None)
            elif action == "read" and fields == {"through"} and type(req["through"]) is int:
                if not 0 < req["through"] < s["nextAlert"]:
                    raise ValueError("Unknown alert.")
                for a in data["alerts"]:
                    if a["id"] <= req["through"]:
                        a["read"] = True
                self.commit(data)
                return self.status()
            else:
                raise ValueError("Unknown workspace action.")
            data["revision"] += 1
            self.commit(data)
            if action == "arm":
                self.due = {row["key"]: now for row in data["rules"]}
                self.active = True
                if self.demo:
                    self.demo_step(now)
            return self.status()

    def demo_step(self, now):
        if not self.demo:
            raise Conflict
        self.due = dict.fromkeys(self.due, now)
        for _ in self.due:
            self.poll()

    def poll(self):
        """Reserve at most one due observation. Recheck ownership after the read."""
        with self.lock:
            s = self.state
            now = self.clock()
            if (
                self.closed.is_set()
                or not self.active
                or self.busy
                or now < s["cooldown"]
                or (not self.demo and now - s["lastRead"] < PACE_MS)
            ):
                return False
            key = min(self.due, key=self.due.get)
            if self.due[key] > now:
                return False
            rule = next(r for r in s["rules"] if r["key"] == key)
            rev = s["revision"]
            self.due[key] = now + s["minutes"] * 60000
            self.commit(dict(s, lastRead=now))
            self.busy = True
        try:
            blocked = 0
            try:
                if self.demo:
                    i = s["steps"] // len(s["rules"])
                    sample = (
                        (16400, 20600, 15200) if key == "Sample A" else (-1400, 3000, -4900)
                    )
                    item = (now, sample[i % 3])
                else:
                    item = public_read(self.client, key)
            except Limited as e:
                blocked = e.seconds * 1000
                item = None
            except ValueError, KeyError, TypeError, RuntimeError, OSError, ArithmeticError:
                item = None
            with self.lock:
                if self.closed.is_set():
                    return False
                now = self.clock()
                if blocked:
                    # A pause/resume racing an explicit provider refusal cannot
                    # erase backoff or admit another request under a new revision.
                    self.active = False
                    self.commit(
                        dict(
                            self.state,
                            issue="provider",
                            cooldown=now + blocked,
                            revision=self.state["revision"] + 1,
                        )
                    )
                    return False
                if not self.active or self.state["revision"] != rev:
                    return False
                update = deepcopy(self.state)
                previous = update["latest"].get(key, {})
                result, notice = transition(rule, previous, item, now, s["minutes"])
                update["latest"][key] = result
                update["steps"] += 1
                if notice:
                    update["alerts"] = [
                        dict(notice, id=update["nextAlert"], read=False),
                        *update["alerts"][: LIMIT - 1],
                    ]
                    update["nextAlert"] += 1
                self.commit(update)
                return True
        finally:
            with self.lock:
                self.busy = False

    def work(self):
        while not self.closed.wait(0.5):
            try:
                self.poll()
            except Exception:
                # A local failure must never produce an endless retry loop.
                with self.lock:
                    self.active = False
                    self.failed = True
                    self.state["issue"] = "storage"
                return


@contextmanager
def running(directory, demo, client, allow_public=False):
    desk = Desk(directory, demo, client, allow_public=allow_public)
    worker = threading.Thread(target=desk.work, daemon=True)
    try:
        worker.start()
        yield desk
    finally:
        desk.closed.set()
        worker.join(timeout=10)
        desk.close()
