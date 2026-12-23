"""Validated settings. Overrides use dotted keys and environment names use underscores."""

import ipaddress
import math
import os
import sys
import tomllib
from pathlib import Path

INDEX_MODES = ("auto", "manual", "off")
INDEX_WARNING = (
    "Auto mode indexes the current hour as it grows and finishes the index after rollover. "
    "Use a separate cache for each recording. "
    "Builds use processor time and disk space and run separately at low priority. "
    "The cache has a size limit. The oldest index files are removed when it is reached. "
    "Recordings are never removed. "
    "Use tape run --replay-index-mode manual or --replay-index-mode off to switch."
)

DEFAULTS = {
    "tape": {
        "max_assets_per_conn": 12,
        "max_conns": 8,
        "new_conn_spacing_s": 5.0,
        "ws_max_queue": 4096,
        "frame_queue_cap": 4096,
        "bba_grace_ms": 1000,
        "ring_min": 20,
        "ring_bytes": 128 * 1024**2,
        "disk_floor_bytes": 2_000_000_000,
        "disk_resume_margin_bytes": 1_000_000_000,
        "recorder_fallback": True,
        "http_slots": 8,
        "bind": "127.0.0.1",
        "port": 8711,
        "replay_timeout_s": 2.0,
        "replay_index": "",
        "replay_index_mode": "auto",
        "discovery": {"top_n": 20, "watch_slugs": [], "watch_tokens": []},
    },
    "wallet": {"default_fee_rate": None, "page_size": 1000, "max_pages": 1000},
    "web": {"bind": "127.0.0.1", "port": 8710},
}


def check_bind(host, env=None, *, is_file=None):
    if host == "localhost" or ipaddress.ip_address(host).is_loopback:
        return host
    env = os.environ if env is None else env
    if is_file is None:
        is_file = os.path.isfile
    if (
        env.get("POLYWITNESS_CONTAINER") == "1"
        and sys.platform == "linux"
        and (is_file("/.dockerenv") or is_file("/run/.containerenv"))
    ):
        return host
    raise ValueError(
        "non-loopback bind requires POLYWITNESS_CONTAINER=1 and a Linux container marker"
    )


def _value(key, default, value, env):
    if default is None and value is None:
        return None
    if type(default) is float or default is None:
        if type(value) not in (int, float) or not math.isfinite(value):
            raise ValueError(key)
        value = float(value)
    elif type(value) is not type(default):
        raise ValueError(key)
    if isinstance(value, list):
        if not all(
            isinstance(s, str) and s.strip() and (key != "watch_tokens" or s.isdecimal())
            for s in value
        ):
            raise ValueError(key)
        return list(dict.fromkeys(value))
    if key == "bind":
        return check_bind(value, env)
    if key == "replay_index_mode" and value not in INDEX_MODES:
        raise ValueError("replay_index_mode must be auto, manual or off")
    if type(value) in (int, float):
        low = (
            0
            if key
            in {
                "top_n",
                "port",
                "bba_grace_ms",
                "new_conn_spacing_s",
                "disk_floor_bytes",
                "disk_resume_margin_bytes",
                "default_fee_rate",
            }
            else 1
        )
        if key == "replay_timeout_s":
            low = 0.001
        high = {"port": 65535, "default_fee_rate": 1, "page_size": 1000, "top_n": 1000}.get(
            key, 2**63 - 1
        )
        if not low <= value <= high:
            raise ValueError(key)
    return value


def load(path=None, overrides=None, env=None):
    env = os.environ if env is None else env
    overrides = dict(overrides or {})
    file = Path(path or "polywitness.toml")
    raw = {}
    if path or file.exists():
        with file.open("rb") as stream:
            raw = tomllib.load(stream)

    def section(schema, data, prefix=""):
        if not isinstance(data, dict) or data.keys() - schema.keys():
            raise ValueError(f"unknown configuration in {prefix or 'root'}")
        result = {}
        for key, default in schema.items():
            full = prefix + key
            if isinstance(default, dict):
                result[key] = section(default, data.get(key, {}), full + ".")
                continue
            value = _value(key, default, data.get(key, default), env)
            name = "POLYWITNESS_" + full.upper().replace(".", "_")
            if name in env:
                text = env[name]
                if isinstance(default, list):
                    value = text.split(",") if text else []
                elif isinstance(default, bool):
                    value = {"true": True, "false": False, "1": True, "0": False}.get(
                        text.lower(), text
                    )
                elif isinstance(default, str):
                    value = text
                else:
                    value = int(text) if type(default) is int else float(text)
                value = _value(key, default, value, env)
            flag = overrides.pop(full, None)
            result[key] = value if flag is None else _value(key, default, flag, env)
        return result

    config = section(DEFAULTS, raw)
    if overrides:
        raise ValueError(f"unknown flags {list(overrides)}")
    tape = config["tape"]
    discovery = tape["discovery"]
    if (
        discovery["top_n"] * 2 + len(discovery["watch_tokens"])
        > tape["max_conns"] * tape["max_assets_per_conn"]
    ):
        raise ValueError("discovery exceeds shard capacity")
    return config
