import json
import logging
import math
import sys

from .. import __version__
from .tools import TOOLS

MAX_LINE = 1024**2
MAX_DRAIN = 64 * 1024**2
PROTOCOLS = ("2025-06-18", "2025-03-26", "2024-11-05")


def error(identifier, code, message):
    return dict(jsonrpc="2.0", id=identifier, error=dict(code=code, message=message))


def valid_id(value):
    return (
        value is None
        or type(value) in (str, int)
        or (type(value) is float and math.isfinite(value))
    )


def respond(line, tools):
    try:
        request = json.loads(line)
    except ValueError, UnicodeError:
        return error(None, -32700, "Parse error")
    if (
        not isinstance(request, dict)
        or request.get("jsonrpc") != "2.0"
        or not isinstance(request.get("method"), str)
    ):
        return error(None, -32600, "Invalid request")
    if "id" not in request:
        return None
    identifier = request["id"]
    if not valid_id(identifier):
        return error(None, -32600, "Invalid request")
    method = request["method"]
    params = request.get("params", {})
    if not isinstance(params, dict):
        return error(identifier, -32602, "Invalid params")
    if method == "initialize":
        requested = params.get("protocolVersion")
        version = requested if requested in PROTOCOLS else PROTOCOLS[0]
        result = dict(
            protocolVersion=version,
            capabilities={"tools": {"listChanged": False}},
            serverInfo=dict(name="polywitness", version=__version__),
        )
    elif method == "ping":
        result = {}
    elif method == "tools/list":
        result = {"tools": TOOLS}
    elif method == "tools/call":
        try:
            result = tools.call(params.get("name"), params.get("arguments", {}))
        except Exception:
            logging.exception("MCP tool failed")
            return error(identifier, -32603, "Internal error")
    else:
        return error(identifier, -32601, "Method not found")
    return dict(jsonrpc="2.0", id=identifier, result=result)


def drain_line(stream, consumed):
    """Stop if the peer sends a full drain budget without a delimiter."""
    remaining = MAX_DRAIN - consumed
    while remaining > 0:
        chunk = stream.readline(min(65536, remaining))
        if not chunk or chunk.endswith(b"\n"):
            return True
        remaining -= len(chunk)
    return False


def run(tools):
    logging.basicConfig(stream=sys.stderr)
    stream = sys.stdin.buffer
    while line := stream.readline(MAX_LINE + 1):
        identifier = None
        keep_reading = True
        try:
            if len(line) > MAX_LINE and not line.endswith(b"\n"):
                keep_reading = drain_line(stream, len(line))
                reply = error(None, -32600, "Request too large")
            else:
                reply = respond(line, tools)
            if reply is None:
                continue
            if valid_id(reply["id"]):
                identifier = reply["id"]
            payload = json.dumps(reply, allow_nan=False)
        except Exception:
            logging.exception("MCP request failed")
            payload = json.dumps(error(identifier, -32603, "Internal error"))
        print(payload, flush=True)
        if not keep_reading:
            break
    return 0
