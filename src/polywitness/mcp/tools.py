import json

from ..tape.analyze import analyze
from ..tape.client import Recording
from ..tape.recorder import InvalidRecording
from ..wallet.breakdown import Trace
from ..wallet.client import ENDPOINTS, PolymarketClient
from ..wallet.collector import directory
from ..wallet.comparison import MAX_CLOCK
from ..wallet.files import fingerprint_folder
from ..wallet.ledger import LEFT_OUT, LINES, PAGE_ROWS, audited
from ..wallet.normalize import normalize_address
from ..wallet.report import render
from ..wallet.verify import verified_snapshot, verify


def schema(name, description, required=(), **optional):
    fields = {k: {"type": "integer" if k == "t" else "string"} for k in required}
    fields.update(optional)
    return dict(
        name=name,
        description=description,
        inputSchema=dict(
            type="object",
            properties=fields,
            required=list(required),
            additionalProperties=False,
        ),
    )


TOOLS = [
    schema(
        "get_wallet_summary", "Public profile, portfolio, ranks and PnL series.", ["address"]
    )
]
for endpoint in ENDPOINTS:
    options = {"type": {"type": "string"}} if endpoint == "activity" else {}
    TOOLS.append(
        schema(
            "get_" + endpoint,
            "Read a page of "
            + endpoint.replace("_", " ")
            + (
                ", oldest change first."
                if endpoint.endswith("positions")
                else ", newest first."
            )
            + " Pass next_cursor as cursor until null.",
            ["address"],
            limit={"type": "integer", "default": 50},
            cursor={"type": "string"},
            **options,
        )
    )
DEPTH = dict(type="integer", minimum=1, maximum=10000, default=100)
TOOLS.extend(
    [
        schema(
            "audit_wallet",
            "Reconcile a local snapshot and compare an optional claim.",
            ["address"],
            claimed_pnl={"type": "number"},
            claim_timestamp={
                "type": "integer",
                "minimum": 1,
                "maximum": MAX_CLOCK,
                "description": "UTC Unix seconds for claimed_pnl",
            },
        ),
        schema("get_tape_health", "Inspect the configured tape source."),
        schema("get_book", "Read current depth and serving state.", ["asset"], levels=DEPTH),
        schema(
            "get_book_at",
            "Read depth at a UTC receive time in milliseconds.",
            ["asset", "t"],
            levels=DEPTH,
        ),
        schema("list_markets", "List tracked assets and market metadata."),
        schema("analyze_recording", "Analyze the configured offline recording."),
        schema(
            "get_saved_ledger",
            "Read activity rows from the local snapshot, newest first. Each row names the "
            "line of the audited total it was counted in as counted_as. For the next page, "
            "pass next_offset as offset with the returned ledger, until it is null.",
            ["address"],
            offset={"type": "integer", "minimum": 0, "default": 0},
            limit={"type": "integer", "minimum": 1, "maximum": PAGE_ROWS, "default": 50},
            ledger={"type": "string", "description": "Required when offset is above 0."},
            action={"type": "string", "description": "Such as BUY, SELL or REDEEM."},
            search={"type": "string", "description": "Market, outcome, transaction or token."},
            market={"type": "string", "description": "Condition ID of one market."},
            line={
                "type": "string",
                "enum": LINES,
                "description": f"Line of the total. {LEFT_OUT} means not counted.",
            },
        ),
    ]
)
ARGUMENTS = {tool["name"]: tool["inputSchema"]["properties"].keys() for tool in TOOLS}
ROUTES = {
    "get_tape_health": "health",
    "get_book": "book",
    "get_book_at": "book_at",
    "list_markets": "markets",
}


