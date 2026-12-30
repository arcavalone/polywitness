"""Passive research documents. No behavior, settings, snapshots or request targets."""

import json
import math
import re
from copy import deepcopy
from decimal import Decimal

FORMAT = "pw-research/1"
MAX_DOCUMENT = 320000
MAX_GENERATION = 2**53 - 1
KEYS = {"format", "scope", "notes", "markets", "wallets"}
NOTE = {"wallet", "name", "observed", "written", "metric", "unit", "value", "text"}
SAMPLE = re.compile(r"demo:(?:(?:polymarket|hyperliquid):sample [ab]|pumpfun:Sample [AB])")
PUBLIC = re.compile(
    r"public:(?:(?:polymarket|hyperliquid):0x[0-9a-f]{40}|pumpfun:[1-9A-HJ-NP-Za-km-z]{32,44})"
)
NUMBER = re.compile(r"-?(?:0|[1-9][0-9]{0,17})(?:\.[0-9]{1,24})?(?:e[+-]?[0-9]{1,3})?")
UNSAFE = re.compile(r"[\x00-\x08\x0b-\x1f\x7f\u202a-\u202e\u2066-\u2069]")


def require(ok):
    if not ok:
        raise ValueError("Invalid research data.")


def text(value, limit):
    require(
        type(value) is str
        and value.strip()
        and not UNSAFE.search(value)
        and len(value.encode("utf-16-le")) <= limit * 2
    )


def validate_document(doc, demo):
    require(type(doc) is dict and doc.keys() == KEYS)
    require(doc["format"] == FORMAT and doc["scope"] == ("sample" if demo else "public"))
    for field, limit in (("notes", 100), ("markets", 50), ("wallets", 60)):
        require(type(doc[field]) is list and len(doc[field]) <= limit)
    markets = doc["markets"]
    require(all(type(k) is str and re.fullmatch(r"0x[0-9a-f]{64}", k) for k in markets))
    require(len(set(markets)) == len(markets))
    wallets, notes = set(), set()
    for field in ("wallets", "notes"):
        for entry in doc[field]:
            is_note = field == "notes"
            require(
                type(entry) is dict
                and entry.keys() == (NOTE if is_note else {"wallet", "name"})
            )
            key = entry["wallet"]
            require(type(key) is str and (SAMPLE if demo else PUBLIC).fullmatch(key))
            text(entry["name"], 512)
            if not is_note:
                require(key not in wallets)
                wallets.add(key)
                continue
            for when in ("observed", "written"):
                t = entry[when]
                require(type(t) is int and 0 <= t <= 8640000000000000)
            text(entry["text"], 1500)
            text(entry["metric"], 128)
            require(entry["unit"] == ("SOL" if ":pumpfun:" in key else "USD"))
            amount = entry["value"]
            if amount is not None:
                require(
                    type(amount) is str
                    and NUMBER.fullmatch(amount)
                    and math.isfinite(float(amount))
                )
                require(Decimal(str(float(amount))) == Decimal(amount))
            signature = tuple(entry[k] for k in sorted(NOTE))
            require(signature not in notes)
            notes.add(signature)
    require(
        len(json.dumps(doc, ensure_ascii=False, separators=(",", ":")).encode()) <= MAX_DOCUMENT
    )


def initial():
    return {"generation": 0, "current": None, "previous": None}


def validate_store(store, demo):
    if store is None:
        return
    require(type(store) is dict and store.keys() == initial().keys())
    g = store["generation"]
    require(type(g) is int and 0 < g <= MAX_GENERATION)
    for key in ("current", "previous"):
        if store[key] is not None:
            validate_document(store[key], demo)
    require(store["current"] is not None or store["previous"] is None)


def change(store, request, demo):
    """Caller holds the store lock and has checked the namespace and revision."""
    op = request["action"]
    keys = {"instance", "space", "demo", "action", "base"}
    require(store["generation"] < MAX_GENERATION)
    current = store["current"]
    if op == "publish":
        require(request.keys() == keys | {"document"})
        fresh = request["document"]
        validate_document(fresh, demo)
        if current == fresh:
            return store
    elif op == "restore" and request.keys() == keys:
        fresh = store["previous"]
        require(fresh is not None)
    elif op == "erase" and request.keys() == keys:
        fresh, current = None, None
    else:
        raise ValueError("Unknown operation.")
    return {
        "generation": store["generation"] + 1,
        "current": deepcopy(fresh),
        "previous": current,
    }