class Tools:
    def __init__(self, root, tape=None, fee=None):
        self.root = root
        self.tape = tape
        self.fee = fee
        self.client = PolymarketClient()
        self.saved = None

    def saved_ledger(self, address):
        """Audit once, then serve every page from it until a saved file changes."""
        path = directory(self.root, address)
        state = fingerprint_folder(path) if path.is_dir() else None
        if self.saved and state and self.saved[0] == (path, state):
            return self.saved[1]
        trace = Trace()
        receipt, activity = verified_snapshot(
            self.root, address, default_fee_rate=self.fee, trace=trace
        )
        if state is None or state != fingerprint_folder(path):
            raise ValueError("The saved files are changing. Try again after the collection.")
        self.saved = (path, state), audited(receipt, activity, trace)[1]
        return self.saved[1]

    def ledger_page(self, args):
        offset, limit = args.get("offset", 0), args.get("limit", 50)
        if type(offset) is not int or type(limit) is not int or not 1 <= limit <= PAGE_ROWS:
            raise ValueError(f"offset and limit must be integers, limit from 1 to {PAGE_ROWS}")
        chosen = [args.get(name, "") for name in ("action", "search", "market", "line")]
        if not all(isinstance(value, str) for value in chosen):
            raise ValueError("action, search, market and line must be text")
        if offset and "ledger" not in args:
            raise ValueError("pass the ledger from the first page with offset")
        ledger = self.saved_ledger(normalize_address(args["address"]))
        if args.get("ledger", ledger.key) != ledger.key:
            raise ValueError(
                "The saved rows changed. Start again from offset 0 without ledger."
            )
        page = ledger.page(offset, *chosen, limit=limit)
        following = offset + len(page["rows"])
        page["ledger"] = ledger.key
        page["ledger_id"] = page.pop("id")
        page["next_offset"] = following if following < page["matched"] else None
        page["history_complete"] = ledger.complete
        return page

    def invoke(self, name, args):
        args = {} if args is None else args
        if not isinstance(args, dict):
            raise ValueError("arguments must be an object")
        if name in ARGUMENTS and (extra := sorted(args.keys() - ARGUMENTS[name])):
            hint = (
                ", use cursor instead of offset"
                if "offset" in extra and "cursor" in ARGUMENTS[name]
                else ""
            )
            raise ValueError(f"unknown argument {', '.join(extra)}{hint}")
        if name == "audit_wallet":
            return verify(
                self.root,
                args["address"],
                args.get("claimed_pnl"),
                self.fee,
                claim_timestamp=args.get("claim_timestamp"),
            )
        if name == "get_saved_ledger":
            return self.ledger_page(args)
        if name == "get_wallet_summary":
            return self.client.summary(args["address"])
        if name in ROUTES or name == "analyze_recording":
            if not self.tape:
                raise ValueError("Set --tape-url or --recording to query tape.")
            if name == "analyze_recording":
                if not isinstance(self.tape, Recording):
                    raise ValueError("Set --recording for offline analysis.")
                return analyze(self.tape.root)
            return self.tape.get(ROUTES[name], args)
        endpoint = name.removeprefix("get_")
        if endpoint in ENDPOINTS and name.startswith("get_"):
            address = normalize_address(args["address"])
            rows, following = self.client.page(
                endpoint,
                address,
                min(args.get("limit", 50), 200),
                args.get("cursor"),
                activity_type=args.get("type"),
            )
            key = "positions" if endpoint == "closed_positions" else endpoint
            return dict(address=address, count=len(rows), next_cursor=following, **{key: rows})
        raise ValueError("unknown tool")

    def call(self, name, args):
        try:
            try:
                result = self.invoke(name, args)
            except InvalidRecording as exc:
                result = dict(reason=exc.reason, status="incomplete", message=str(exc))
            failed = isinstance(result, dict) and result.get("reason") in (
                "invalid_recording",
                "format_version",
                "unreadable_file",
            )
            text = (
                render(result, strict=True)
                if name in ("audit_wallet", "get_wallet_summary")
                else json.dumps(result, sort_keys=True, allow_nan=False)
            )
            return dict(isError=failed, content=[dict(type="text", text=text)])
        except (
            RuntimeError,
            ValueError,
            OSError,
            KeyError,
            TypeError,
            AttributeError,
            EOFError,
        ) as exc:
            return dict(isError=True, content=[dict(type="text", text=str(exc))])
