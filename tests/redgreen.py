"""Load one replacement at a time. Reject only on a real assertion failure."""

import contextlib
import importlib
import inspect
import io
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

from tests.collect_mutants import CASES as COLLECT_CASES
from tests.follow_mutants import CASES as FOLLOW_CASES
from tests.index_auto_mutants import CASES as AUTO_CASES
from tests.index_block_mutants import CASES as BLOCK_CASES
from tests.index_cli_mutants import CASES as CLI_CASES
from tests.index_live_mutants import CASES as LIVE_CASES
from tests.index_mutants import CASES as INDEX_CASES
from tests.kalshi_mutants import CASES as KALSHI_CASES
from tests.overview_mutants import CASES as OVERVIEW_CASES
from tests.phone_mutants import CASES as PHONE_CASES
from tests.repair_mutants import CASES as REPAIR_CASES
from tests.replay_mutants import CASES as REPLAY_CASES
from tests.result_mutants import CASES as RESULT_CASES
from tests.site_mutants import CASES as SITE_CASES

CASES = [
    *BLOCK_CASES,
    *CLI_CASES,
    *INDEX_CASES,
    *LIVE_CASES,
    *AUTO_CASES,
    *REPAIR_CASES,
    *REPLAY_CASES,
    *RESULT_CASES,
    *COLLECT_CASES,
    *FOLLOW_CASES,
    *OVERVIEW_CASES,
    *PHONE_CASES,
    *SITE_CASES,
    *KALSHI_CASES,
]


def run(case):
    label, module, target, before, after, test = case
    if module == "tests.test_packaging" and target.endswith((".md", ".html", ".in", ".js")):
        package = importlib.import_module(module)
        source = package.content(target)
        if source.count(before) != 1:
            raise ValueError(label)
        original_content = package.content

        def changed_content(name):
            if name == target:
                return source.replace(before, after)
            return original_content(name)

        with patch.object(package, "content", side_effect=changed_content):
            check_failure(label, test)
        return
    mod = importlib.import_module(module)
    obj = mod
    for part in target.split("."):
        obj = getattr(obj, part)
    obj = inspect.unwrap(obj)
    fragment = inspect.getsource(obj)
    if fragment.count(before) != 1:
        raise ValueError(f"{label} replacement count {fragment.count(before)}")
    source = Path(mod.__file__).read_text(encoding="utf8")
    if source.count(fragment) != 1:
        raise ValueError(label)
    original = obj.__code__
    code = compile(
        source.replace(fragment, fragment.replace(before, after)), mod.__file__, "exec"
    )
    for part in target.split("."):
        code = next(c for c in code.co_consts if getattr(c, "co_name", None) == part)
    try:
        obj.__code__ = code
        check_failure(label, test)
    finally:
        obj.__code__ = original


def check_failure(label, test):
    suite = unittest.defaultTestLoader.loadTestsFromName("tests." + test)
    result = unittest.TestResult()
    with contextlib.redirect_stdout(io.StringIO()):
        suite.run(result)
    if result.errors or not result.failures:
        raise AssertionError((label, result.errors or "survived"))
    reason = result.failures[0][1].split("AssertionError:")[-1].strip().splitlines()[0]
    print(f"{label} | {reason[:150]}")


CASES.extend(
    [
        (
            "promotion",
            "polywitness.tape.book",
            "_quotes",
            'book.flag("bba_mismatch")',
            "pass",
            "tape.test_book.Quotes.test_boundary",
        ),
        (
            "agreement",
            "polywitness.tape.book",
            "_quotes",
            "if not mismatch:",
            "if False:",
            "tape.test_book.Quotes.test_agreement",
        ),
        (
            "boundary",
            "polywitness.tape.book",
            "expired",
            ">= book.grace",
            "> book.grace",
            "tape.test_book.Quotes.test_boundary",
        ),
        (
            "crossed",
            "polywitness.tape.book",
            "apply_event",
            'book.flag("crossed")',
            "pass",
            "tape.test_book.Quotes.test_cross",
        ),
        (
            "reversal",
            "polywitness.tape.book",
            "apply_event",
            "> 5000",
            "> 0",
            "tape.test_book.Quotes.test_reversal",
        ),
        (
            "malformed",
            "polywitness.tape.book",
            "apply_event",
            'book.flag("bad_msg")',
            "pass",
            "tape.test_book.Quotes.test_malformed_and_recovery",
        ),
        (
            "pending",
            "polywitness.tape.book",
            "serving_state",
            "> 250",
            "> 500",
            "tape.test_book.Quotes.test_pending",
        ),
    ]
)

CASES.extend(
    [
        (
            "array",
            "polywitness.tape.core",
            "Tape.frame",
            "isinstance(data, list)",
            "False",
            "tape.test_history.History.test_array",
        ),
        (
            "old session",
            "polywitness.tape.core",
            "Tape.frame",
            "self.sessions.get(slot) != session",
            "False",
            "tape.test_history.History.test_stale_and_session",
        ),
        (
            "reader backlog",
            "polywitness.tape.core",
            "Tape.backlogged",
            "self.queue or self.busy",
            "False",
            "tape.test_history.History.test_order_and_backlog",
        ),
    ]
)

CASES.extend(
    [
        (
            "ring replay",
            "polywitness.tape.ring",
            "Ring.at",
            "reversed(changes)",
            "[]",
            "tape.test_history.History.test_random",
        ),
        (
            "stale history",
            "polywitness.tape.ring",
            "Ring.at",
            "self.status[asset].stale(t)",
            "False",
            "tape.test_history.History.test_stale_and_session",
        ),
    ]
)

CASES.extend(
    [
        (
            "overflow gap",
            "polywitness.tape.recorder",
            "Recorder._enqueue",
            "if self.overflow:",
            "if False:",
            "tape.test_recorder.Writing.test_overflow_control",
        ),
        (
            "disk gap",
            "polywitness.tape.recorder",
            "Recorder.flush",
            "if self.paused:",
            "if False:",
            "tape.test_recorder.Writing.test_floor",
        ),
        (
            "resume margin",
            "polywitness.tape.recorder",
            "Recorder.flush",
            "self.margin if self.paused else 0",
            "0",
            "tape.test_recorder.Writing.test_floor",
        ),
    ]
)

CASES.extend(
    [
        (
            "version",
            "polywitness.tape.recorder",
            "read",
            'row.get("v") != FORMAT_VERSION',
            "False",
            "tape.test_replay.Playback.test_version",
        )
    ]
)

CASES.extend(
    [
        (
            "gap overlap",
            "polywitness.tape.replay",
            "reconstruct",
            'row["start"] <= t and row["t"] >= anchor',
            "False",
            "tape.test_replay.Playback.test_overlap",
        ),
        (
            "missing hour",
            "polywitness.tape.replay",
            "Replay.lookup",
            "if current is None:",
            "if False:",
            "tape.test_replay.Playback.test_missing",
        ),
        (
            "session mismatch",
            "polywitness.tape.replay",
            "reconstruct",
            'row["session"] != book.session',
            "False",
            "tape.test_replay.Playback.test_session",
        ),
    ]
)

CASES.extend(
    [
        (
            "coalescing",
            "polywitness.tape.restlane",
            "Lane.request",
            "if key in self.active:",
            "if False:",
            "tape.test_rest.Requests.test_shared",
        ),
        (
            "slot cleanup",
            "polywitness.tape.restlane",
            "Lane.request",
            "del self.active[key]",
            "pass",
            "tape.test_rest.Requests.test_error",
        ),
        (
            "wrong follower value",
            "polywitness.tape.restlane",
            "Lane.request",
            "future.set_result(result)",
            "future.set_result(None)",
            "tape.test_rest.Requests.test_shared",
        ),
        (
            "retry after",
            "polywitness.tape.restlane",
            "Lane._fetch",
            "parse_retry_after(reply.headers, reply.body)",
            "None",
            "tape.test_rest.Requests.test_retry",
        ),
        (
            "budget",
            "polywitness.tape.restlane",
            "Lane.request",
            "if self.buckets[family].take():",
            "if False:",
            "tape.test_rest.Requests.test_families",
        ),
    ]
)

CASES.extend(
    [
        (
            "shard cap",
            "polywitness.tape.feed",
            "Feed.add",
            "< limit",
            "< 1000",
            "tape.test_feed.Streaming.test_shards",
        ),
        (
            "PING",
            "polywitness.tape.feed",
            "Feed._session",
            'await ws.send("PING")',
            "pass",
            "tape.test_feed.Streaming.test_ping",
        ),
        (
            "stale reconnect",
            "polywitness.tape.feed",
            "Feed._session",
            "if self.heartbeat(s, now):",
            "if False:",
            "tape.test_feed.Streaming.test_stale",
        ),
        (
            "resync budget",
            "polywitness.tape.feed",
            "Feed.budget",
            "len(self.recent) >= 2",
            "False",
            "tape.test_feed.Streaming.test_budget",
        ),
    ]
)

CASES.extend(
    [
        (
            "close code",
            "polywitness.tape.core",
            "Tape.down",
            "close_code=int(code or 0)",
            "close_code=0",
            "tape.test_feed.Streaming.test_close",
        )
    ]
)

CASES.extend(
    [
        (
            "forced disk fallback",
            "polywitness.tape.api",
            "API.get",
            'answer.get("reason") == "aged_out"',
            "True",
            "tape.test_api.Queries.test_sources",
        )
    ]
)

CASES.extend(
    [
        (
            "cancel isolation",
            "polywitness.tape.restlane",
            "Lane.request",
            "await asyncio.wait({shared})",
            "await shared",
            "tape.test_rest.Requests.test_cancel",
        )
    ]
)

CASES.extend(
    [
        (
            "CPU budget",
            "polywitness.tape.analyze",
            "check_budget",
            "time.process_time() - start >= budget",
            "False",
            "tape.test_analyze.Quality.test_budget",
        )
    ]
)

CASES.extend(
    [
        (
            "asset dedupe",
            "polywitness.wallet.collector",
            "identity",
            "for field in fields",
            "for field in (*fields, 'asset')",
            "wallet.test_collector.Collection.test_identity",
        )
    ]
)

CASES.extend(
    [
        (
            "page cap",
            "polywitness.wallet.client",
            "PolymarketClient.page",
            'return page_envelope(result, params["limit"], cursor)',
            "rows, following = page_envelope(result, limit, cursor)\n"
            "        return rows, None if len(rows) <= limit else following",
            "wallet.test_client.Client.test_cap",
        ),
        (
            "status body",
            "polywitness.wallet.client",
            "PolymarketClient.get",
            "return response.json()",
            "return [] if response.status >= 400 else response.json()",
            "wallet.test_client.Client.test_errors",
        ),
    ]
)

CASES.extend(
    [
        (
            "asset ledger",
            "polywitness.wallet.forensics",
            "ledger_key",
            'row["condition_id"]',
            'row.get("token_id", "")',
            "wallet.test_invariants.Ledger.test_composite",
        ),
        (
            "split credit",
            "polywitness.wallet.forensics",
            "audit",
            'lots[cid, name].credit("split_credited", size, amount / len(names))',
            "pass",
            "wallet.test_invariants.Ledger.test_split",
        ),
        (
            "streaming merge",
            "polywitness.wallet.forensics",
            "index_legs",
            'orders[id(row)] = labels[row["condition_id"]]',
            'orders[id(row)] = labels[row["condition_id"]].copy()',
            "wallet.test_invariants.Ledger.test_order",
        ),
        (
            "zero payout",
            "polywitness.wallet.forensics",
            "audit",
            "if value > 0:",
            "if True:",
            "wallet.test_invariants.Ledger.test_zero_redeem_loss",
        ),
        (
            "fill mark",
            "polywitness.wallet.forensics",
            "audit",
            "prices.get((cid, name))",
            "lot.last_fill",
            "wallet.test_invariants.Ledger.test_marks",
        ),
        (
            "floor mark",
            "polywitness.wallet.forensics",
            "audit",
            "net = floor + mark",
            "net = floor",
            "wallet.test_invariants.Ledger.test_marks",
        ),
        (
            "redeemable alone",
            "polywitness.wallet.forensics",
            "catalog",
            "and current == 0",
            "and True",
            "wallet.test_invariants.Ledger.test_worthless",
        ),
        (
            "zero alone",
            "polywitness.wallet.forensics",
            "catalog",
            'row.get("redeemable") is True',
            "True",
            "wallet.test_invariants.Ledger.test_worthless",
        ),
        (
            "warning",
            "polywitness.wallet.forensics",
            "audit",
            "incomplete_walk_warning=bool(reasons)",
            "incomplete_walk_warning=False",
            "wallet.test_invariants.Ledger.test_reconcile",
        ),
        (
            "conversion",
            "polywitness.wallet.forensics",
            "audit",
            "for cid in sorted(converted.unknown.keys() | (unknown.keys() - converted.excluded)):",
            "for cid in []:",
            "wallet.test_invariants.Ledger.test_conversion",
        ),
        (
            "era early",
            "polywitness.wallet.forensics",
            "posture",
            "< FEE_ERA:",
            "< FEE_ERA - 86400:",
            "wallet.test_invariants.Fees.test_era",
        ),
        (
            "era late",
            "polywitness.wallet.forensics",
            "posture",
            "< FEE_ERA:",
            "< FEE_ERA + 86400:",
            "wallet.test_invariants.Fees.test_era",
        ),
        (
            "dollar weight",
            "polywitness.wallet.forensics",
            "posture",
            "dollars[label] / dollars.total()",
            "counts[label] / total",
            "wallet.test_invariants.Fees.test_weight",
        ),
        (
            "price cutoff",
            "polywitness.wallet.forensics",
            "posture",
            "not visible(rate, scheduled)",
            "price > Decimal('0.96')",
            "wallet.test_invariants.Fees.test_quantum",
        ),
        (
            "positive rate",
            "polywitness.wallet.forensics",
            "visible",
            "rate > 0 and ",
            "",
            "wallet.test_invariants.Fees.test_quantum",
        ),
    ]
)

CASES.extend(
    [
        (
            "partial walk",
            "polywitness.wallet.verify",
            "verified_snapshot",
            'r["reason"] != "claim_difference" for r in result["reasons"]',
            'False for r in result["reasons"]',
            "wallet.test_verify.Receipts.test_repeat",
        ),
        (
            "claim without walk warning",
            "polywitness.wallet.verify",
            "verified_snapshot",
            'r["reason"] != "claim_difference" for r in result["reasons"]',
            'True for r in result["reasons"]',
            "wallet.test_verify.Receipts.test_claim_difference",
        ),
        (
            "claim flag",
            "polywitness.wallet.verify",
            "verified_snapshot",
            'result["claim_differs"] = (',
            'result["claim_differs"] = False and (',
            "wallet.test_verify.Receipts.test_claim_difference",
        ),
        (
            "omit the README claim interfaces",
            "tests.test_packaging",
            "README.md",
            "The dashboard, command line and MCP server accept a claim. ",
            "",
            "test_packaging.Package.test_claim_check_documentation",
        ),
        (
            "omit the architecture claim interfaces",
            "tests.test_packaging",
            "docs/ARCHITECTURE.md",
            "The dashboard, command line and MCP server accept a claim. ",
            "",
            "test_packaging.Package.test_claim_check_documentation",
        ),
        (
            "claim convention",
            "polywitness.wallet.verify",
            "verified_snapshot",
            "signed_delta(result[k], claimed_pnl)",
            "signed_delta(claimed_pnl, result[k])",
            "wallet.test_verify.Receipts.test_repeat",
        ),
        (
            "relative package description link",
            "tests.test_packaging",
            "README.md",
            "https://github.com/arcavalone/polywitness/blob/main/docs/VERIFICATION.md",
            "docs/VERIFICATION.md",
            "test_packaging.Package.test_readme_file_links_are_absolute",
        ),
        (
            "omit source archive release files",
            "tests.test_packaging",
            "MANIFEST.in",
            "include CHANGELOG.md SECURITY.md CONTRIBUTING.md",
            "include CHANGELOG.md CONTRIBUTING.md",
            "test_packaging.Package.test_source_archive_documents",
        ),
        (
            "omit source archive documentation tree",
            "tests.test_packaging",
            "MANIFEST.in",
            "graft docs",
            "",
            "test_packaging.Package.test_source_archive_documents",
        ),
    ]
)

CASES.extend(
    [
        (
            "proxy allowlist",
            "polywitness.web.server",
            "Lookup.dispatch",
            "and route in ROUTES",
            "and True",
            "test_web.LocalPage.test_routes",
        )
    ]
)

CASES.extend(
    [
        (
            "retirement",
            "polywitness.tape.core",
            "Tape.checkpoint",
            "if asset in self.retired:",
            "if False:",
            "tape.test_history.History.test_retirement",
        ),
        (
            "metadata expiry",
            "polywitness.tape.core",
            "Tape.tick",
            "self.markets.pop(market, None)",
            "pass",
            "tape.test_history.History.test_retirement",
        ),
    ]
)

CASES.extend(
    [
        (
            "catalogue race",
            "polywitness.tape.client",
            "Recording.ensure_index",
            "ready = self.loading",
            "ready = None",
            "tape.test_api.Queries.test_simultaneous_recording_queries",
        )
    ]
)

CASES.extend(
    [
        (
            "malformed payout",
            "polywitness.wallet.forensics",
            "audit",
            "except INVALID as exc:",
            "except INVALID as exc:\n            continue",
            "wallet.test_invariants.Ledger.test_malformed",
        )
    ]
)

CASES.extend(
    [
        (
            "deadline watchdog",
            "polywitness.tape.api",
            "Handler.do_GET",
            "timer.start()",
            "timer.run = lambda: None; timer.start()",
            "tape.test_api.Queries.test_watchdog",
        ),
        (
            "late reply",
            "polywitness.tape.api",
            "Handler.answer",
            "if self.responded:",
            "if False:",
            "tape.test_api.Queries.test_single_reply",
        ),
        (
            "query clock",
            "polywitness.tape.api",
            "API.get",
            "if start < now - tape.ring.window",
            "if start < tape.clock() - tape.ring.window",
            "tape.test_api.Queries.test_default_interval",
        ),
    ]
)

CASES.extend(
    [
        (
            "retrack",
            "polywitness.tape.feed",
            "Feed.sync",
            "s.refresh.difference_update(gone)",
            "pass",
            "tape.test_feed.Streaming.test_neighbors",
        ),
        (
            "spacing",
            "polywitness.tape.feed",
            "Feed._run",
            'self.tape.cfg["new_conn_spacing_s"]',
            "0",
            "tape.test_feed.Streaming.test_real_spacing",
        ),
    ]
)

CASES.extend(
    [
        (
            "checkpoint state",
            "polywitness.tape.replay",
            "reconstruct",
            'serving_state(book, when) != row["state"]',
            "False",
            "tape.test_replay.Playback.test_checkpoint_state",
        ),
        (
            "future snapshot",
            "polywitness.tape.replay",
            "reconstruct",
            "when > t or ",
            "",
            "tape.test_replay.Playback.test_future_checkpoint",
        ),
        (
            "hour boundary",
            "polywitness.tape.replay",
            "Replay.lookup",
            '(result.get("reason") == "aged_out" or initial) and t >= HOUR',
            "False",
            "tape.test_replay.Playback.test_hour_boundary",
        ),
    ]
)

CASES.extend(
    [
        (
            "watchlist pacing",
            "polywitness.tape.discovery",
            "Discovery.refresh",
            "await asyncio.sleep(0.21)",
            "pass",
            "tape.test_rest.Watch.test_long_list",
        ),
        (
            "expiry margin",
            "polywitness.tape.discovery",
            "ended",
            "+ 600",
            " + 601",
            "tape.test_rest.Watch.test_expiry_and_cap",
        ),
    ]
)


CASES.append(
    (
        "unsupported payout leg",
        "polywitness.wallet.forensics",
        "allocate",
        "if len(residual) > 1:",
        "if False:",
        "wallet.test_invariants.Ledger.test_partial_blank_payout",
    )
)

CASES.append(
    (
        "backdated outage",
        "polywitness.tape.replay",
        "Replay.lookup",
        "following = source_at(self.root, t + HOUR, observed)",
        "following = None",
        "tape.test_replay.Playback.test_backdated_outage",
    )
)

CASES.append(
    (
        "backlog before lock",
        "polywitness.tape.core",
        "Tape.at",
        "with self.lock:\n            now = self.query_time(t)",
        "now = self.query_time(t)\n        with self.lock:",
        "tape.test_history.History.test_queued_at_lock_entry",
    )
)

CASES.append(
    (
        "suspect age at read",
        "polywitness.tape.book",
        "serving_state",
        " or expired(book, t)",
        "",
        "tape.test_replay.Playback.test_suspect_without_timer",
    )
)

CASES.append(
    (
        "late agreement clears",
        "polywitness.tape.book",
        "_quotes",
        "if expired(book, t) or",
        "if (mismatch and expired(book, t)) or",
        "tape.test_book.Quotes.test_late_agreement",
    )
)

CASES.append(
    (
        "invalid request id",
        "polywitness.mcp.server",
        "respond",
        "if not valid_id(identifier):",
        "if False:",
        "test_mcp.Stdio.test_id_types",
    )
)

CASES.append(
    (
        "unbounded request line",
        "polywitness.mcp.server",
        "run",
        "stream.readline(MAX_LINE + 1)",
        "stream.readline()",
        "test_mcp.Stdio.test_oversized_request",
    )
)

CASES.append(
    (
        "shorter backoff",
        "polywitness.tape.restlane",
        "Lane._fetch",
        "max(self.until[family], self.clock() + delay)",
        "self.clock() + delay",
        "tape.test_rest.Requests.test_concurrent_backoff",
    )
)

CASES.append(
    (
        "unbounded frame queue",
        "polywitness.tape.core",
        "Tape.submit",
        "full = self.queued_frames >= cap",
        "full = False",
        "tape.test_history.History.test_reader_overflow",
    )
)

CASES.append(
    (
        "unbudgeted dashboard work",
        "polywitness.web.server",
        "Lookup.run",
        "request_deadline.set(self.expires)",
        "pass",
        "test_web.LocalPage.test_summary_deadline",
    )
)

CASES.append(
    (
        "unchecked recording depth",
        "polywitness.tape.client",
        "Recording.get",
        "levels = depth_limit(params)",
        'levels = int(params.get("levels", 100))',
        "tape.test_api.Queries.test_depth_limits",
    )
)

CASES.append(
    (
        "unreported zero redemptions",
        "polywitness.wallet.report",
        "markdown",
        "Zero-value REDEEM",
        "Other",
        "wallet.test_verify.Receipts.test_zero_value_receipt",
    )
)

CASES.append(
    (
        "unbounded trade catalogue",
        "polywitness.tape.client",
        "Catalogue.__init__",
        "deque(maxlen=TRADE_LIMIT)",
        "deque(maxlen=2 * TRADE_LIMIT)",
        "tape.test_api.Queries.test_bounded_catalogue",
    )
)

CASES.append(
    (
        "ring age cutoff",
        "polywitness.tape.core",
        "Tape.at",
        "t < now - self.ring.window",
        "False",
        "tape.test_history.History.test_ring_age_cutoff",
    )
)

CASES.append(
    (
        "missing container marker",
        "polywitness.config",
        "check_bind",
        'is_file("/.dockerenv") or is_file("/run/.containerenv")',
        "True",
        "test_web.BindPolicy.test_missing_marker",
    )
)

CASES.extend(
    [
        (
            "middle history insert",
            "polywitness.wallet.collector",
            "history",
            "compared = head_check(fetch, path, address, progress)",
            "compared = fingerprint(path)",
            "wallet.test_collector.Collection.test_middle_insert",
        ),
        (
            "tie order mistaken for shift",
            "polywitness.wallet.collector",
            "groups",
            "Counter(map(identity, group))",
            "Counter(enumerate(map(identity, group)))",
            "wallet.test_collector.Collection.test_three_page_tie",
        ),
    ]
)

CASES.extend(
    [
        (
            "reopened receive millisecond",
            "polywitness.tape.core",
            "Tape.submit",
            ", self.closed_through + 1",
            "",
            "tape.test_history.History.test_same_millisecond",
        ),
        (
            "unchecked clock race",
            "polywitness.tape.core",
            "Tape.query_time",
            "if self.backlogged():",
            "if False:",
            "tape.test_history.History.test_submit_during_clock_read",
        ),
    ]
)

for name, target, before, after, test in (
    ("no reply limit", "read_reply", "size > MAX_REPLY", "False", "limit"),
    ("no limit on a known length", "read_reply", "reply.length > MAX_REPLY", "False", "limit"),
    (
        "reply limit off by one",
        "read_reply",
        "size > MAX_REPLY",
        "size > MAX_REPLY - 1",
        "limit",
    ),
    (
        "memory reserved for the largest reply",
        "read_reply",
        "reply.read(PART)",
        "reply.read(MAX_REPLY + 1)",
        "small_reads",
    ),
    (
        "known reply limit off by one",
        "read_reply",
        "reply.length > MAX_REPLY",
        "reply.length >= MAX_REPLY",
        "limit",
    ),
    (
        "oversized reply read before it is refused",
        "read_reply",
        "        if reply.length > MAX_REPLY:\n            raise ReplyTooLarge\n        return reply.read()",
        "        body = reply.read()\n        if len(body) > MAX_REPLY:\n            raise ReplyTooLarge\n        return body",
        "large_length_is_refused_before_the_body",
    ),
    (
        "short reply accepted",
        "read_reply",
        "return reply.read()",
        "return reply.read(MAX_REPLY)",
        "short_body",
    ),
):
    CASES.append(
        (name, "polywitness.http", target, before, after, "test_http.ReplySize.test_" + test)
    )

CASES.append(
    (
        "oversized venue reply reported as unexpected",
        "polywitness.web.collect",
        "Collections.collect",
        "except RemoteError, ReplyTooLarge, ValueError:",
        "except RemoteError, ValueError:",
        "test_collect.Outcomes.test_venue_errors",
    )
)

CASES.extend(
    [
        (
            "body inactivity timeout only",
            "polywitness.http",
            "Urllib.request",
            "return Response(reply.status, read_reply(reply)",
            "timer.cancel(); return Response(reply.status, read_reply(reply)",
            "test_web.LocalPage.test_trickle_deadline",
        ),
        (
            "worker holds expired permit",
            "polywitness.web.server",
            "Lookup.run",
            "app.workers.release()",
            "result.add_done_callback(lambda _: app.workers.release())",
            "test_web.LocalPage.test_late_worker_cannot_reply",
        ),
        (
            "omit the dashboard wait timeout",
            "polywitness.web.server",
            "Lookup.run",
            "result.result(timeout=max(0, self.expires - time.monotonic()))",
            "result.result()",
            "test_web.LocalPage.test_late_worker_cannot_reply",
        ),
        (
            "pass a negative dashboard wait timeout",
            "polywitness.web.server",
            "Lookup.run",
            "result.result(timeout=max(0, self.expires - time.monotonic()))",
            "result.result(timeout=-1)",
            "test_web.LocalPage.test_late_worker_cannot_reply",
        ),
        (
            "let the dashboard wait exceed its deadline",
            "polywitness.web.server",
            "Lookup.run",
            "result.result(timeout=max(0, self.expires - time.monotonic()))",
            "result.result(timeout=self.expires - time.monotonic() + 1)",
            "test_web.LocalPage.test_late_worker_cannot_reply",
        ),
        (
            "use a fixed dashboard worker wait",
            "polywitness.web.server",
            "Lookup.run",
            "result.result(timeout=max(0, self.expires - time.monotonic()))",
            "result.result(timeout=1.5)",
            "test_web.LocalPage.test_late_worker_cannot_reply",
        ),
        (
            "discard a pending gap scan after a caller times out",
            "polywitness.tape.replay",
            "Replay.rebuild",
            "if ready.done() and ready.exception() is not None:",
            "if not ready.done() or ready.exception() is not None:",
            "tape.test_replay.Playback.test_cold_gap_retry",
        ),
    ]
)

CASES.extend(
    [
        (
            "droppable resolution",
            "polywitness.tape.core",
            "Tape.submit",
            "not targets",
            "True",
            "tape.test_history.History.test_resolution_at_capacity",
        ),
        (
            "delayed overflow evidence",
            "polywitness.tape.core",
            "Tape.submit",
            'if loss["dropped"] == 1:',
            "if False:",
            "tape.test_history.History.test_overflow_on_disk_before_drain",
        ),
        (
            "lost in-flight subscription refresh",
            "polywitness.tape.feed",
            "Feed._reader",
            "s.refresh.update(s.wanted)",
            "s.refresh.update(s.wanted & s.sent)",
            "tape.test_feed.Streaming.test_overflow_during_subscribe",
        ),
    ]
)

CASES.extend(
    [
        (
            "arbitrary payout tie break",
            "polywitness.wallet.forensics",
            "allocate",
            "if len(residual) >= 2:",
            "if False:",
            "wallet.test_invariants.Ledger.test_multiple_matching_payouts",
        ),
        (
            "exact payout comparison",
            "polywitness.wallet.forensics",
            "allocate",
            "<= PAYOUT_TOLERANCE",
            "<= 1e-9",
            "wallet.test_invariants.Ledger.test_payout_tolerance",
        ),
        (
            "fractional share noise",
            "polywitness.wallet.forensics",
            "allocate",
            "split = reportable_shares(remaining)",
            "split = remaining > 0",
            "wallet.test_invariants.Ledger.test_fractional_allocation_ignores_roundoff",
        ),
    ]
)

CASES.append(
    (
        "timer hides dirty transition",
        "polywitness.tape.core",
        "Tape.move",
        "history.changes[-1][1] if history.changes else serving_state(book, t)",
        "serving_state(book, t)",
        "tape.test_replay.Playback.test_timer_journal_transition",
    )
)

CASES.append(
    (
        "request owns cold catalogue scan",
        "polywitness.tape.client",
        "Recording.get",
        "self.ensure_index()",
        "self.index()",
        "test_web.LocalPage.test_cold_catalogue_outlives_request",
    )
)

CASES.extend(
    [
        (
            "decode every following row",
            "polywitness.tape.recorder",
            "read",
            "if ORDINARY.fullmatch(line) or (len(line) <= 1024 and PRICE.fullmatch(line)):",
            "if False:",
            "tape.test_recorder.Writing.test_gap_scan_fast_and_fallback_paths",
        ),
        (
            "ignore archived gap index",
            "polywitness.tape.replay",
            "load_gaps",
            "index = json.loads(gap_path(path).read_bytes())",
            "raise ValueError",
            "tape.test_replay.Playback.test_archived_gap_index",
        ),
    ]
)

CASES.extend(
    [
        (
            "unbounded oversized drain",
            "polywitness.mcp.server",
            "drain_line",
            "remaining = MAX_DRAIN - consumed",
            "remaining = sys.maxsize",
            "test_mcp.Stdio.test_total_drain_limit",
        ),
        (
            "unmatched serialization error",
            "polywitness.mcp.server",
            "run",
            "error(identifier, -32603",
            "error(None, -32603",
            "test_mcp.Stdio.test_unserializable_result",
        ),
        (
            "unguarded result serialization",
            "polywitness.mcp.server",
            "run",
            "except Exception:",
            "except OSError:",
            "test_mcp.Stdio.test_unserializable_result",
        ),
    ]
)

CASES.extend(
    [
        (
            "escaped label admitted to reserve",
            "polywitness.tape.core",
            "resolution_targets",
            "targets = set()",
            r'targets = {("asset", "1")} if "\\u" in str(raw) else set()',
            "tape.test_history.History.test_escaped_frame_cap",
        ),
        (
            "unbounded resolution reserve",
            "polywitness.tape.core",
            "Tape.submit",
            "self.queued_frames >= cap + RESOLUTION_RESERVE",
            "False",
            "tape.test_history.History.test_resolution_flood",
        ),
        (
            "match a resolution by a substring of its asset ids",
            "polywitness.tape.core",
            "Tape.frame",
            "ids = resolution_ids(event)",
            'ids = event.get("assets_ids") or event.get("asset_ids") or []',
            "tape.test_history.History.test_malformed_resolution_ids",
        ),
        (
            "accept a mixed list of resolution asset ids",
            "polywitness.tape.core",
            "resolution_ids",
            " and all(isinstance(asset, str) for asset in ids)",
            "",
            "tape.test_history.History.test_malformed_resolution_ids",
        ),
        (
            "let a malformed resolution use the queue reserve via its market",
            "polywitness.tape.core",
            "resolution_targets",
            "if ids is None:\n            continue",
            "if ids is None:\n            ids = []",
            "tape.test_history.History.test_malformed_resolution_at_capacity",
        ),
    ]
)

CASES.extend(
    [
        (
            "unchanged segment metadata",
            "polywitness.tape.recorder",
            "stamp",
            ", stat.st_ino, change_time(path, stat)",
            ", 0, 0",
            "tape.test_replay.Playback.test_rewritten_archive",
        ),
        (
            "unchecked gap rows",
            "polywitness.tape.replay",
            "load_gaps",
            'or index["gaps_sha256"] != gap_digest(gaps)',
            "",
            "tape.test_replay.Playback.test_edited_gap_index",
        ),
    ]
)

CASES.append(
    (
        "header inactivity timeout only",
        "polywitness.http",
        "Urllib.request",
        "active = sock",
        "active = None",
        "test_web.LocalPage.test_trickle_header",
    )
)

CASES.append(
    (
        "unbounded abandoned workers",
        "polywitness.web.server",
        "Dashboard.__init__",
        "self.running = threading.BoundedSemaphore(8)",
        "self.running = threading.BoundedSemaphore(16)",
        "test_web.LocalPage.test_static_page_after_slow_lookups",
    )
)


CASES.extend(
    [
        (
            "unlimited receive stamp lead",
            "polywitness.tape.core",
            "Tape.query_time",
            "fence + 1 > wall + MAX_LEAD_MS",
            "False",
            "tape.test_history.History.test_frozen_clock_fence",
        ),
        (
            "premature UTC hour",
            "polywitness.tape.core",
            "Tape.query_time",
            "(fence + 1) // HOUR > wall // HOUR",
            "False",
            "tape.test_history.History.test_frozen_clock_fence",
        ),
        (
            "hidden recent trades",
            "polywitness.tape.api",
            "API.get",
            'params.get("to", now)',
            'params.get("to", tape.clock())',
            "tape.test_history.History.test_frozen_clock_fence",
        ),
    ]
)

CASES.append(
    (
        "skip malformed event suffix",
        "polywitness.tape.recorder",
        "read",
        "if ORDINARY.fullmatch(line) or (len(line) <= 1024 and PRICE.fullmatch(line)):",
        """if b'"type":"event",' in line or ORDINARY.fullmatch(line) """
        "or (len(line) <= 1024 and PRICE.fullmatch(line)):",
        "tape.test_replay.Playback.test_malformed_following_hour",
    )
)

CASES.extend(
    [
        (
            "poisoned catalogue future",
            "polywitness.tape.client",
            "Recording._failed",
            "self.loading = None",
            "pass",
            "tape.test_api.Queries.test_catalogue_start_failure",
        ),
        (
            "catalogue lock held during start",
            "polywitness.tape.client",
            "Recording.ensure_index",
            "worker.start()",
            "with self.lock: worker.start()",
            "tape.test_api.Queries.test_catalogue_waiter_during_failed_start",
        ),
        (
            "mismatched tool exception",
            "polywitness.mcp.server",
            "respond",
            "error(identifier, -32603",
            "error(None, -32603",
            "test_mcp.Stdio.test_tool_exception_id",
        ),
        (
            "contradictory sole payout",
            "polywitness.wallet.forensics",
            "allocate",
            "if len(residual) == 1:",
            "if False:",
            "wallet.test_invariants.Ledger.test_sole_leg_price_conflict",
        ),
        (
            "ignore zero price on named payout",
            "polywitness.wallet.forensics",
            "allocate",
            "prices.get((cid, label)) == 0",
            "False",
            "wallet.test_invariants.Ledger.test_sole_leg_price_conflict",
        ),
        (
            "discard timed-out gap rebuild",
            "polywitness.tape.replay",
            "Replay.rebuild",
            "if ready.done() and ready.exception() is not None:",
            "if True:",
            "tape.test_replay.Playback.test_shared_gap_rebuild",
        ),
        (
            "reuse scan of superseded segment",
            "polywitness.tape.replay",
            "Replay.rebuild",
            "if self.pending is not None and self.pending[0] != key:",
            "if False:",
            "tape.test_replay.Playback.test_segment_change_during_rebuild",
        ),
        (
            "retry a worker shortage as a read error",
            "polywitness.tape.replay",
            "start_scan",
            "raise busy from exc",
            'raise OSError("gap scan could not start") from exc',
            "tape.test_replay.Playback.test_rebuild_retry_after_start_failure",
        ),
    ]
)


CASES.extend(
    [
        (
            "skip worthless shares",
            "polywitness.wallet.forensics",
            "audit",
            'cash["payouts"] += amount',
            'if not amount: continue\n                cash["payouts"] += amount',
            "wallet.test_invariants.Ledger.test_zero_redeem_loss",
        ),
        (
            "overdraw worthless shares",
            "polywitness.wallet.forensics",
            "allocate",
            "if amount == 0:",
            "if False:",
            "wallet.test_invariants.Ledger.test_zero_redeem_excess",
        ),
    ]
)

CASES.append(
    (
        "omit implied trade fees",
        "polywitness.wallet.forensics",
        "ImpliedFees.add",
        "self.estimate = estimate",
        "pass",
        "wallet.test_invariants.Fees.test_implied_trade_fees",
    )
)

CASES.append(
    (
        "unknown drop across sessions",
        "polywitness.tape.core",
        "Tape._overflow",
        "affected = book.session == session",
        "affected = True",
        "tape.test_history.History.test_oversized_session_scope",
    )
)

CASES.append(
    (
        "trust unverified middle of archived hour",
        "polywitness.tape.recorder",
        "verified_gaps",
        'if index.get("sha256") != digest.hexdigest():',
        'if index.get("sha256") != digest.hexdigest():\n        return index["gaps"]',
        "tape.test_replay.Playback.test_rewritten_middle",
    )
)

CASES.append(
    (
        "verify archived hour per reader",
        "polywitness.tape.replay",
        "claim_scan",
        "if key in _archives:",
        "if False:",
        "tape.test_replay.Playback.test_archive_verification_shared",
    )
)

CASES.append(
    (
        "resolver holds dispatch past deadline",
        "polywitness.http",
        "resolve",
        "shared.result(timeout=max(0, expires - time.monotonic()))",
        "shared.result()",
        "test_web.LocalPage.test_stalled_resolution",
    )
)

CASES.extend(
    [
        (
            "history routes bypass receive fence",
            "polywitness.tape.api",
            "API.get",
            "now = tape.query_time()",
            'now = tape.query_time() if route == "book" else tape.clock()',
            "tape.test_history.History.test_shared_route_fence",
        ),
        (
            "stamp before replay answer hit",
            "polywitness.tape.replay",
            "Replay.lookup",
            "if cached and unchanged(self.root, cached[0]):",
            "if cached and source_at(self.root, t, observed) and unchanged(self.root, cached[0]):",
            "tape.test_replay.Playback.test_answer_before_stamps",
        ),
        (
            "keep answer after following hour disappears",
            "polywitness.tape.replay",
            "Replay.lookup",
            "if cached and unchanged(self.root, cached[0]):",
            "if cached:",
            "tape.test_replay.Playback.test_answer_before_stamps",
        ),
    ]
)


CASES.append(
    (
        "trust an old completion flag",
        "polywitness.wallet.verify",
        "verified_snapshot",
        'meta.get("walk", WALK_VERSION) < WALK_VERSION',
        "False",
        "wallet.test_recovery.Recovery.test_walk_four",
    )
)


CASES.append(
    (
        "trust rehashed sidecar gaps",
        "polywitness.tape.recorder",
        "verified_gaps",
        'elif index["gaps"] != rebuilt:',
        'elif index["gaps"] != rebuilt:\n        return index["gaps"]',
        "tape.test_replay.Playback.test_rehashed_gap_index",
    )
)

CASES.append(
    (
        "forget failed archive verification",
        "polywitness.tape.replay",
        "scan_gaps",
        "ready.set_result(result)",
        "if result.error:\n            with _archive_lock:\n                _archives.pop(key, None)\n        ready.set_result(result)",
        "tape.test_replay.Playback.test_corrupt_archive_shared",
    )
)

CASES.append(
    (
        "retain every archived identity",
        "polywitness.tape.replay",
        "claim_scan",
        "if len(_archives) >= ARCHIVE_LIMIT:",
        "if False:",
        "tape.test_replay.Playback.test_archive_lru",
    )
)

CASES.append(
    (
        "repeat gap extraction on access time touch",
        "polywitness.tape.replay",
        "archive_index",
        "if prior and prior.digest",
        "if False and prior.digest",
        "tape.test_replay.Playback.test_archive_access_time",
    )
)

CASES.append(
    (
        "estimate fees on rejected trades",
        "polywitness.wallet.forensics",
        "audit",
        "fee_posture = posture(accepted, metadata, default_fee_rate, implied=implied)",
        "fee_posture = posture(accepted, metadata, default_fee_rate)\n"
        "    for row in rows:\n"
        "        implied.add(row)",
        "wallet.test_invariants.Fees.test_rejected_trades",
    )
)

CASES.append(
    (
        "estimate fees beyond the price range",
        "polywitness.wallet.forensics",
        "implied_fee",
        "or not 0 <= price <= 1",
        "",
        "wallet.test_invariants.Fees.test_rejected_trades",
    )
)

CASES.append(
    (
        "leave unverified rows after first walk shifts",
        "polywitness.wallet.collector",
        "collect_locked",
        "if initial:",
        "if False:",
        "wallet.test_collector.Collection.test_failed_first_walk",
    )
)

CASES.append(
    (
        "retry other addresses after timeout",
        "polywitness.http",
        "Urllib.request",
        "except TimeoutError:\n                    raise\n                except OSError as exc:",
        "except OSError as exc:",
        "test_http.HTTP.test_connect_stops_at_deadline",
    )
)

CASES.append(
    (
        "unbounded TCP connect",
        "polywitness.http",
        "Urllib.request",
        "sock.settimeout(remaining())\n                    sock.connect(address)",
        "sock.connect(address)",
        "test_http.HTTP.test_connect_and_handshake_budgets",
    )
)

CASES.append(
    (
        "unbounded TLS handshake",
        "polywitness.http",
        "Urllib.request",
        "sock.settimeout(remaining())\n                sock.do_handshake()",
        "sock.do_handshake()",
        "test_http.HTTP.test_connect_and_handshake_budgets",
    )
)

CASES.append(
    (
        "report a moved segment as corrupt",
        "polywitness.tape.replay",
        "unchanged",
        "except FileNotFoundError:",
        "except FileNotFoundError:\n            raise",
        "tape.test_replay.Playback.test_removed_between_stat_and_open",
    )
)

CASES.append(
    (
        "lose the metadata error code",
        "polywitness.tape.recorder",
        "change_time",
        "ctypes.WinError(ctypes.get_last_error())",
        "ctypes.WinError()",
        "tape.test_replay.Playback.test_windows_metadata_error",
    )
)


CASES.append(
    (
        "permit overlapping wallet writers",
        "polywitness.wallet.collector",
        "collect",
        "with exclusive(root):",
        "if True:",
        "wallet.test_collector.Collection.test_overlapping_collectors",
    )
)

CASES.append(
    (
        "trust edited history bytes",
        "polywitness.wallet.verify",
        "verified_snapshot",
        "elif complete and endpoint in mismatches",
        "elif False and complete and endpoint in mismatches",
        "wallet.test_collector.Collection.test_stored_history_mismatch",
    )
)

CASES.append(
    (
        "post unbounded cash and share values",
        "polywitness.wallet.forensics",
        "audit",
        'row[field] = numeric(row[field], exact=field == "size")',
        "row[field] = float(row[field])",
        "wallet.test_invariants.FiniteReceipts.test_cash_rows",
    )
)

CASES.append(
    (
        "post an overflowing redemption ratio",
        "polywitness.wallet.forensics",
        "allocate",
        "if not math.isfinite(unit):",
        "if False:",
        "wallet.test_invariants.FiniteReceipts.test_redeem_overflow",
    )
)

CASES.append(
    (
        "expose nonfinite totals",
        "polywitness.wallet.forensics",
        "audit",
        "return finite_result(result)",
        "return result",
        "wallet.test_invariants.FiniteReceipts.test_final_pass",
    )
)

CASES.append(
    (
        "rescan a broken requested archive",
        "polywitness.tape.replay",
        "archive_rows",
        "if result.error:\n            raise ValueError(result.error)\n        yield from read(path, deadline=deadline, prices=prices)",
        "yield from read(path, deadline=deadline, prices=prices)",
        "tape.test_replay.Playback.test_corrupt_archived_hours",
    )
)

CASES.append(
    (
        "forget deflate errors in archived gaps",
        "polywitness.tape.replay",
        "scan_gaps",
        "except DECODE_ERRORS as exc:",
        "except (ValueError, EOFError, gzip.BadGzipFile) as exc:",
        "tape.test_replay.Playback.test_corrupt_archived_hours",
    )
)

CASES.append(
    (
        "remove the stored line cap",
        "polywitness.tape.recorder",
        "read",
        "if len(line) > MAX_LINE:",
        "if False:",
        "tape.test_replay.Playback.test_line_bound_digest",
    )
)

CASES.append(
    (
        "decode before checking expiry",
        "polywitness.tape.recorder",
        "read",
        "if deadline is not None and time.monotonic() >= deadline:",
        "if False:",
        "tape.test_replay.Playback.test_expiry_before_decode",
    )
)


CASES.append(
    (
        "miss timer shutdown on the only address",
        "polywitness.http",
        "Urllib.request",
        "or interrupted.is_set()",
        "",
        "test_http.HTTP.test_final_address_interruption",
    )
)

CASES.append(
    (
        "construct a socket outside address fallback",
        "polywitness.http",
        "Urllib.request",
        "try:\n                    sock = socket.socket(family, kind, protocol)",
        "sock = socket.socket(family, kind, protocol)\n                try:",
        "test_http.HTTP.test_address_fallback",
    )
)

CASES.append(
    (
        "trust a legacy walk version",
        "polywitness.wallet.collector",
        "checkpoint_data",
        'meta.get("walk") != WALK_VERSION',
        "False",
        "wallet.test_collector.Collection.test_legacy_receipt",
    )
)

CASES.append(
    (
        "skip the retry on an archival sharing violation",
        "polywitness.tape.replay",
        "Replay.at",
        "retried_io = False",
        "retried_io = True",
        "tape.test_replay.Playback.test_archive_sharing_violation",
    )
)

CASES.append(
    (
        "fail cold lookup during archival",
        "polywitness.tape.replay",
        "source_at",
        "except FileNotFoundError:",
        "except FileNotFoundError:\n        raise",
        "tape.test_replay.Playback.test_cold_archive_move",
    )
)


CASES.append(
    (
        "reuse positions after restarting history",
        "polywitness.wallet.collector",
        "snapshot",
        "rows = list(by_token.values())",
        "rows = read(root.parent, endpoint, list(by_token.values()))",
        "wallet.test_snapshot.Snapshots.test_shifted_positions",
    )
)

CASES.append(
    (
        "count cached markets as replies",
        "polywitness.wallet.collector",
        "collect_locked",
        "missing = conditions - returned",
        'returned.update(markets.keys() & conditions)\n    progress["count"] = len(returned)\n    missing = conditions - returned',
        "wallet.test_snapshot.Snapshots.test_missing_markets",
    )
)

CASES.append(
    (
        "trust one generation read",
        "polywitness.wallet.verify",
        "read_snapshot",
        "changed = meta != after",
        "changed = False",
        "wallet.test_snapshot.Snapshots.test_generation_change",
    )
)

CASES.append(
    (
        "skip snapshot digests",
        "polywitness.wallet.verify",
        "read_snapshot",
        "mismatches.add(name)",
        "if name in HISTORIES: mismatches.add(name)",
        "wallet.test_snapshot.Snapshots.test_snapshot_integrity",
    )
)

CASES.append(
    (
        "publish changed history bytes",
        "polywitness.wallet.collector",
        "publish",
        "and not unchanged(",
        "and False and not unchanged(",
        "wallet.test_collector.Collection.test_edit_during_comparison",
    )
)

CASES.append(
    (
        "forget corrupt catalogue identity",
        "polywitness.tape.client",
        "Recording._unchanged",
        "stamp(path) == previous",
        "False",
        "test_web.LocalPage.test_corrupt_catalogue",
    )
)

CASES.append(
    (
        "yield malformed rows outside archive scan",
        "polywitness.tape.recorder",
        "read",
        "validate_row(row)",
        "pass",
        "tape.test_replay.Playback.test_corrupt_archived_hours",
    )
)

CASES.append(
    (
        "omit deflate from analysis",
        "polywitness.tape.analyze",
        "analyze",
        "except DECODE_ERRORS as exc:",
        "except (ValueError, KeyError, TypeError, OSError, EOFError) as exc:",
        "tape.test_analyze.Quality.test_invalid_recording",
    )
)


CASES.append(
    (
        "trust malformed endpoint metadata",
        "polywitness.wallet.verify",
        "metadata",
        "if not isinstance(progress, dict):",
        "if False:",
        "wallet.test_snapshot.Snapshots.test_bad_endpoint",
    )
)

CASES.append(
    (
        "omit partial totals scope",
        "polywitness.wallet.verify",
        "verified_snapshot",
        'if not result["complete"]:',
        "if False:",
        "wallet.test_snapshot.Snapshots.test_truncated_totals",
    )
)

CASES.append(
    (
        "hide unreadable snapshots",
        "polywitness.wallet.verify",
        "read_snapshot",
        "snapshots[name] = expected()\n                unreadable.add(name)",
        "snapshots[name] = expected()",
        "wallet.test_snapshot.Snapshots.test_damaged_files",
    )
)

CASES.append(
    (
        "treat a move after stamping as corruption",
        "polywitness.tape.replay",
        "Replay.lookup",
        "raise SegmentMoved from exc",
        "raise",
        "tape.test_replay.Playback.test_move_after_stamp",
    )
)

CASES.append(
    (
        "round numeric strings before range checks",
        "polywitness.wallet.normalize",
        "numeric",
        "if isinstance(value, str):",
        "if False:",
        "wallet.test_invariants.FiniteReceipts.test_string_precision",
    )
)

CASES.append(
    (
        "use a wrong distribution name",
        "tests.test_packaging",
        "content",
        'return (ROOT / name).read_text(encoding="utf8")',
        """text = (ROOT / name).read_text(encoding="utf8")
    if name == "pyproject.toml":
        text = text.replace('name = "polywitness"', 'name = "polywitness-pm"', 1)
    return text""",
        "test_packaging.Package.test_metadata",
    )
)

CASES.append(
    (
        "restore earlier Python requirement",
        "tests.test_packaging",
        "content",
        'return (ROOT / name).read_text(encoding="utf8")',
        'return (ROOT / name).read_text(encoding="utf8").replace(">=3.14",">=3.12")',
        "test_packaging.Package.test_metadata",
    )
)

CASES.append(
    (
        "restore MIT licence classifier",
        "tests.test_packaging",
        "content",
        'return (ROOT / name).read_text(encoding="utf8")',
        'return (ROOT / name).read_text(encoding="utf8").replace('
        """'classifiers = [', 'classifiers = ["License :: OSI Approved :: MIT License",')""",
        "test_packaging.Package.test_metadata",
    )
)

CASES.append(
    (
        "forget observed dependencies on retry",
        "polywitness.tape.replay",
        "Replay.at",
        "for remaining in reversed(range(4)):",
        "for remaining in reversed(range(4)):\n                observed = Observations()",
        "tape.test_replay.Playback.test_three_hour_retry",
    )
)

CASES.append(
    (
        "mislabel repeated archive moves",
        "polywitness.tape.replay",
        "Replay.at",
        'return unavailable(t, "segment_moved")',
        'return unavailable(t, "invalid_recording")',
        "tape.test_replay.Playback.test_repeated_archive_moves",
    )
)

CASES.append(
    (
        "accept retry with a missing hour",
        "polywitness.tape.replay",
        "Replay.lookup",
        "if entry is None:",
        "if False:",
        "tape.test_replay.Playback.test_three_hour_retry",
    )
)

CASES.append(
    (
        "accept sessionless archived events",
        "polywitness.tape.recorder",
        "validate_row",
        'and "session" not in row',
        "and False",
        "tape.test_replay.Playback.test_session_in_both_query_orders",
    )
)

CASES.append(
    (
        "skip trade identity validation",
        "polywitness.tape.recorder",
        "validate_row",
        'and "asset_id" not in event',
        "and False",
        "tape.test_replay.Playback.test_event_exceptions_and_filtered_trade",
    )
)

CASES.append(
    (
        "cache transient catalogue errors",
        "polywitness.tape.client",
        "Recording._read",
        "if transient_read(exc):",
        "if False:",
        "tape.test_replay.Playback.test_transient_catalogue",
    )
)

CASES.append(
    (
        "discard catalogue version diagnostics",
        "polywitness.tape.client",
        "Recording._read",
        "InvalidRecording((path, source[:4]), decode_reason(exc))",
        "InvalidRecording((path, source[:4]))",
        "test_web.LocalPage.test_trade_and_version_errors",
    )
)


CASES.append(
    (
        "reuse stale position prices on market retry",
        "polywitness.wallet.collector",
        "snapshot",
        "by_token[token] = row",
        'by_token[token] = read(root / "old" if (root / "old").exists() else root, endpoint, [row])[0]',
        "wallet.test_snapshot.Snapshots.test_market_retry_refreshes_quotes",
    )
)


CASES.append(
    (
        "hide interrupted market estimates",
        "polywitness.wallet.collector",
        "collect_locked",
        'estimated=sorted(read(root, "markets", {}))',
        "estimated=[]",
        "wallet.test_snapshot.Snapshots.test_interrupted_estimate",
    )
)

CASES.append(
    (
        "reuse a pre-comparison byte count",
        "polywitness.wallet.collector",
        "finish_history",
        "progress.update(compared)",
        'progress.update(sha256=compared["sha256"])',
        "wallet.test_snapshot.Snapshots.test_compared_bytes",
    )
)

CASES.append(
    (
        "ignore edits to dependent snapshots before publication",
        "polywitness.wallet.collector",
        "publish",
        "for name in FILES:",
        "for name in HISTORIES:",
        "wallet.test_snapshot.Snapshots.test_snapshot_edit_before_publication",
    )
)

CASES.append(
    (
        "certify an unverified generation",
        "polywitness.wallet.verify",
        "verified_snapshot",
        'if result["complete"] else None',
        "if True else None",
        "wallet.test_snapshot.Snapshots.test_damage_before_legacy",
    )
)

CASES.append(
    (
        "accept refresh flags on completed endpoints",
        "polywitness.wallet.collector",
        "valid_progress",
        'if progress["complete"] and any(',
        "if False and any(",
        "wallet.test_snapshot.Snapshots.test_endpoint_contract",
    )
)

CASES.append(
    (
        "discard damaged evidence on recovery",
        "polywitness.wallet.collector",
        "recover",
        "evidence = preserve(root, archive)",
        "evidence = archive",
        "wallet.test_recovery.Recovery.test_pending_and_interrupted_recovery",
    )
)

CASES.append(
    (
        "publish an unfinished repair",
        "polywitness.wallet.collector",
        "recover",
        'if not meta["complete"]:',
        "if False:",
        "wallet.test_recovery.Recovery.test_failed_repair",
    )
)

CASES.append(
    (
        "ignore damaged pending history",
        "polywitness.wallet.collector",
        "checkpoint_data",
        'with path.open("rb") as stream:',
        'if path == pending: continue\n                    with path.open("rb") as stream:',
        "wallet.test_recovery.Recovery.test_pending_and_interrupted_recovery",
    )
)

CASES.append(
    (
        "certify a failed recovery",
        "polywitness.wallet.collector",
        "collect",
        "complete=False,\n                generation=None,",
        "complete=True,\n                generation=None,",
        "wallet.test_recovery.Recovery.test_unreadable_local_input",
    )
)

CASES.append(
    (
        "ignore local data when metadata disappears",
        "polywitness.web.server",
        "Dashboard.wallet",
        "if not any(local_files(path)):",
        'if not (path/"meta.json").exists():',
        "wallet.test_recovery.Recovery.test_missing_metadata_dashboard",
    )
)

CASES.append(
    (
        "forget prior gaps during an interrupted cache check",
        "polywitness.tape.replay",
        "Replay.lookup",
        """for hour, gaps in prior.gaps.items():
                observed.record(hour, gaps, partial=True)
            for hour, gaps in prior.full_gaps.items():
                observed.record(hour, gaps, full=True, partial=True)""",
        "pass",
        "tape.test_replay.Playback.test_transient_during_cached_gap_check",
    )
)


CASES.append(
    (
        "fail a published repair on draft cleanup",
        "polywitness.wallet.collector",
        "recover",
        'with suppress(OSError):\n        file_for(work, "meta").unlink()',
        'file_for(work, "meta").unlink()',
        "wallet.test_recovery.Recovery.test_draft_cleanup_after_publication",
    )
)

CASES.append(
    (
        "expose a partial collection marker",
        "polywitness.wallet.collector",
        "publish",
        'generation if meta["complete"] else None',
        "generation",
        "wallet.test_snapshot.Snapshots.test_partial_receipts",
    )
)

CASES.append(
    (
        "omit the marker for partial publications",
        "polywitness.wallet.collector",
        "publish",
        "dict(meta, generation=generation)",
        'dict(meta, generation=generation if meta["complete"] else "")',
        "wallet.test_snapshot.Snapshots.test_partial_reader_retry",
    )
)

CASES.append(
    (
        "skip saved conditions after a history shift",
        "polywitness.wallet.collector",
        "collect_locked",
        "meta[endpoint] = shifted_history(not initial, reason)",
        'meta[endpoint] = shifted_history(not initial, reason)\n                meta["markets"]["estimated"] = []',
        "wallet.test_snapshot.Snapshots.test_saved_quote_after_history_shift",
    )
)

CASES.append(
    (
        "forget a completed gap scan before checking its stamp",
        "polywitness.tape.replay",
        "GapScan.record",
        "observed.record(hour, self.gaps, full=self.full, partial=not self.complete)",
        "if not self.complete:\n            observed.record(hour, self.gaps, full=self.full, partial=True)",
        "tape.test_replay.Playback.test_interrupted_gap_scan",
    )
)

CASES.append(
    (
        "give up after only two attempts",
        "polywitness.tape.replay",
        "Replay.at",
        "reversed(range(4))",
        "reversed(range(2))",
        "tape.test_replay.Playback.test_retry_prefix",
    )
)

CASES.append(
    (
        "complete quote snapshots before histories finish",
        "polywitness.wallet.collector",
        "collect_locked",
        'if not all(meta[name]["complete"] for name in HISTORIES):',
        "if False:",
        "wallet.test_snapshot.Snapshots.test_clean_resume",
    )
)

CASES.append(
    (
        "report temporary archive I/O as corrupt bytes",
        "polywitness.tape.replay",
        "Replay.at",
        "if not transient_read(exc) or",
        "if True or",
        "tape.test_replay.Playback.test_archive_io_retry",
    )
)

CASES.append(
    (
        "let analysis accept a trade without an asset ID",
        "polywitness.tape.recorder",
        "validate_row",
        'if event["kind"] == "last_trade_price" and "asset_id" not in event:',
        "if False:",
        "tape.test_replay.Playback.test_trade_analysis",
    )
)

CASES.append(
    (
        "apply the history page cap to quote snapshots",
        "polywitness.wallet.collector",
        "snapshot",
        "range(SNAPSHOT_PAGE_LIMIT)",
        "range(1)",
        "wallet.test_snapshot.Snapshots.test_capped_quotes",
    )
)

CASES.append(
    (
        "compare an interrupted gap prefix as a complete read",
        "polywitness.tape.replay",
        "GapScan.record",
        "partial=not self.complete",
        "partial=False",
        "tape.test_replay.Playback.test_retry_prefix",
    )
)

CASES.append(
    (
        "report an unsealed live member as corrupt without rechecking its stamp",
        "polywitness.tape.replay",
        "live_gaps",
        "with sealed_read(path, source, sealed), io.BufferedReader(sealed, BLOCK) as stream:",
        "with io.BufferedReader(sealed, BLOCK) as stream:",
        "tape.test_replay.Playback.test_live_decode_retry",
    )
)

CASES.append(
    (
        "report a changed repair marker as damage without rechecking it",
        "polywitness.tape.replay",
        "scan_gaps",
        "with live_read(path, source):",
        "if True:",
        "tape.test_live_prefix.Lookups.test_marker_changed_before_validation",
    )
)

CASES.append(
    (
        "treat a blocked archive read as admission busy",
        "polywitness.tape.replay",
        "Replay.at",
        "except AdmissionBusy:",
        "except BlockingIOError:",
        "tape.test_replay.Playback.test_archive_read_again",
    )
)

CASES.append(
    (
        "mask an inline archive failure for waiting clients",
        "polywitness.tape.replay",
        "archive_rows",
        "interrupted = exc",
        'interrupted = BlockingIOError("archive scan interrupted")',
        "tape.test_replay.Playback.test_shared_archive_failure",
    )
)

CASES.append(
    (
        "evict a verified book on cache hit timeout",
        "polywitness.tape.replay",
        "Replay.lookup",
        "except ReadDeadline:\n            raise\n        except OSError:",
        "except OSError:",
        "tape.test_replay.Playback.test_cached_deadline",
    )
)

CASES.append(
    (
        "label an append during gap indexing as corruption",
        "polywitness.tape.replay",
        "Replay.gap_index",
        "not (gaps.view and proven(gaps.view, deadline)):\n                raise SegmentMoved(path)",
        'not (gaps.view and proven(gaps.view, deadline)):\n                raise ValueError("segment changed during indexing")',
        "tape.test_live_prefix.Lookups.test_gap_scan_prefix_proved",
    )
)

CASES.append(
    (
        "restart the replay deadline on each attempt",
        "polywitness.tape.replay",
        "Replay.at",
        "for remaining in reversed(range(4)):",
        "for remaining in reversed(range(4)):\n                deadline = time.monotonic() + time_left(self.timeout)",
        "tape.test_replay.Playback.test_retry_deadline",
    )
)

CASES.append(
    (
        "defer completed gap evidence until the stamp matches",
        "polywitness.tape.replay",
        "Replay.gap_index",
        """gaps = self.rebuild(key, hour, deadline, observed)
        check(deadline)
        # A live hour may grow during the scan. Its scanned prefix must
        # still hold the same bytes.
        if with_pending(path, stamp(path)) != source:
            if not (gaps.view and proven(gaps.view, deadline)):
                raise SegmentMoved(path)""",
        """completed = []
        class Staged:
            def record(self, when, rows, *, full, partial):
                if partial:
                    observed.record(when, rows, full=full, partial=True)
                else:
                    completed.append((when, rows, full))
        gaps = self.rebuild(key, hour, deadline, Staged())
        check(deadline)
        # A live hour may grow during the scan. Its scanned prefix must
        # still hold the same bytes.
        if with_pending(path, stamp(path)) != source:
            if not (gaps.view and proven(gaps.view, deadline)):
                raise SegmentMoved(path)
        for when, rows, full in completed:
            observed.record(when, rows, full=full)""",
        "tape.test_replay.Playback.test_interrupted_gap_scan",
    )
)

CASES.append(
    (
        "reject a complete gap append",
        "polywitness.tape.replay",
        "Observations.record",
        "if gaps[: len(prior)] != prior:",
        "if hour in evidence and (gaps[: len(prior)] if partial else gaps) != prior:",
        "tape.test_replay.Playback.test_sealed_gap_change",
    )
)

CASES.append(
    (
        "retry row processing when the live stamp changes",
        "polywitness.tape.replay",
        "reconstruct",
        "with closing(recording_rows(",
        "with live_read(*key), closing(recording_rows(",
        "tape.test_replay.Playback.test_live_processing_error",
    )
)

CASES.append(
    (
        "ignore the archive leader gaps before reconstructing",
        "polywitness.tape.replay",
        "archive_rows",
        "result = ready.receive(hour, deadline, observed)",
        "result = ready.result(timeout=max(0, deadline - time.monotonic()))",
        "tape.test_replay.Playback.test_shared_archive_gap",
    )
)

CASES.append(
    (
        "bypass the read retry on an operating system timeout",
        "polywitness.tape.replay",
        "Replay.at",
        "(FileNotFoundError, ReadDeadline)",
        "(FileNotFoundError, TimeoutError)",
        "tape.test_replay.Playback.test_file_timeout",
    )
)

CASES.append(
    (
        "certify repeated positions across snapshot pages",
        "polywitness.wallet.collector",
        "snapshot",
        "if not descending and clock <= (by_token[token].get(clock_field) or 0):",
        "if False:",
        "wallet.test_snapshot.Snapshots.test_repeated_clock",
    )
)

CASES.append(
    (
        "defer saving the snapshot ceiling until publication",
        "polywitness.wallet.collector",
        "snapshot",
        'progress["reason"] = "snapshot_page_limit"\n        save(root, "meta", meta)',
        'progress["reason"] = "snapshot_page_limit"',
        "wallet.test_snapshot.Snapshots.test_limit_before_closed_failure",
    )
)

CASES.append(
    (
        "allow a 1001st snapshot page",
        "polywitness.wallet.collector",
        "snapshot",
        "range(SNAPSHOT_PAGE_LIMIT)",
        "range(SNAPSHOT_PAGE_LIMIT + 1)",
        "wallet.test_snapshot.Snapshots.test_snapshot_page_boundary",
    )
)

CASES.append(
    (
        "forget EOF when the archive stamp changes",
        "polywitness.tape.replay",
        "GapScan.record",
        "partial=not self.complete",
        "partial=not self.complete or self.exception() is not None",
        "tape.test_replay.Playback.test_eof_rollback",
    )
)

CASES.append(
    (
        "refuse a prior hour skipped after a checkpoint append",
        "polywitness.tape.replay",
        "Replay.lookup",
        "sources[hour] if hour in sources else locate(self.root, hour)",
        "sources.get(hour)",
        "tape.test_replay.Playback.test_new_anchor_after_prior",
    )
)

CASES.append(
    (
        "hide a gap conflict behind a recording boundary",
        "polywitness.tape.replay",
        "Replay.lookup",
        'if observed.inconsistent and result.get("reason") in ("aged_out", "beyond_recording"):',
        "if False:",
        "tape.test_replay.Playback.test_conflict_diagnostic",
    )
)


CASES.extend(
    [
        (
            "omit start on cursor pages",
            "polywitness.wallet.client",
            "query",
            'params["start"] = 1',
            'if cursor is None: params["start"] = 1',
            "wallet.test_client.Client.test_history",
        ),
        (
            "drop transfers",
            "polywitness.wallet.client",
            "query",
            ', exclude_deposits_withdrawals="false"',
            "",
            "wallet.test_client.Client.test_filters",
        ),
        (
            "omit maker fills",
            "polywitness.wallet.client",
            "query",
            'params["taker_only"] = "false"',
            "pass",
            "wallet.test_client.Client.test_filters",
        ),
        (
            "bound position clocks",
            "polywitness.wallet.client",
            "query",
            'status="CLOSED"',
            'status="CLOSED", end=100',
            "wallet.test_client.Client.test_positions",
        ),
        (
            "omit archived positions",
            "polywitness.wallet.client",
            "query",
            ', include_archived="true"',
            "",
            "wallet.test_client.Client.test_positions",
        ),
        (
            "accept a contradictory page",
            "polywitness.wallet.client",
            "page_envelope",
            'more = pagination["has_more"]',
            'more = pagination["next_cursor"] is not None',
            "wallet.test_client.Client.test_envelope",
        ),
        (
            "misclassify invalid queries",
            "polywitness.wallet.client",
            "PolymarketClient.page",
            'isinstance(detail, dict) and detail.get("error") == "invalid cursor"',
            "True",
            "wallet.test_client.Client.test_refused",
        ),
        (
            "skip connection retries",
            "polywitness.wallet.client",
            "PolymarketClient.get",
            "except OSError:",
            "except Offline:",
            "wallet.test_client.Client.test_retry",
        ),
        (
            "retry offline requests",
            "polywitness.wallet.client",
            "PolymarketClient.get",
            "except Offline:",
            "except ValueError:",
            "wallet.test_client.Client.test_retry",
        ),
        (
            "ignore the request deadline",
            "polywitness.wallet.client",
            "PolymarketClient.get",
            "if timeout is not None:",
            "if False:",
            "wallet.test_client.Client.test_retry",
        ),
        (
            "keep unranked zero",
            "polywitness.wallet.client",
            "PolymarketClient.summary",
            'rank(board.get("rank_pnl"))',
            'board.get("rank_pnl")',
            "wallet.test_client.Client.test_summary",
        ),
        (
            "switch PnL source",
            "polywitness.wallet.client",
            "PolymarketClient.summary",
            'stats.get("all_time_pnl")',
            'windows["all"]["pnl"]',
            "wallet.test_client.Client.test_summary",
        ),
        (
            "use old series format",
            "polywitness.wallet.client",
            "PolymarketClient.summary",
            '.get("points")',
            '.get("p")',
            "wallet.test_client.Client.test_summary",
        ),
        (
            "mislabel markets traded",
            "polywitness.wallet.client",
            "PolymarketClient.summary",
            "markets_traded=",
            "trades=",
            "wallet.test_client.Client.test_summary",
        ),
        (
            "ignore tool cursor",
            "polywitness.mcp.tools",
            "Tools.invoke",
            'args.get("cursor")',
            "None",
            "test_mcp.Stdio.test_cursor",
        ),
    ]
)

CASES.extend(
    [
        (
            "restore v1 condition alias",
            "polywitness.wallet.normalize",
            "normalize",
            'row.get("condition_id")',
            'row.get("condition_id",row.get("conditionId"))',
            "wallet.test_invariants.Ledger.test_wire_names",
        ),
        (
            "prefer old trade key",
            "polywitness.wallet.forensics",
            "audit",
            'raw.get("condition_id")',
            'raw.get("conditionId",raw.get("condition_id"))',
            "wallet.test_invariants.Ledger.test_wire_names",
        ),
        (
            "order redeems by token",
            "polywitness.wallet.forensics",
            "order",
            'k != "token_id"',
            "True",
            "wallet.test_invariants.Ledger.test_redeem_order",
        ),
        (
            "use old position value",
            "polywitness.wallet.forensics",
            "catalog",
            'row.get("current_value")',
            'row.get("currentValue")',
            "wallet.test_invariants.Ledger.test_worthless",
        ),
        (
            "use old position price",
            "polywitness.wallet.forensics",
            "catalog",
            'row.get("current_price")',
            'row.get("outcomePrice")',
            "wallet.test_invariants.Ledger.test_worthless",
        ),
    ]
)

CASES.extend(
    [
        (
            "ignore saved cursor",
            "polywitness.wallet.collector",
            "history",
            'progress["limit"], progress["cursor"], progress["seek"]',
            'progress["limit"], None, progress["seek"]',
            "wallet.test_collector.Collection.test_cursor_checkpoint",
        ),
        (
            "keep uncheckpointed tail",
            "polywitness.wallet.collector",
            "history",
            'stream.truncate(progress["bytes"])',
            "pass",
            "wallet.test_collector.Collection.test_append_crash",
        ),
        (
            "unbound head check",
            "polywitness.wallet.collector",
            "head_check",
            'fetch(min(width, remaining), cursor, progress["end"])',
            "fetch(min(width, remaining), cursor, None)",
            "wallet.test_collector.Collection.test_constant_growth",
        ),
        (
            "demand complete last tie",
            "polywitness.wallet.collector",
            "head_check",
            "keys <= saved",
            "keys == saved",
            "wallet.test_collector.Collection.test_head_boundary",
        ),
        (
            "ignore head multiplicity",
            "polywitness.wallet.collector",
            "head_check",
            "keys <= saved",
            "keys.keys() <= saved.keys()",
            "wallet.test_collector.Collection.test_head_boundary",
        ),
        (
            "truncate the head check to the walk width",
            "polywitness.wallet.collector",
            "head_check",
            'PAGE_MAX if progress["limit"] != PAGE_MAX',
            'progress["limit"] if progress["limit"] != PAGE_MAX',
            "wallet.test_collector.Collection.test_head_boundary",
        ),
        (
            "miss a vanished tail",
            "polywitness.wallet.collector",
            "head_check",
            "tail is not None and (cursor is None or tail[0] > previous)",
            "False",
            "wallet.test_collector.Collection.test_head_changes",
        ),
        (
            "skip history order",
            "polywitness.wallet.collector",
            "history_page",
            "(previous is not None and ts > previous)",
            "False",
            "wallet.test_collector.Collection.test_order",
        ),
        (
            "skip history window",
            "polywitness.wallet.collector",
            "history_page",
            "not 1 <= ts <= seek",
            "False",
            "wallet.test_collector.Collection.test_future",
        ),
        (
            "keep partial boundary second",
            "polywitness.wallet.collector",
            "reanchor",
            "<= seek",
            "< seek",
            "wallet.test_collector.Collection.test_refused",
        ),
        (
            "keep original window after re-anchor",
            "polywitness.wallet.collector",
            "history",
            'progress["cursor"], progress["seek"]',
            'progress["cursor"], progress["end"]',
            "wallet.test_collector.Collection.test_refused",
        ),
        (
            "retry a refused tie indefinitely",
            "polywitness.wallet.collector",
            "history",
            "if refused == boundary:",
            "if False:",
            "wallet.test_collector.Collection.test_refused",
        ),
        (
            "include a sibling wallet",
            "polywitness.wallet.collector",
            "belongs",
            "normalize_address(wallet) == address",
            "True",
            "wallet.test_collector.Collection.test_account",
        ),
        (
            "accept a missing wallet",
            "polywitness.wallet.collector",
            "belongs",
            "if not isinstance(wallet, str):\n        raise UnknownWallet",
            "if not isinstance(wallet, str): return True",
            "wallet.test_collector.Collection.test_unknown_wallet",
        ),
        (
            "allow a sibling-only ledger",
            "polywitness.wallet.collector",
            "history",
            'endpoint == "activity" and not progress["count"]',
            'False and not progress["count"]',
            "wallet.test_collector.Collection.test_foreign_only",
        ),
        (
            "abandon a sibling-only head",
            "polywitness.wallet.collector",
            "head_check",
            "if cursor is None or (newest is not None and previous < newest):",
            "if True:",
            "wallet.test_collector.Collection.test_foreign_head",
        ),
        (
            "deduplicate identical rows",
            "polywitness.wallet.collector",
            "history_page",
            "if belongs(row, address):",
            "if belongs(row, address) and normalize(row) not in kept:",
            "wallet.test_collector.Collection.test_identical_boundary",
        ),
        (
            "restart both histories",
            "polywitness.wallet.collector",
            "collect_locked",
            'refresh = meta.get("complete", False)',
            'refresh = meta.get("complete", False) or any(meta.get(n, {}).get("reason") == "history_shifted" for n in HISTORIES)',
            "wallet.test_collector.Collection.test_completed_endpoint_resume",
        ),
        (
            "recompute the pinned end",
            "polywitness.wallet.collector",
            "history",
            "remaining = max_pages",
            'progress["end"] = int(time.time()) - WINDOW_LAG\n    remaining = max_pages',
            "wallet.test_collector.Collection.test_window",
        ),
        (
            "omit the indexing delay",
            "polywitness.wallet.collector",
            "history",
            "int(time.time()) - WINDOW_LAG",
            "int(time.time())",
            "wallet.test_collector.Collection.test_window",
        ),
        (
            "certify before checking the head",
            "polywitness.wallet.collector",
            "history",
            "for attempt in range(2):",
            'progress["complete"] = True\n    checkpoint()\n    for attempt in range(2):',
            "wallet.test_collector.Collection.test_interruption_sweep",
        ),
        (
            "ignore the wallet in head comparisons",
            "polywitness.wallet.collector",
            "identity",
            '"proxy_wallet",',
            "",
            "wallet.test_collector.Collection.test_identity",
        ),
        (
            "omit token from head comparisons",
            "polywitness.wallet.collector",
            "identity",
            '"token_id",',
            "",
            "wallet.test_collector.Collection.test_head_changes",
        ),
        (
            "treat a profile edit as a history change",
            "polywitness.wallet.collector",
            "identity",
            "for field in fields",
            'for field in (*fields,"name")',
            "wallet.test_collector.Collection.test_three_page_tie",
        ),
        (
            "keep first position price",
            "polywitness.wallet.collector",
            "snapshot",
            "del by_token[token]",
            "continue",
            "wallet.test_snapshot.Snapshots.test_moved_position",
        ),
        (
            "reject a moved token",
            "polywitness.wallet.collector",
            "snapshot",
            "if token in by_token:",
            'if token in by_token:\n                    progress["reason"]="snapshot_shifted"\n                    break',
            "wallet.test_snapshot.Snapshots.test_moved_position",
        ),
        (
            "accept decreasing position clocks",
            "polywitness.wallet.collector",
            "snapshot",
            "if previous is not None and (",
            "if False and (",
            "wallet.test_snapshot.Snapshots.test_snapshot_order",
        ),
        (
            "compare zero clocks",
            "polywitness.wallet.collector",
            "snapshot",
            "if clock or not ordinary:",
            "if True:",
            "wallet.test_snapshot.Snapshots.test_zero_clock",
        ),
        (
            "accept a missing token",
            "polywitness.wallet.collector",
            "snapshot",
            "if not isinstance(token, str) or not token:",
            "if False:",
            "wallet.test_snapshot.Snapshots.test_missing_token",
        ),
        (
            "deduplicate closed rows",
            "polywitness.wallet.collector",
            "snapshot",
            "token = row.get(key)",
            'token = row.get("condition_id" if endpoint == "closed_positions" else "token_id")',
            "wallet.test_snapshot.Snapshots.test_distinct_snapshot_rows",
        ),
        (
            "ignore a refused snapshot cursor",
            "polywitness.wallet.collector",
            "snapshot",
            'progress["reason"] = "cursor_refused"',
            'progress["reason"] = "snapshot_shifted"',
            "wallet.test_snapshot.Snapshots.test_snapshot_refused",
        ),
        (
            "page by moving position values",
            "polywitness.wallet.client",
            "query",
            'sort_by="TIMESTAMP", sort_direction="ASC"',
            'sort_by="CURRENT_VALUE", sort_direction="DESC"',
            "wallet.test_snapshot.Snapshots.test_value_sort",
        ),
        (
            "prefer Gamma to position marks",
            "polywitness.wallet.forensics",
            "catalog",
            "elif price is not None:",
            "elif price is not None and (cid,name) not in prices:",
            "wallet.test_snapshot.Snapshots.test_price",
        ),
        (
            "ignore dust without a position",
            "polywitness.wallet.forensics",
            "audit",
            "price = prices.get((cid, name))",
            "price = prices.get((cid, name)) if shares >= 0.1 else None",
            "wallet.test_snapshot.Snapshots.test_dust",
        ),
        (
            "omit receipt window",
            "polywitness.wallet.verify",
            "verified_snapshot",
            '("end", "excluded", "repeated", "zero_clock")',
            '("excluded", "repeated", "zero_clock")',
            "wallet.test_collector.Collection.test_constant_growth",
        ),
        (
            "omit reason count",
            "polywitness.wallet.verify",
            "verified_snapshot",
            'count=coverage[endpoint]["count"]',
            "count=0",
            "wallet.test_snapshot.Snapshots.test_repeated_clock",
        ),
        (
            "restore the small page ceiling",
            "polywitness.config",
            "_value",
            '"page_size": 1000',
            '"page_size": 500',
            "test_config.Settings.test_wallet_pages",
        ),
    ]
)

CASES.extend(
    [
        (
            "ignore draft prefix hash",
            "polywitness.wallet.collector",
            "checkpoint_data",
            'or digest.hexdigest() != progress["draft_sha256"]',
            "",
            "wallet.test_collector.Collection.test_checkpoint_prefix",
        ),
        (
            "ignore draft prefix count",
            "polywitness.wallet.collector",
            "checkpoint_data",
            'count != progress["count"]',
            "False",
            "wallet.test_collector.Collection.test_checkpoint_prefix",
        ),
        (
            "reuse an invalid cursor checkpoint",
            "polywitness.wallet.collector",
            "valid_progress",
            "or not cursor or last is None",
            "or last is None",
            "wallet.test_collector.Collection.test_checkpoint_prefix",
        ),
        (
            "accept edits beyond the head",
            "polywitness.wallet.collector",
            "head_check",
            'or digest.hexdigest() != progress["draft_sha256"]',
            "",
            "wallet.test_collector.Collection.test_edited_tail",
        ),
        (
            "repeat a finished page after interruption",
            "polywitness.wallet.collector",
            "history",
            'not progress["pages"]',
            'not progress["pages"] or remaining == max_pages',
            "wallet.test_collector.Collection.test_terminal_resume",
        ),
        (
            "mark a second head refusal as a shift",
            "polywitness.wallet.collector",
            "history",
            'if progress["last_ts"] is None:',
            "if True:",
            "wallet.test_collector.Collection.test_head_cursor_refused",
        ),
    ]
)

CASES.extend(
    [
        (
            "skip yield income",
            "polywitness.wallet.forensics",
            "audit",
            "if line := cash_line(row):",
            'if (line := cash_line(row)) and kind != "YIELD":',
            "wallet.test_invariants.Ledger.test_separate_cash",
        ),
        (
            "include deposits in floor",
            "polywitness.wallet.forensics",
            "audit",
            'floor = cash["payouts"]',
            'floor = cash["deposits"] + cash["payouts"]',
            "wallet.test_invariants.Ledger.test_separate_cash",
        ),
        (
            "include transfers in volume",
            "polywitness.wallet.forensics",
            "audit",
            "volume = sum(",
            'volume = cash["withdrawals"] + sum(',
            "wallet.test_invariants.Ledger.test_separate_cash",
        ),
        (
            "assume missing cash is zero",
            "polywitness.wallet.forensics",
            "audit",
            'posted = row["usdc_size"]',
            'posted = row.get("usdc_size", 0)',
            "wallet.test_invariants.Ledger.test_invalid_cash",
        ),
        (
            "count outgoing tips",
            "polywitness.wallet.forensics",
            "audit",
            'kind == "TIP" and row.get("side") != "IN"',
            "False",
            "wallet.test_invariants.Ledger.test_outgoing_tip",
        ),
        (
            "model directional splits as splits",
            "polywitness.wallet.forensics",
            "audit",
            'cid, kind = row["condition_id"], row["type"]',
            'cid, kind = row["condition_id"], row["type"]\n        if kind=="DIRECTIONAL_SPLIT": kind=row["type"]="SPLIT"',
            "wallet.test_invariants.Ledger.test_unsupported",
        ),
        (
            "exclude other conditionless rows",
            "polywitness.wallet.forensics",
            "audit",
            "if not cid:",
            "if False:",
            "wallet.test_invariants.Ledger.test_unsupported",
        ),
        (
            "keep trades on unsupported conditions",
            "polywitness.wallet.forensics",
            "audit",
            "if cid in unsupported:",
            "if cid in conversions:",
            "wallet.test_invariants.Ledger.test_unsupported",
        ),
        (
            "lose invalid rows in excluded cash",
            "polywitness.wallet.forensics",
            "audit",
            "if invalid[cid] or any",
            "if False or any",
            "wallet.test_invariants.Ledger.test_unsupported",
        ),
        (
            "omit cash exclusions",
            "polywitness.wallet.report",
            "markdown",
            "{key} (outside the nets)",
            "{key}",
            "wallet.test_invariants.Ledger.test_cash_report",
        ),
        (
            "omit the pinned history window",
            "polywitness.wallet.report",
            "markdown",
            "five minutes before the walk began",
            "at collection time",
            "wallet.test_invariants.Ledger.test_cash_report",
        ),
    ]
)

CASES.extend(
    [
        (
            "show oldest activity",
            "polywitness.wallet.ledger",
            "newest_first",
            "sorted(activity, key=timestamp, reverse=True)",
            "sorted(activity, key=timestamp)",
            "test_web.LocalPage.test_newest_activity",
        ),
        (
            "sort boolean clocks as integers",
            "polywitness.wallet.ledger",
            "timestamp",
            "type(value) is int",
            "isinstance(value,int)",
            "test_web.LocalPage.test_newest_activity",
        ),
    ]
)

CASES.extend(
    [
        (
            "ignore explicit activity filter",
            "polywitness.wallet.client",
            "query",
            'params["type"] = activity_type',
            "pass",
            "wallet.test_client.Client.test_filters",
        ),
        (
            "accept a stagnant cursor",
            "polywitness.wallet.client",
            "page_envelope",
            "if following is not None and following == cursor:",
            "if False:",
            "wallet.test_client.Client.test_envelope",
        ),
        (
            "accept an empty continuing page",
            "polywitness.wallet.client",
            "page_envelope",
            "not rows",
            "False",
            "wallet.test_client.Client.test_envelope",
        ),
        (
            "accept a numeric continuation flag",
            "polywitness.wallet.client",
            "page_envelope",
            "type(more) is not bool",
            "False",
            "wallet.test_client.Client.test_envelope",
        ),
        (
            "omit profile join date fallback",
            "polywitness.wallet.client",
            "PolymarketClient.summary",
            'stats.get("join_date")',
            "None",
            "wallet.test_client.Client.test_summary",
        ),
        (
            "read obsolete summary amounts",
            "polywitness.wallet.client",
            "PolymarketClient.summary",
            'row.get("current_value")',
            'row.get("currentValue")',
            "wallet.test_client.Client.test_summary",
        ),
        (
            "read obsolete unrealized PnL",
            "polywitness.wallet.client",
            "PolymarketClient.summary",
            'row.get("unrealized_pnl")',
            'row.get("cashPnl")',
            "wallet.test_client.Client.test_summary",
        ),
        (
            "use collection sort for summary",
            "polywitness.wallet.client",
            "PolymarketClient.summary",
            'sort_by="CURRENT_VALUE"',
            'sort_by="TIMESTAMP"',
            "wallet.test_client.Client.test_summary",
        ),
        (
            "omit monthly points",
            "polywitness.wallet.client",
            "PolymarketClient.summary",
            "pnl_series_1m=month",
            "pnl_series_1m=None",
            "wallet.test_client.Client.test_summary",
        ),
        (
            "trust boolean timestamps",
            "polywitness.wallet.collector",
            "history_page",
            "type(ts) is not int",
            "not isinstance(ts, int)",
            "wallet.test_collector.Collection.test_order",
        ),
        (
            "trust boolean position clocks",
            "polywitness.wallet.collector",
            "snapshot",
            "type(clock) is not int",
            "not isinstance(clock, int)",
            "wallet.test_snapshot.Snapshots.test_snapshot_order",
        ),
        (
            "publish the old demo walk",
            "polywitness.demo.generate",
            "wallet",
            '"walk": WALK_VERSION',
            '"walk": 3',
            "wallet.test_verify.Receipts.test_cli",
        ),
        (
            "pass oversized page requests through MCP",
            "polywitness.mcp.tools",
            "Tools.invoke",
            'min(args.get("limit", 50), 200)',
            'args.get("limit", 50)',
            "test_mcp.Stdio.test_cursor",
        ),
        (
            "lose sibling counts",
            "polywitness.wallet.collector",
            "history",
            'progress["excluded"] + len(raw) - len(kept)',
            'progress["excluded"]',
            "wallet.test_collector.Collection.test_account",
        ),
        (
            "skip new position clock counts",
            "polywitness.wallet.collector",
            "snapshot",
            'progress["zero_clock"] += 1',
            "pass",
            "wallet.test_snapshot.Snapshots.test_zero_clock",
        ),
        (
            "drop a refreshed position counter",
            "polywitness.wallet.collector",
            "snapshot",
            'progress["repeated"] += 1',
            "pass",
            "wallet.test_snapshot.Snapshots.test_moved_position",
        ),
    ]
)

CASES.append(
    (
        "ignore combo flag changes",
        "polywitness.wallet.collector",
        "identity",
        'row.get("is_combo") is True',
        "False",
        "wallet.test_collector.Collection.test_combo_flag_change_at_head",
    )
)

CASES.append(
    (
        "look up conversion-only IDs as conditions",
        "polywitness.wallet.collector",
        "collect_locked",
        'or str(row.get("type", "")).upper() != "CONVERSION"',
        "or True",
        "wallet.test_collector.Collection.test_conversion_market_coverage",
    )
)

CASES.append(
    (
        "drop cash lines on excluded conditions",
        "polywitness.wallet.forensics",
        "audit",
        "if line := cash_line(row):",
        "if (line := cash_line(row)) and cid not in unsupported:",
        "wallet.test_invariants.Ledger.test_cash_on_excluded_condition",
    )
)

CASES.append(
    (
        "give a conditionless conversion an exclusion key",
        "polywitness.wallet.forensics",
        "audit",
        "if not cid:",
        'if not cid and kind != "CONVERSION":',
        "wallet.test_invariants.Ledger.test_conversion_without_condition",
    )
)

CASES.append(
    (
        "stop the head check within its newest second",
        "polywitness.wallet.collector",
        "head_check",
        "if cursor is None or (newest is not None and previous < newest):",
        "if head or cursor is None:",
        "wallet.test_collector.Collection.test_head_checks_a_complete_second",
    )
)

CASES.append(
    (
        "accept an empty history continuation",
        "polywitness.wallet.collector",
        "collect_locked",
        "if (cursor is not None or following is not None) and not rows:",
        "if False:",
        "wallet.test_collector.Collection.test_empty_history_continuation",
    )
)

CASES.append(
    (
        "accept repeated closed tokens with the same clock",
        "polywitness.wallet.collector",
        "snapshot",
        "if token in by_token:",
        'if token in by_token and endpoint != "closed_positions":',
        "wallet.test_snapshot.Snapshots.test_closed_cross_page_shift",
    )
)

CASES.append(
    (
        "adopt edited draft bytes during re-anchoring",
        "polywitness.wallet.collector",
        "reanchor",
        'if actual.hexdigest() != progress["draft_sha256"]:',
        "if False:",
        "wallet.test_collector.Collection.test_reanchor_checks_entire_draft",
    )
)

CASES.append(
    (
        "recount sibling rows when re-anchoring",
        "polywitness.wallet.collector",
        "reanchor",
        'progress["excluded"] - progress.get("boundary_excluded", 0)',
        'progress["excluded"]',
        "wallet.test_collector.Collection.test_siblings_count_once_after_refused_cursors",
    )
)

CASES.append(
    (
        "allow a head cursor cycle",
        "polywitness.wallet.collector",
        "head_check",
        "if cursor in seen:",
        "if False:",
        "wallet.test_collector.Collection.test_head_cursor_limits",
    )
)

CASES.append(
    (
        "require a pending file after checked history was promoted",
        "polywitness.wallet.collector",
        "checkpoint_data",
        "actual = fingerprint(pending) if pending.exists() else baseline_actual",
        "actual = fingerprint(pending)",
        "wallet.test_collector.Collection.test_history_promotion_checkpoint",
    )
)

CASES.append(
    (
        "bypass the page envelope in summary",
        "polywitness.wallet.client",
        "PolymarketClient.summary",
        "positions, _ = page_envelope(preview, preview_limit)",
        'positions = preview["data"] or {}',
        "wallet.test_client.Client.test_summary_page_envelope",
    )
)

CASES.append(
    (
        "accept more rows than a page requested",
        "polywitness.wallet.client",
        "page_envelope",
        "or len(rows) > limit",
        "",
        "wallet.test_client.Client.test_page_rejects_oversized_reply",
    )
)

CASES.append(
    (
        "accept malformed market rows",
        "polywitness.wallet.client",
        "PolymarketClient.markets",
        'if not isinstance(row, dict) or not isinstance(row.get("conditionId"), str):',
        "if False:",
        "wallet.test_client.Client.test_malformed_market_reply",
    )
)

CASES.append(
    (
        "accept floating-point walk versions in verify",
        "polywitness.wallet.verify",
        "metadata",
        'or ("walk" in meta and type(meta["walk"]) is not int)',
        "",
        "wallet.test_verify.Receipts.test_walk_version_requires_integer",
    )
)

CASES.append(
    (
        "report floating share residue as a warning",
        "polywitness.wallet.forensics",
        "reportable_shares",
        "return Decimal(str(residue)) >= SHARE_INCREMENT",
        "return residue > 1e-9",
        "wallet.test_invariants.Ledger.test_submicroshare_diagnostics",
    )
)

CASES.append(
    (
        "accept a timestamp restart without its boundary",
        "polywitness.wallet.collector",
        "history",
        'if progress.get("reason") == "cursor_refused" and (',
        "if False and (",
        "wallet.test_collector.Collection.test_restart_requires_boundary_on_raw_page",
    )
)

CASES.extend(
    [
        (
            "accept a main walk cursor cycle",
            "polywitness.wallet.collector",
            "history",
            "if position in seen:",
            "if False:",
            "wallet.test_collector.Collection.test_repeated_walk_positions",
        ),
        (
            "propagate an immediate main walk cursor repeat",
            "polywitness.wallet.collector",
            "history",
            "except CursorRepeated as exc:",
            "except HistoryShifted as exc:",
            "wallet.test_collector.Collection.test_repeated_walk_positions",
        ),
        (
            "carry cursor digests into a timestamp restart",
            "polywitness.wallet.collector",
            "history",
            "seen.clear()",
            "pass",
            "wallet.test_collector.Collection.test_restarted_walk_can_reuse_cursor",
        ),
        (
            "load unchecked cursor digests",
            "polywitness.wallet.collector",
            "valid_progress",
            'if "cursor_digests" in progress:',
            "if False:",
            "wallet.test_collector.Collection.test_cursor_digest_checkpoint_validation",
        ),
    ]
)

CASES.extend(
    [
        (
            "promote bytes that fail the checked history digest",
            "polywitness.wallet.collector",
            "finish_history",
            'if digest != compared["sha256"]:',
            "if False:",
            "wallet.test_collector.Collection.test_refresh_draft_changes_before_replacement",
        ),
        (
            "propagate a missing history draft during promotion",
            "polywitness.wallet.collector",
            "finish_history",
            "except FileNotFoundError as exc:",
            "except FileExistsError as exc:",
            "wallet.test_collector.Collection.test_refresh_draft_changes_before_replacement",
        ),
        (
            "promote the mutable history draft after checking the copy",
            "polywitness.wallet.collector",
            "finish_history",
            "checked.replace(baseline)",
            "path.replace(baseline)",
            "wallet.test_collector.Collection.test_refresh_replacement_uses_checked_bytes",
        ),
    ]
)

CASES.append(
    (
        "cap the confirming history read at a fixed thousand pages",
        "polywitness.wallet.collector",
        "head_check",
        "while remaining > 0:",
        "for _ in range(SNAPSHOT_PAGE_LIMIT):",
        "wallet.test_collector.Collection.test_head_reaches_wallet_after_thousand_sibling_pages",
    )
)

CASES.extend(
    [
        (
            "include sibling wallet positions in the summary",
            "polywitness.wallet.client",
            "PolymarketClient.summary",
            "if wallet == address:",
            "if True:",
            "wallet.test_client.Client.test_summary_filters_position_wallets",
        ),
        (
            "omit the summary position exclusion count",
            "polywitness.wallet.client",
            "PolymarketClient.summary",
            "            open_positions_preview_excluded=len(positions) - len(owned),\n",
            "",
            "wallet.test_client.Client.test_summary_filters_position_wallets",
        ),
    ]
)

CASES.extend(
    [
        (
            "overwrite a conflicting duplicate market",
            "polywitness.wallet.client",
            "PolymarketClient.markets",
            "if previous is not None and (",
            "if False and (",
            "wallet.test_client.Client.test_conflicting_market_replies",
        ),
        (
            "treat different market JSON value types as equal",
            "polywitness.wallet.client",
            "PolymarketClient.markets",
            "json.dumps(previous, sort_keys=True) != json.dumps(row, sort_keys=True)",
            "previous != row",
            "wallet.test_client.Client.test_conflicting_market_replies",
        ),
    ]
)

CASES.extend(
    [
        (
            "ignore measured combo page sizes",
            "polywitness.wallet.client",
            "query",
            "min(limit, COMBO_PAGE[endpoint])",
            "limit",
            "wallet.test_client.Client.test_combo_routes",
        ),
        (
            "lose closed combos",
            "polywitness.wallet.client",
            "query",
            "updated_after=0",
            "updated_before=0",
            "wallet.test_client.Client.test_combo_routes",
        ),
        (
            "accept oversized combo snapshot",
            "polywitness.wallet.client",
            "PolymarketClient.page",
            'params["limit"]',
            "limit",
            "wallet.test_client.Client.test_combo_routes",
        ),
        (
            "accept ambiguous events",
            "polywitness.wallet.client",
            "PolymarketClient.events",
            "or len(rows) != 1",
            "",
            "wallet.test_client.Client.test_events",
        ),
        (
            "accept another event slug",
            "polywitness.wallet.client",
            "PolymarketClient.events",
            'or rows[0].get("slug") != slug',
            "",
            "wallet.test_client.Client.test_events",
        ),
        (
            "accept non-text outcomes",
            "polywitness.wallet.client",
            "PolymarketClient.events",
            "isinstance(s, str)",
            "True",
            "wallet.test_client.Client.test_events",
        ),
        (
            "skip event condition normalization",
            "polywitness.wallet.client",
            "PolymarketClient.events",
            '["conditionId"].lower()',
            '["conditionId"]',
            "wallet.test_client.Client.test_events",
        ),
    ]
)

CASES.extend(
    [
        (
            "resume a walk four draft",
            "polywitness.wallet.collector",
            "checkpoint_data",
            'meta.get("walk") != WALK_VERSION',
            "False",
            "wallet.test_collector.Collection.test_old_exclusion_checkpoints",
        ),
        (
            "skip event limit",
            "polywitness.wallet.collector",
            "collect_events",
            "if len(slugs) > EVENT_LIMIT:",
            "if False:",
            "wallet.test_collector.Collection.test_event_walk",
        ),
        (
            "certify absent events",
            "polywitness.wallet.collector",
            "collect_events",
            "complete=not missing",
            "complete=True",
            "wallet.test_collector.Collection.test_event_walk",
        ),
        (
            "skip conversion slugs",
            "polywitness.wallet.collector",
            "collect_locked",
            "slugs.add(slug)",
            "pass",
            "wallet.test_collector.Collection.test_event_walk",
        ),
        (
            "omit event snapshot digest",
            "polywitness.wallet.collector",
            "collect_events",
            'progress.update(save(root, "events", events))',
            'save(root, "events", events)',
            "wallet.test_collector.Collection.test_walk_files",
        ),
    ]
)

CASES.extend(
    [
        (
            "reverse combo block order",
            "polywitness.wallet.collector",
            "snapshot",
            "clock > previous if descending",
            "clock < previous if descending",
            "wallet.test_snapshot.Snapshots.test_combo_order",
        ),
        (
            "trust duplicate feed ids",
            "polywitness.wallet.collector",
            "snapshot",
            "if identifier in seen_ids:",
            "if False:",
            "wallet.test_snapshot.Snapshots.test_combo_order",
        ),
        (
            "lose combo log index",
            "polywitness.wallet.collector",
            "snapshot",
            "clock = (clock, int(suffix))",
            "clock = (clock, 0)",
            "wallet.test_snapshot.Snapshots.test_combo_order",
        ),
        (
            "accept absent combo position id",
            "polywitness.wallet.collector",
            "snapshot",
            "or not combo.strip()",
            "",
            "wallet.test_snapshot.Snapshots.test_combo_order",
        ),
        (
            "ignore combo zero timestamp",
            "polywitness.wallet.collector",
            "snapshot",
            "if clock or not ordinary:",
            "if clock:",
            "wallet.test_snapshot.Snapshots.test_combo_order",
        ),
        (
            "keep sibling combo rows",
            "polywitness.wallet.collector",
            "snapshot",
            "if not belongs(raw, address):",
            "if not belongs(raw, address) and ordinary:",
            "wallet.test_snapshot.Snapshots.test_combo_snapshot_scope",
        ),
        (
            "accept empty combo continuation",
            "polywitness.wallet.collector",
            "snapshot",
            "if continuing and not page:",
            "if False:",
            "wallet.test_snapshot.Snapshots.test_combo_snapshot_scope",
        ),
    ]
)

CASES.extend(
    [
        (
            "C1 trust a mismatched market id",
            "polywitness.wallet.conversion",
            "check_event",
            "ids == {market_id}",
            "True",
            "wallet.test_invariants.Conversions.test_identity_and_questions",
        ),
        (
            "C1 share a conversion id between slugs",
            "polywitness.wallet.conversion",
            "check_event",
            "identity = unique and",
            "identity =",
            "wallet.test_invariants.Conversions.test_identity_and_questions",
        ),
        (
            "C2 accept one question",
            "polywitness.wallet.conversion",
            "check_event",
            "n >= 2",
            "n >= 1",
            "wallet.test_invariants.Conversions.test_identity_and_questions",
        ),
        (
            "C2 accept nonbinary markets",
            "polywitness.wallet.conversion",
            "check_event",
            "and binary and",
            "and",
            "wallet.test_invariants.Conversions.test_identity_and_questions",
        ),
        (
            "C3 allow excess releases",
            "polywitness.wallet.conversion",
            "check_event",
            "1 <= k <= n",
            "1 <= k",
            "wallet.test_invariants.Conversions.test_release",
        ),
        (
            "C3 widen the release tolerance",
            "polywitness.wallet.conversion",
            "check_event",
            'max(Decimal("0.01"),',
            'max(Decimal("0.05"),',
            "wallet.test_invariants.Conversions.test_release",
        ),
        (
            "C4 suppress an imbalanced question",
            "polywitness.wallet.conversion",
            "check_event",
            "abs(burned + minted - amount) <= t",
            "True",
            "wallet.test_invariants.Conversions.test_conservation",
        ),
        (
            "C5 omit the mint and burn bounds",
            "polywitness.wallet.conversion",
            "check_event",
            "all(-t <= v <= amount + t for v in balances)",
            "True",
            "wallet.test_invariants.Conversions.test_conservation",
        ),
        (
            "C6 accept incorrect release from balances",
            "polywitness.wallet.conversion",
            "check_event",
            "abs(release - released) <= total_limit",
            "True",
            "wallet.test_invariants.Conversions.test_conservation",
        ),
        (
            "C7 ignore activity outside the event",
            "polywitness.wallet.conversion",
            "check_event",
            "touched | outside | conflicts",
            "touched | conflicts",
            "wallet.test_invariants.Conversions.test_isolation",
        ),
        (
            "C7 ignore placeholder positions",
            "polywitness.wallet.conversion",
            "holdings",
            "touched.add(cid)",
            "pass",
            "wallet.test_invariants.Conversions.test_isolation",
        ),
        (
            "C8 accept conflicting positions",
            "polywitness.wallet.conversion",
            "holdings",
            'abs(size - held) > Decimal("1e-9")',
            "False",
            "wallet.test_invariants.Conversions.test_rows",
        ),
        (
            "C8 certify invalid outcomes",
            "polywitness.wallet.conversion",
            "check_event",
            '"C8", not bad',
            '"C8", True',
            "wallet.test_invariants.Conversions.test_rows",
        ),
        (
            "C9 overlook unsupported activity",
            "polywitness.wallet.conversion",
            "check_event",
            '"C9", not unsupported',
            '"C9", True',
            "wallet.test_invariants.Conversions.test_rows",
        ),
        (
            "prefer stale position",
            "polywitness.wallet.conversion",
            "holdings",
            "if prior >= clock:",
            "if prior <= clock:",
            "wallet.test_invariants.Conversions.test_rows",
        ),
        (
            "double count release",
            "polywitness.wallet.conversion",
            "check_event",
            "conversion_releases=float(released)",
            "conversion_releases=2 * float(released)",
            "wallet.test_invariants.Conversions.test_accounted",
        ),
    ]
)

CASES.extend(
    [
        (
            "ignore conversion certification",
            "polywitness.wallet.forensics",
            "audit",
            '{"activity", "positions", "closed_positions", "events"} <= certified',
            "True",
            "wallet.test_invariants.Conversions.test_scope",
        ),
        (
            "restore cross-event basis",
            "polywitness.wallet.forensics",
            "audit",
            "result.update(realized=None, unrealized=None, share_weighted_net=None)",
            "pass",
            "wallet.test_invariants.Conversions.test_event_cash_and_ordinary",
        ),
        (
            "compare converted cash to ordinary basis",
            "polywitness.wallet.forensics",
            "audit",
            "if abs(signed_delta(ordinary_net, weighted))",
            "if abs(signed_delta(net, weighted))",
            "wallet.test_invariants.Conversions.test_event_cash_and_ordinary",
        ),
        (
            "ignore converted marks",
            "polywitness.wallet.forensics",
            "audit",
            'mark += e["mark"]',
            "pass",
            "wallet.test_invariants.Conversions.test_accounted",
        ),
        (
            "replay trades of failed events",
            "polywitness.wallet.forensics",
            "audit",
            "| unknown.keys() | converted.excluded",
            "| unknown.keys()",
            "wallet.test_invariants.Conversions.test_conservation",
        ),
    ]
)

CASES.extend(
    [
        (
            "certify a changed event file",
            "polywitness.wallet.verify",
            "verified_snapshot",
            'coverage.items() if value["complete"]',
            'coverage.items() if value["complete"] or name == "events"',
            "wallet.test_verify.Receipts.test_converted_receipts",
        ),
    ]
)

CASES.extend(
    [
        (
            "K1 admit unsupported combo activity",
            "polywitness.wallet.combos",
            "check",
            'kind not in ("TRADE", "REDEEM")',
            "False",
            "wallet.test_invariants.Combos.test_failure",
        ),
        (
            "K1 omit main combo validation",
            "polywitness.wallet.combos",
            "check",
            "id(row) not in valid",
            "False",
            "wallet.test_invariants.Combos.test_failure",
        ),
        (
            "K1 allow a missing token on another purchase",
            "polywitness.wallet.combos",
            "reconcile",
            "if token.conditions & missing:",
            "if False:",
            "wallet.test_invariants.Combos.test_independent_tokens",
        ),
        (
            "K1 accept conflicting combo conditions",
            "polywitness.wallet.combos",
            "reconcile",
            "len(token.conditions) > 1",
            "False",
            "wallet.test_invariants.Combos.test_failure",
        ),
        (
            "K2 accept combo merges",
            "polywitness.wallet.combos",
            "check",
            'kind not in ("SPLIT", "REDEEM")',
            "False",
            "wallet.test_invariants.Combos.test_failure",
        ),
        (
            "K2 count late combo cash",
            "polywitness.wallet.combos",
            "check",
            "stamp > end",
            "False",
            "wallet.test_invariants.Combos.test_failure",
        ),
        (
            "K3 waive main presence",
            "polywitness.wallet.combos",
            "check",
            "if not token.main:",
            "if False:",
            "wallet.test_invariants.Combos.test_failure",
        ),
        (
            "K3 waive combo presence",
            "polywitness.wallet.combos",
            "check",
            "if not token.feed:",
            "if False:",
            "wallet.test_invariants.Combos.test_failure",
        ),
        (
            "K4 allow a main only redemption",
            "polywitness.wallet.combos",
            "check",
            "if not feed:",
            "if False:",
            "wallet.test_invariants.Combos.test_redemption_checks",
        ),
        (
            "K4 ignore redemption counts",
            "polywitness.wallet.combos",
            "check",
            "len(main) != len(feed)",
            "False",
            "wallet.test_invariants.Combos.test_redemption_checks",
        ),
        (
            "K4 exceed the cent tolerance",
            "polywitness.wallet.combos",
            "check",
            '> Decimal("0.01")',
            '> Decimal("0.03")',
            "wallet.test_invariants.Combos.test_redemption_checks",
        ),
        (
            "K4 infer zero redemptions",
            "polywitness.wallet.combos",
            "check",
            "if amount <= 0:",
            "if False:",
            "wallet.test_invariants.Combos.test_redemption_checks",
        ),
        (
            "K4 omit inferred shares",
            "polywitness.wallet.combos",
            "check",
            "redeemed += Decimal(str(amount))",
            "pass",
            "wallet.test_invariants.Combos.test_sales_and_redemptions",
        ),
        (
            "K4 lose transaction normalization",
            "polywitness.wallet.combos",
            "transaction",
            "value.lower()",
            "value",
            "wallet.test_invariants.Combos.test_sales_and_redemptions",
        ),
        (
            "K5 ignore held shares",
            "polywitness.wallet.combos",
            "check",
            "if abs(residual - held) > tolerance:",
            "if False:",
            "wallet.test_invariants.Combos.test_redemption_checks",
        ),
        (
            "K5 mark unresolved combos",
            "polywitness.wallet.combos",
            "check",
            'if status in ("RESOLVED_WIN", "RESOLVED_LOSS"):',
            "if True:",
            "wallet.test_invariants.Combos.test_marks",
        ),
        (
            "process combo sales before purchases",
            "polywitness.wallet.combos",
            "check",
            "token.operations.sort(key=lambda op: order(op[3]))",
            "pass",
            "wallet.test_invariants.Combos.test_sales_and_redemptions",
        ),
    ]
)

CASES.extend(
    [
        (
            "certify combos without both snapshots",
            "polywitness.wallet.forensics",
            "audit",
            '{"activity", "combo_activity", "combo_positions"} <= certified',
            "True",
            "wallet.test_invariants.Combos.test_certification",
        ),
        (
            "accept boolean combo cutoff",
            "polywitness.wallet.forensics",
            "audit",
            "type(\n        activity_end\n    ) is int",
            "isinstance(activity_end,int)",
            "wallet.test_invariants.Combos.test_certification",
        ),
        (
            "omit open combo basis",
            "polywitness.wallet.forensics",
            "audit",
            'combo_summary["open_entry_cost"] += lot.basis',
            "pass",
            "wallet.test_invariants.Combos.test_marks",
        ),
        (
            "include combo fees in posture",
            "polywitness.wallet.forensics",
            "audit",
            "posture=fee_posture",
            "posture=posture(\n"
            "            chain(accepted, (row for token in accounted.values()\n"
            '                for kind, _, _, row in token.operations if kind != "REDEEM")),\n'
            "            metadata, default_fee_rate)",
            "wallet.test_invariants.Combos.test_marks",
        ),
    ]
)

CASES.extend(
    [
        (
            "trust a tampered combo position",
            "polywitness.wallet.verify",
            "verified_snapshot",
            'coverage.items() if value["complete"]',
            'coverage.items() if value["complete"] or name == "combo_positions"',
            "wallet.test_verify.Receipts.test_combo_receipts",
        ),
    ]
)

CASES.extend(
    [
        (
            "omit release from the reconciliation table",
            "polywitness.wallet.report",
            "markdown",
            '        "conversion_releases",',
            "",
            "wallet.test_verify.Receipts.test_accounting_markdown",
        ),
        (
            "hide the ordinary subset",
            "polywitness.wallet.report",
            "accounting_sections",
            'if pair := result.get("ordinary_reconciliation"):',
            "if False:",
            "wallet.test_verify.Receipts.test_accounting_markdown",
        ),
        (
            "omit converted event rows",
            "polywitness.wallet.report",
            "accounting_sections",
            'for event in result["converted_events"]:',
            "for event in []:",
            "wallet.test_verify.Receipts.test_accounting_markdown",
        ),
        (
            "hide failed conservation checks",
            "polywitness.wallet.report",
            "accounting_sections",
            "for reason in failed:",
            "for reason in []:",
            "wallet.test_verify.Receipts.test_accounting_markdown",
        ),
        (
            "drop open cost disclosure",
            "polywitness.wallet.report",
            "markdown",
            'if summary := result.get("combo_summary"):',
            "if False:",
            "wallet.test_verify.Receipts.test_accounting_markdown",
        ),
        (
            "hide inferred redemptions",
            "polywitness.wallet.report",
            "accounting_sections",
            'if summary := result.get("combo_summary"):',
            "if False:",
            "wallet.test_verify.Receipts.test_accounting_markdown",
        ),
        (
            "omit excluded token failures",
            "polywitness.wallet.report",
            "markdown",
            'for failure in reason.get("failures", ()):',
            "for failure in []:",
            "wallet.test_verify.Receipts.test_accounting_markdown",
        ),
    ]
)

CASES.extend(
    [
        (
            "hide saved walk version",
            "tests.test_packaging",
            "README.md",
            "walk 5",
            "walk 4",
            "test_packaging.Package.test_accounting_coverage",
        ),
        (
            "leave a pending audit on screen",
            "tests.test_packaging",
            "src/polywitness/web/static/index.html",
            "while (current === inspection)",
            "if (current === inspection)",
            "test_packaging.Package.test_dashboard_order",
        ),
        (
            "retry without a delay",
            "tests.test_packaging",
            "src/polywitness/web/static/index.html",
            "setTimeout(resolve, 1000)",
            "resolve()",
            "test_packaging.Package.test_dashboard_order",
        ),
        (
            "lose wallet header on retry",
            "tests.test_packaging",
            "src/polywitness/web/static/index.html",
            "get('wallet', {}, headers)",
            "get('wallet')",
            "test_packaging.Package.test_dashboard_order",
        ),
    ]
)

CASES.extend(
    [
        (
            "drop a result after timeout",
            "polywitness.web.server",
            "WalletAudits.start",
            "self.ready[path] = answer",
            "pass",
            "test_web.LocalPage.test_slow_audit",
        ),
        (
            "fail to coalesce an active wallet",
            "polywitness.web.server",
            "WalletAudits.start",
            "if path in self.active or len(self.active) >= limit",
            "if len(self.active) >= limit",
            "test_web.LocalPage.test_slow_audit",
        ),
        (
            "send deadline instead of still computing",
            "polywitness.web.server",
            "Page.local_wallet",
            "else COMPUTING, 202)",
            "else COMPUTING, 503)",
            "test_web.LocalPage.test_slow_audit",
        ),
        (
            "reuse an audit under a different fee",
            "polywitness.web.server",
            "WalletAudits.compute",
            "type(cached[0]) is type(fee)\n            and cached[:2] == (fee, state)",
            "cached[1] == state",
            "test_web.LocalPage.test_wallet_cache_key",
        ),
        (
            "ignore edits with restored timestamps",
            "polywitness.wallet.files",
            "fingerprint_folder",
            'hashes.append(hashlib.file_digest(stream, "sha256").digest())',
            "pass",
            "test_web.LocalPage.test_wallet_cache_key",
        ),
        (
            "serve a result after folder changes",
            "polywitness.web.server",
            "WalletAudits.compute",
            "state != fingerprint_folder(path)",
            "False",
            "test_web.LocalPage.test_change_during_audit",
        ),
        (
            "skip the last folder check",
            "polywitness.web.server",
            "Page.local_wallet",
            "state[0] == manifest(path)",
            "True",
            "test_web.LocalPage.test_ready_recheck",
        ),
        (
            "keep a dead job registered",
            "polywitness.web.server",
            "WalletAudits.start",
            "self.active.remove(path)\n                result.set_exception(exc)",
            "pass\n                result.set_exception(exc)",
            "test_web.LocalPage.test_retry_failed_audit",
        ),
        (
            "lose a wallet created during a summary",
            "polywitness.web.server",
            "Lookup.dispatch",
            "data = app.summary(address)\n            if any(local_files(path)):",
            "data = app.summary(address)\n            if False:",
            "test_web.LocalPage.test_wallet_appears_during_summary",
        ),
    ]
)

CASES.extend(
    [
        (
            "allow unbounded wallet workers",
            "polywitness.web.server",
            "WalletAudits.start",
            "len(self.active) >= limit",
            "len(self.active) >= limit + 1",
            "test_web.LocalPage.test_audit_admission",
        ),
        (
            "publish changed fees after verification",
            "polywitness.web.server",
            "WalletAudits.compute",
            "or type(fee) is not type(app.fee)\n            or fee != app.fee",
            "",
            "test_web.LocalPage.test_change_during_audit",
        ),
    ]
)

CASES.extend(
    [
        (
            "miss an exact one-microshare shortfall",
            "polywitness.wallet.forensics",
            "reportable_shares",
            "return Decimal(str(residue)) >= SHARE_INCREMENT",
            "return Decimal(str(residue)) > SHARE_INCREMENT",
            "wallet.test_invariants.Ledger.test_one_microshare_shortfall",
        ),
        (
            "make roundoff eligible for redemption",
            "polywitness.wallet.forensics",
            "allocate",
            "and reportable_shares(lot.available)",
            "and lot.available > 1e-9",
            "wallet.test_invariants.Ledger.test_many_fills_leave_only_one_redeemable_leg",
        ),
    ]
)

CASES.extend(
    [
        (
            "use a page budget for the confirming read",
            "polywitness.wallet.collector",
            "head_check",
            'remaining = progress["count"] + progress["excluded"] + width\n'
            "        while remaining > 0:",
            'walk_capacity = progress["pages"] * progress["limit"]\n'
            "        remaining = walk_capacity + width\n"
            "        for _ in range((walk_capacity + width - 1) // width + 1):",
            "wallet.test_collector.Collection.test_head_reaches_wallet_through_capped_pages",
        ),
        (
            "budget unread rows for the confirming read",
            "polywitness.wallet.collector",
            "head_check",
            'remaining = progress["count"] + progress["excluded"] + width',
            'remaining = progress["pages"] * progress["limit"] + width',
            "wallet.test_collector.Collection.test_head_cursor_limits",
        ),
    ]
)

CASES.extend(
    [
        (
            "ignore token IDs from the combo feeds",
            "polywitness.wallet.forensics",
            "audit",
            " or has_combo_token(row)",
            "",
            "wallet.test_invariants.Combos.test_token_from_either_feed_goes_through_combo_checks",
        ),
        (
            "classify an ordinary condition by a matched combo row's flag",
            "polywitness.wallet.forensics",
            "audit",
            " and feed.exclusive(cid)",
            "",
            "wallet.test_invariants.Combos.test_feed_token_leaves_other_rows_on_the_condition_ordinary",
        ),
        (
            "include matched combo trades in conversion balances",
            "polywitness.wallet.forensics",
            "audit",
            " and not has_combo_token(r)",
            "",
            "wallet.test_invariants.Combos.test_feed_token_stays_in_combo_checks_beside_a_conversion",
        ),
        (
            "discard a matched combo row on a converted condition",
            "polywitness.wallet.forensics",
            "audit",
            'if has_combo_token(row) or row["condition_id"] not in converted.excluded',
            'if row["condition_id"] not in converted.excluded',
            "wallet.test_invariants.Combos.test_feed_token_stays_in_combo_checks_beside_a_conversion",
        ),
    ]
)

CASES.extend(
    [
        (
            "let conversion volume mask an ordinary reconciliation difference",
            "polywitness.wallet.forensics",
            "audit",
            "if abs(signed_delta(ordinary_net, weighted)) > ordinary_tolerance:",
            "if abs(signed_delta(ordinary_net, weighted)) > tolerance:",
            "wallet.test_invariants.Conversions.test_ordinary_check_uses_its_own_volume",
        ),
        (
            "report wallet tolerance for the ordinary reconciliation",
            "polywitness.wallet.report",
            "accounting_sections",
            "amount(pair.get('tolerance', result['tolerance']))",
            "amount(result['tolerance'])",
            "wallet.test_invariants.Conversions.test_ordinary_check_uses_its_own_volume",
        ),
    ]
)

CASES.extend(
    [
        (
            "document closed snapshots as retaining repeated rows",
            "tests.test_packaging",
            "docs/ARCHITECTURE.md",
            "Both OPEN and CLOSED require a nonempty string `token_id`.",
            "Each OPEN `token_id` must be a nonempty string. CLOSED keeps repeated rows.",
            "test_packaging.Package.test_wallet_walk_documentation",
        ),
        (
            "document sibling rows as double-counted on restart",
            "tests.test_packaging",
            "docs/ARCHITECTURE.md",
            "The restart subtracts that second's sibling count before replaying it.",
            "Siblings can be counted again.",
            "test_packaging.Package.test_wallet_walk_documentation",
        ),
        (
            "omit the limit of aggregate conversion checks",
            "tests.test_packaging",
            "README.md",
            "The conservation checks use per-question and per-event totals. "
            "Offsetting errors across individual conversions can pass.",
            "",
            "test_packaging.Package.test_conversion_limits_documentation",
        ),
    ]
)

CASES.append(
    (
        "accept an empty confirming history continuation",
        "polywitness.wallet.collector",
        "collect_locked",
        "if (cursor is not None or following is not None) and not rows:",
        "if (cursor is not None or following is not None) and not rows and width == page_size:",
        "wallet.test_collector.Collection.test_empty_history_continuation",
    )
)

CASES.extend(
    [
        (
            "forget a microshare during credit",
            "polywitness.wallet.forensics",
            "Lot.credit",
            "decimal_shares(shares)",
            "Decimal(float(shares))",
            "wallet.test_accounting.Precision.test_decimal_fills",
        ),
        (
            "accumulate many fills in binary",
            "polywitness.wallet.forensics",
            "Lot.credit",
            "getattr(self, field) + decimal_shares(shares)",
            "Decimal(str(float(getattr(self, field)) + float(shares)))",
            "wallet.test_accounting.Precision.test_many_fills",
        ),
        (
            "cancel ordinary cash against converted cash",
            "polywitness.wallet.forensics",
            "audit",
            'floor += cash["conversion_releases"]',
            'floor += cash["conversion_releases"]\n    ordinary_net = floor - sum(e["floor"] for e in converted.accounted) + mark',
            "wallet.test_accounting.Precision.test_small_ordinary_cash",
        ),
        (
            "exclude the inclusive cent boundary",
            "polywitness.wallet.combos",
            "check",
            '> Decimal("0.01")',
            '>= Decimal("0.01")',
            "wallet.test_accounting.Precision.test_inclusive_combo_limits",
        ),
        (
            "exclude the inclusive share boundary",
            "polywitness.wallet.combos",
            "check",
            "abs(residual - held) > tolerance",
            "abs(residual - held) >= tolerance",
            "wallet.test_accounting.Precision.test_inclusive_combo_limits",
        ),
        (
            "request a market for a certified combo token",
            "polywitness.wallet.collector",
            "collect_locked",
            "identifier not in feed.tokens and not",
            "not",
            "wallet.test_accounting.Classification.test_token_only_market",
        ),
        (
            "suppress ordinary quotes on a mixed condition",
            "polywitness.wallet.collector",
            "collect_locked",
            "cid in combos and feed.exclusive(cid)",
            "cid in combos",
            "wallet.test_accounting.Classification.test_shared_market",
        ),
        (
            "let a trade flag override ordinary activity",
            "polywitness.wallet.forensics",
            "audit",
            "{cid for cid in combo_ids if feed.exclusive(cid)}",
            "set(combo_ids)",
            "wallet.test_accounting.Classification.test_shared_market",
        ),
        (
            "infer a second payout for an ambiguous redemption",
            "polywitness.wallet.combos",
            "FeedIndex.matches",
            "and self.ambiguous(",
            "and False and self.ambiguous(",
            "wallet.test_accounting.Classification.test_ambiguous_redemption",
        ),
        (
            "price ordinary holdings using combo rows",
            "polywitness.wallet.forensics",
            "audit",
            "row for row in positions if not feed.position(row)",
            "row for row in positions",
            "wallet.test_accounting.Classification.test_position_isolation",
        ),
        (
            "count closed combo positions in conversions",
            "polywitness.wallet.forensics",
            "audit",
            "closed_positions if not feed.position(r)",
            "closed_positions",
            "wallet.test_accounting.Classification.test_position_isolation",
        ),
        (
            "route activity using an uncertified feed",
            "polywitness.wallet.forensics",
            "audit",
            "if combo_ready\n",
            "if True\n",
            "wallet.test_accounting.Classification.test_changed_combo_snapshot",
        ),
        (
            "render missing token as a name",
            "polywitness.wallet.report",
            "markdown",
            '"- Unidentified token"',
            '"- Token None"',
            "wallet.test_accounting.Classification.test_blank_token_report",
        ),
        (
            "miss a multi-page cursor cycle",
            "polywitness.wallet.collector",
            "snapshot",
            "if cursor in cursors:",
            "if False:",
            "wallet.test_accounting.Coverage.test_snapshot_cycle",
        ),
        (
            "suppress missing cash on excluded rows",
            "polywitness.wallet.forensics",
            "audit",
            "None\n            if invalid[cid]",
            "0\n            if invalid[cid]",
            "wallet.test_accounting.Coverage.test_missing_cash",
        ),
        (
            "omit the excluded-trades subset",
            "polywitness.wallet.forensics",
            "audit",
            "if excluded_trades:",
            "if False:",
            "wallet.test_accounting.Coverage.test_missing_cash",
        ),
        (
            "hide a material claim difference",
            "polywitness.wallet.verify",
            "verified_snapshot",
            "and beyond(result, exact_claim)",
            "and False",
            "wallet.test_accounting.Coverage.test_claim_difference",
        ),
        (
            "omit the conversion valuation warning",
            "polywitness.wallet.forensics",
            "audit",
            "can differ materially",
            "agrees",
            "wallet.test_accounting.Coverage.test_claim_difference",
        ),
        (
            "hide missing event names",
            "polywitness.wallet.verify",
            "verified_snapshot",
            'if endpoint == "events" and progress.get("missing"):',
            "if False:",
            "wallet.test_accounting.Coverage.test_missing_event",
        ),
    ]
)

CASES.extend(
    [
        (
            "drop the position PnL from summary",
            "tests.test_packaging",
            "src/polywitness/web/static/index.html",
            "pnl?.position_pnl : pnl",
            "pnl : pnl",
            "test_packaging.Package.test_dashboard_order",
        ),
        (
            "attribute every incomplete mark to price",
            "tests.test_packaging",
            "src/polywitness/web/static/index.html",
            "a?.unpriced?.count ?",
            "a?.mark_incomplete ?",
            "test_packaging.Package.test_dashboard_order",
        ),
        (
            "document an old wallet generation",
            "tests.test_packaging",
            "docs/ARCHITECTURE.md",
            "Walk 5 pins",
            "Walk 4 pins",
            "test_packaging.Package.test_wallet_diagnostics",
        ),
        (
            "omit conversion release from the floor",
            "tests.test_packaging",
            "docs/ARCHITECTURE.md",
            "conversion releases",
            "other income",
            "test_packaging.Package.test_wallet_diagnostics",
        ),
        (
            "leave a release placeholder",
            "tests.test_packaging",
            "README.md",
            "## Stdio MCP setup",
            "Measurement placeholder\n## Stdio MCP setup",
            "test_packaging.Package.test_wallet_diagnostics",
        ),
    ]
)

CASES.extend(
    [
        (
            "fail to trim payout transaction hashes",
            "polywitness.wallet.combos",
            "transaction",
            "value = value.strip()",
            "value = value",
            "wallet.test_accounting.Classification.test_partial_payout_identity",
        ),
        (
            "omit the primary trade from the certified token index",
            "polywitness.wallet.combos",
            "FeedIndex.__init__",
            "if token in self.tokens:",
            "if False:",
            "wallet.test_accounting.Classification.test_partial_payout_identity",
        ),
        (
            "omit links when deciding which quotes to collect",
            "polywitness.wallet.collector",
            "collect_locked",
            'feeds["combo_positions"], links',
            'feeds["combo_positions"]',
            "wallet.test_accounting.Classification.test_partial_payout_identity",
        ),
        (
            "discard the link on a redemption with no condition",
            "polywitness.wallet.combos",
            "FeedIndex.__init__",
            "for cid in by_token[token]:",
            "for cid in ():",
            "wallet.test_accounting.Classification.test_partial_payout_identity",
        ),
        (
            "hold a different transaction on the same condition",
            "polywitness.wallet.combos",
            "FeedIndex.ambiguous",
            "tx is None\n            or not tokens",
            "True\n            or not tokens",
            "wallet.test_accounting.Classification.test_separate_payout_is_not_ambiguous",
        ),
        (
            "hold a different condition in the same transaction",
            "polywitness.wallet.combos",
            "FeedIndex.ambiguous",
            "tokens = self.payouts.get(cid)",
            "tokens = self.tokens",
            "wallet.test_accounting.Classification.test_separate_payout_is_not_ambiguous",
        ),
    ]
)

CASES.extend(
    [
        (
            "pass a flagged conversion into fee counts without token evidence",
            "polywitness.wallet.forensics",
            "audit",
            "{id(r) for r in chain(rejected, combo_rows)}",
            "{id(r) for r in rejected}",
            "wallet.test_accounting.Routing.test_flagged_count",
        ),
        (
            "retain the redundant combo warning on a rejected event",
            "polywitness.wallet.forensics",
            "audit",
            "elif combos - converted.excluded or combo_rows:",
            "elif combos or combo_rows:",
            "wallet.test_accounting.Routing.test_flagged_conversion",
        ),
        (
            "round an exact partial redemption debit",
            "polywitness.wallet.forensics",
            "allocate",
            "(name, taken, value)",
            "(name, float(taken), value)",
            "wallet.test_accounting.Routing.test_partial_large_payout",
        ),
        (
            "hide a material unplaced payment in share dust",
            "polywitness.wallet.forensics",
            "allocate",
            "not taken or unit > 1",
            "not taken",
            "wallet.test_accounting.Routing.test_tiny_excess_cash",
        ),
        (
            "omit the normal rounding tail from allocated cash",
            "polywitness.wallet.forensics",
            "allocate",
            "if split else amount",
            "if split else float(taken) * unit",
            "wallet.test_accounting.Routing.test_tiny_excess_cash",
        ),
        (
            "silence the cash-bearing submicroshare warning",
            "polywitness.wallet.forensics",
            "audit",
            '"reason" in details or value or reportable_shares(n)',
            '"reason" in details or reportable_shares(n)',
            "wallet.test_accounting.Routing.test_tiny_excess_cash",
        ),
        (
            "sum unpriced balances in binary",
            "polywitness.wallet.forensics",
            "audit",
            'unpriced["shares"] += shares',
            'unpriced["shares"] = float(unpriced["shares"]) + float(shares)',
            "wallet.test_accounting.Routing.test_unpriced_total",
        ),
        (
            "drop a microshare at the text amount boundary",
            "polywitness.wallet.normalize",
            "numeric",
            "return n if isinstance(n, Decimal) else Decimal(str(n))",
            "return Decimal(str(float(n)))",
            "wallet.test_accounting.Routing.test_text_quantity",
        ),
        (
            "compare conversion cash in binary at the inclusive cent",
            "polywitness.wallet.conversion",
            "check_event",
            "abs(r - expected) <= limit",
            "abs(float(r) - float(expected)) <= float(limit)",
            "wallet.test_accounting.Routing.test_conversion_boundaries",
        ),
        (
            "exclude the exact question tolerance",
            "polywitness.wallet.conversion",
            "check_event",
            "abs(burned + minted - amount) <= t",
            "abs(burned + minted - amount) < t",
            "wallet.test_accounting.Routing.test_conversion_boundaries",
        ),
    ]
)

CASES.extend(
    [
        (
            "quote an ambiguous blank payout again",
            "polywitness.wallet.collector",
            "collect_locked",
            "if not feed.ambiguous(cid, tx)",
            "if True",
            "wallet.test_accounting.FeedIdentity.test_blank_payout_quote",
        ),
        (
            "allow a blank transaction to evade collision detection",
            "polywitness.wallet.combos",
            "FeedIndex.ambiguous",
            "tx is None\n            or not tokens",
            "False\n            or not tokens",
            "wallet.test_accounting.FeedIdentity.test_absent_transaction",
        ),
        (
            "ignore links from primary positions",
            "polywitness.wallet.collector",
            "collect_locked",
            "link = token_link(row)",
            "link = None",
            "wallet.test_accounting.FeedIdentity.test_position_link",
        ),
        (
            "discard every conflicting payout link",
            "polywitness.wallet.combos",
            "FeedIndex.__init__",
            "for cid in by_token[token]:",
            "for cid in by_token[token] if len(by_token[token]) == 1 else ():",
            "wallet.test_accounting.FeedIdentity.test_conflicting_link",
        ),
        (
            "preserve token padding",
            "polywitness.wallet.combos",
            "identifier",
            "return value.strip() or None",
            "return value or None",
            "wallet.test_accounting.FeedIdentity.test_token_whitespace",
        ),
        (
            "expose blank exclusion IDs",
            "polywitness.wallet.combos",
            "reconcile",
            "if cid:\n                    missing.add(cid)",
            "if True:\n                    missing.add(cid)",
            "wallet.test_accounting.FeedIdentity.test_unknown_missing_condition",
        ),
        (
            "silence an unverified combo feed",
            "polywitness.wallet.forensics",
            "audit",
            "elif combo_activity or combo_positions:",
            "elif False:",
            "wallet.test_accounting.FeedIdentity.test_uncertified_combo",
        ),
        (
            "checkpoint an unconsumed initial continuation",
            "polywitness.wallet.collector",
            "collect_locked",
            "if (cursor is not None or following is not None) and not rows:",
            "if cursor is not None and not rows:",
            "wallet.test_accounting.FeedIdentity.test_first_page_progress",
        ),
        (
            "subtract a venue claim in binary at the threshold",
            "polywitness.wallet.forensics",
            "signed_delta",
            "return float(Decimal(str(left)) - Decimal(str(right)))",
            "return left - right",
            "wallet.test_accounting.FeedIdentity.test_cent_boundary",
        ),
    ]
)

CASES.extend(
    [
        (
            "accept partial unreadable activity prefix",
            "polywitness.wallet.verify",
            "read_snapshot",
            "activity.clear()",
            "pass",
            "wallet.test_accounting.ReceiptIntegrity.test_partial_read",
        ),
        (
            "suppress unreadable history on incomplete walk",
            "polywitness.wallet.verify",
            "read_snapshot",
            "                    unreadable.add(name)",
            "                    pass",
            "wallet.test_accounting.ReceiptIntegrity.test_transient_history",
        ),
        (
            "fail to retry temporary promotion gaps",
            "polywitness.wallet.verify",
            "read_snapshot",
            "if attempt:",
            "if False:",
            "wallet.test_accounting.ReceiptIntegrity.test_recovery_gap",
        ),
        (
            "treat missing fees as inside every net",
            "polywitness.wallet.report",
            "markdown",
            '"fees", "rebates", "rewards", *SEPARATE_CASH.values()',
            "*SEPARATE_CASH.values(),",
            "wallet.test_accounting.ReceiptIntegrity.test_separate_fees",
        ),
        (
            "convert invalid preview data to a false zero",
            "polywitness.wallet.client",
            "PolymarketClient.summary",
            "except INVALID:\n                return None",
            "except INVALID:\n                return 0",
            "wallet.test_accounting.ReceiptIntegrity.test_malformed_preview",
        ),
        (
            "keep unranked string zero",
            "polywitness.wallet.client",
            "PolymarketClient.summary",
            ' or value == "0"',
            "",
            "wallet.test_accounting.ReceiptIntegrity.test_preview_profile",
        ),
        (
            "leave case variants in requested markets",
            "polywitness.wallet.client",
            "PolymarketClient.markets",
            "{cid.lower() for cid in ids}",
            "set(ids)",
            "wallet.test_accounting.ReceiptIntegrity.test_case_markets",
        ),
    ]
)

CASES.extend(
    [
        (
            "admit an unidentified combo payout to ordinary lots",
            "polywitness.wallet.combos",
            "FeedIndex.ambiguous",
            "if unknown and (tx is None or None in unknown or tx in unknown):",
            "if False:",
            "wallet.test_accounting.FeedIdentity.test_orphan_payout",
        ),
        (
            "disregard a malformed combo row",
            "polywitness.wallet.combos",
            "reconcile",
            'failures.append(dict(token_id=None, failure="invalid_row"))',
            "pass",
            "wallet.test_accounting.FeedIdentity.test_invalid_combo_rows",
        ),
        (
            "round a proportional combo balance",
            "polywitness.wallet.combos",
            "check",
            'numeric(position.get("current_size"), exact=True)',
            'Decimal(str(numeric(position.get("current_size"))))',
            "wallet.test_accounting.FeedIdentity.test_proportional_combo",
        ),
        (
            "lose precision on fractional sale debit",
            "polywitness.wallet.forensics",
            "Lot.debit",
            "decimal_shares(shares)",
            "Decimal(float(shares))",
            "wallet.test_accounting.Precision.test_decimal_fills",
        ),
        (
            "read a missing portfolio summary",
            "tests.test_packaging",
            "src/polywitness/web/static/index.html",
            "stats?.portfolio_value",
            "stats.portfolio_value",
            "test_packaging.Package.test_dashboard_order",
        ),
        (
            "allow nonfinite preview numbers",
            "tests.test_packaging",
            "src/polywitness/web/static/index.html",
            "Number.isFinite(n)",
            "true",
            "test_packaging.Package.test_dashboard_order",
        ),
        (
            "carry demo flag into mode lookup",
            "tests.test_packaging",
            "src/polywitness/web/static/index.html",
            "sample && path !== 'mode'",
            "sample",
            "test_packaging.Package.test_dashboard_order",
        ),
        (
            "allow an obsolete lookup after a view change",
            "tests.test_packaging",
            "src/polywitness/web/static/index.html",
            "const mode = await get('mode');\n    if (current !== inspection) return;",
            "const mode = await get('mode');",
            "test_packaging.Package.test_dashboard_order",
        ),
    ]
)

CASES.extend(
    [
        (
            "compare a partial combo mark to the entire claim",
            "polywitness.wallet.forensics",
            "audit",
            "or combo_omitted or",
            "or False or",
            "wallet.test_accounting.FeedIdentity.test_excluded_claim",
        ),
        (
            "publish claim warnings for omitted ordinary conditions",
            "polywitness.wallet.forensics",
            "audit",
            "or unknown or combo_omitted",
            "or combo_omitted",
            "wallet.test_accounting.FeedIdentity.test_excluded_claim",
        ),
        (
            "surface obsolete book errors",
            "tests.test_packaging",
            "src/polywitness/web/static/index.html",
            "if (stale()) return;\n    failTape(tapeError(error));",
            "failTape(tapeError(error));",
            "test_packaging.Package.test_dashboard_order",
        ),
    ]
)

CASES.extend(
    [
        (
            "delay the November fee change by one second",
            "polywitness.wallet.forensics",
            "fee_rates",
            "timestamp >= FEE_CHANGE",
            "timestamp > FEE_CHANGE",
            "wallet.test_historical_fees.Fees.test_boundary",
        ),
        (
            "backdate the current coefficient",
            "polywitness.wallet.forensics",
            "fee_rates",
            "HISTORICAL_RATES[family]",
            "rate",
            "wallet.test_historical_fees.Fees.test_visibility",
        ),
        (
            "lose the older sports exception",
            "polywitness.wallet.forensics",
            "fee_rates",
            'if family == "sports_fees_v2":',
            "if False:",
            "wallet.test_historical_fees.Fees.test_sports",
        ),
        (
            "accept a conflicting paid fee",
            "polywitness.wallet.forensics",
            "posture",
            "abs(delta - r * basis) <= QUANTUM",
            "True",
            "wallet.test_historical_fees.Fees.test_conflicts",
        ),
        (
            "accept an unsupported fee curve",
            "polywitness.wallet.forensics",
            "fee_rates",
            'Decimal(str(schedule.get("exponent", 1))) != 1',
            "False",
            "wallet.test_historical_fees.Fees.test_bad_metadata",
        ),
    ]
)

CASES.extend(
    [
        (
            "include records after the claim",
            "polywitness.wallet.comparison",
            "timing",
            "t > claim",
            "False",
            "wallet.test_comparison.Comparison.test_cutoffs",
        ),
        (
            "ignore history end",
            "polywitness.wallet.comparison",
            "timing",
            "t > end",
            "False",
            "wallet.test_comparison.Comparison.test_cutoffs",
        ),
        (
            "accept disputed duplicate",
            "polywitness.wallet.comparison",
            "row_totals",
            "tokens[token] == info",
            "True",
            "wallet.test_comparison.Comparison.test_duplicates",
        ),
        (
            "publish partial market totals",
            "polywitness.wallet.comparison",
            "comparison",
            'not result["complete"]',
            "False",
            "wallet.test_comparison.Comparison.test_no_partial_total",
        ),
        (
            "omit venue estimate basis",
            "polywitness.wallet.comparison",
            "comparison",
            ", basis=ESTIMATE_BASIS",
            "",
            "wallet.test_comparison.Comparison.test_estimate_basis",
        ),
        (
            "accept unmatched combos",
            "polywitness.wallet.comparison",
            "combo_total",
            "seen == expected",
            "True",
            "wallet.test_comparison.Comparison.test_combos",
        ),
        (
            "apply settlement to open event",
            "polywitness.wallet.comparison",
            "estimate",
            "Decimal(0) if active else",
            "Decimal(0) if False else",
            "wallet.test_comparison.Comparison.test_conversion",
        ),
        (
            "spread over visible outcomes only",
            "polywitness.wallet.comparison",
            "missing_basis",
            "(inactive + priced)",
            "priced",
            "wallet.test_comparison.Comparison.test_single_input",
        ),
        (
            "misprice single burn",
            "polywitness.wallet.comparison",
            "single_basis",
            "cost = basis * min(shares, held) / held",
            "cost = basis",
            "wallet.test_comparison.Comparison.test_proportional",
        ),
        (
            "compare different cutoffs",
            "polywitness.wallet.comparison",
            "comparison",
            'if clocks["status"] == "same_cutoff":',
            "if True:",
            "wallet.test_comparison.Comparison.test_cutoffs",
        ),
    ]
)

CASES.append(
    (
        "drop the event clock from the UTC report",
        "polywitness.wallet.report",
        "comparison_lines",
        "timedelta(seconds=value)",
        "timedelta(seconds=0)",
        "wallet.test_comparison.Comparison.test_report_clock_range",
    )
)

CASES.append(
    (
        "accept ordinary holdings that disagree with the ledger",
        "polywitness.wallet.comparison",
        "estimate",
        'abs(difference) <= Decimal(".0001")',
        "True",
        "wallet.test_comparison.Comparison.test_ordinary_holdings",
    )
)

CASES.extend(
    [
        (
            "omit resolved combo entry cost",
            "polywitness.wallet.comparison",
            "combo_total",
            'net += payout - amount(row["entry_cost_usdc"])',
            "net += payout",
            "wallet.test_comparison.Comparison.test_collected_combo",
        ),
        (
            "silently infer missing weight",
            "polywitness.wallet.comparison",
            "missing_basis",
            'p.get("avg_price") is not None',
            "True",
            "wallet.test_comparison.Comparison.test_missing_weight",
        ),
        (
            "accept a weight price above one",
            "polywitness.wallet.comparison",
            "missing_basis",
            "price <= 1",
            "True",
            "wallet.test_comparison.Comparison.test_weight_price_upper_bound",
        ),
        (
            "reject a weight price of one",
            "polywitness.wallet.comparison",
            "missing_basis",
            "price <= 1",
            "price < 1",
            "wallet.test_comparison.Comparison.test_weight_price_upper_bound",
        ),
        (
            "demand current marks for unique rows",
            "polywitness.wallet.comparison",
            "row_totals",
            'if row.get("current_value") is not None else None',
            "if True else None",
            "wallet.test_comparison.Comparison.test_optional_value",
        ),
        (
            "ignore extra converted outcomes",
            "polywitness.wallet.comparison",
            "estimate",
            "positions.keys() <= ordinary.keys() | converted_keys",
            "True",
            "wallet.test_comparison.Comparison.test_collected_foreign_outcome",
        ),
        (
            "ignore the releasing leg of mixed conversions",
            "polywitness.wallet.comparison",
            "missing_basis",
            "return loss + removed",
            "return removed",
            "wallet.test_comparison.Comparison.test_collected_mixed",
        ),
        (
            "omit the upper time bound in diagnostics",
            "polywitness.wallet.verify",
            "verified_snapshot",
            "through {MAX_CLOCK}",
            "through a supported time",
            "wallet.test_comparison.Comparison.test_bound_message",
        ),
    ]
)

CASES.extend(
    [
        (
            "reparse fee terms per fill",
            "polywitness.wallet.forensics",
            "posture",
            "if key not in schedules:",
            "if True:",
            "wallet.test_verify_performance.VerifyPerformance.test_reuses_fee_work",
        ),
        (
            "reuse rates across the July change",
            "polywitness.wallet.forensics",
            "posture",
            "cid, timestamp >= SPORTS_CHANGE, timestamp >= FEE_CHANGE",
            "cid, timestamp >= FEE_CHANGE",
            "wallet.test_historical_fees.Fees.test_sports",
        ),
        (
            "reuse rates across the November change",
            "polywitness.wallet.forensics",
            "posture",
            "cid, timestamp >= SPORTS_CHANGE, timestamp >= FEE_CHANGE",
            "cid, timestamp >= SPORTS_CHANGE",
            "wallet.test_historical_fees.Fees.test_boundary",
        ),
        (
            "recompute priced notional",
            "polywitness.wallet.forensics",
            "posture",
            "delta = implied_fee(row, notional=notional)",
            "delta = implied_fee(row)",
            "wallet.test_verify_performance.VerifyPerformance.test_reuses_fee_work",
        ),
        (
            "recompute implied fees",
            "polywitness.wallet.forensics",
            "posture",
            "implied.add(row, delta)",
            "implied.add(row)",
            "wallet.test_verify_performance.VerifyPerformance.test_reuses_fee_work",
        ),
        (
            "drop implied fees for unclassified rows",
            "polywitness.wallet.forensics",
            "posture",
            "if implied is not None:",
            "if implied is not None and delta is not None:",
            "wallet.test_verify_performance.VerifyPerformance.test_small_mixed_receipt_and_order",
        ),
        (
            "reparse decimal shares",
            "polywitness.wallet.forensics",
            "decimal_shares",
            "value if type(value) is Decimal else Decimal(str(value))",
            "Decimal(str(value))",
            "wallet.test_verify_performance.VerifyPerformance.test_share_arithmetic_reuses_decimals",
        ),
        (
            "rebuild order encoder per row",
            "polywitness.wallet.forensics",
            "order",
            'ORDER_JSON.encode({k: v for k, v in row.items() if k != "token_id"})',
            'json.dumps({k: v for k, v in row.items() if k != "token_id"}, sort_keys=True, default=str)',
            "wallet.test_verify_performance.VerifyPerformance.test_order_reuses_json_encoder",
        ),
        (
            "ignore JSON tie break",
            "polywitness.wallet.forensics",
            "audit",
            "key=lambda item: sort_keys[id(item)]",
            "key=lambda item: sort_keys[id(item)][:2]",
            "wallet.test_verify_performance.VerifyPerformance.test_small_mixed_receipt_and_order",
        ),
    ]
)

CASES.extend(
    [
        (
            "serve depth across a restart",
            "polywitness.tape.replay",
            "reconstruct",
            'interrupted and serving_state(book, t) in ("ok", "unsynced", "pending", "dirty")',
            "False",
            "tape.test_restart.Restart.test_same_hour",
        ),
        (
            "hide a recording gap with a pending book",
            "polywitness.tape.replay",
            "reconstruct",
            '("ok", "unsynced", "pending", "dirty")',
            '("ok", "unsynced", "dirty")',
            "tape.test_restart.Restart.test_pending_during_recording_gap",
        ),
        (
            "hide a recording gap with a dirty book",
            "polywitness.tape.replay",
            "reconstruct",
            '("ok", "unsynced", "pending", "dirty")',
            '("ok", "unsynced", "pending")',
            "tape.test_restart.Restart.test_dirty_during_recording_gap",
        ),
        (
            "count old connections into the restart",
            "polywitness.tape.analyze",
            "analyze",
            "settle(since)",
            "pass",
            "tape.test_restart.Restart.test_report",
        ),
        (
            "hide interrupted recording status",
            "polywitness.tape.analyze",
            "analyze",
            'reason = "recording_gap"',
            "pass",
            "tape.test_restart.Restart.test_report",
        ),
        (
            "bridge a silent interval",
            "polywitness.tape.recorder",
            "Continuity.observe",
            "t - last > SILENCE_MS",
            "False",
            "tape.test_restart.Restart.test_silence_boundary",
        ),
        (
            "reuse an open slot",
            "polywitness.tape.recorder",
            "Continuity.conflicts",
            "key in self.slots",
            "False",
            "tape.test_restart.Restart.test_reused_slot_with_different_subscriptions",
        ),
        (
            "ignore a replaced session",
            "polywitness.tape.recorder",
            "Continuity.conflicts",
            "key in self.sessions and session != self.sessions[key]",
            "False",
            "tape.test_restart.Restart.test_reassigned_asset",
        ),
        (
            "omit recorder start",
            "polywitness.tape.app",
            "_serve",
            'tape.write(started, "start")',
            "pass",
            "tape.test_restart.Restart.test_start_marker",
        ),
        (
            "ignore recorder start",
            "polywitness.tape.recorder",
            "Continuity.observe",
            'kind == "start" or ',
            "",
            "tape.test_restart.Restart.test_start_before_discovery",
        ),
    ]
)

CASES.extend(
    [
        (
            "relative harness link",
            "tests.test_packaging",
            "docs/VERIFICATION.md",
            "https://github.com/arcavalone/polywitness/blob/main/tests/redgreen.py",
            "../tests/redgreen.py",
            "test_packaging.Package.test_source_archive_documents",
        ),
        (
            "relative workflow link",
            "tests.test_packaging",
            "docs/VERIFICATION.md",
            "https://github.com/arcavalone/polywitness/blob/main/.github/workflows/ci.yml",
            "../.github/workflows/ci.yml",
            "test_packaging.Package.test_source_archive_documents",
        ),
    ]
)

CASES.extend(
    [
        (
            "skip the dashboard Host check",
            "polywitness.tape.api",
            "Handler.parse_request",
            "if len(hosts) != 1 or not allowed_host(hosts[0]):",
            "if False:",
            "test_web.LocalPage.test_dashboard_host",
        ),
        (
            "skip the tape Host check",
            "polywitness.tape.api",
            "Handler.parse_request",
            "if len(hosts) != 1 or not allowed_host(hosts[0]):",
            "if False:",
            "test_web.LocalPage.test_tape_host",
        ),
    ]
)

CASES.extend(
    [
        (
            "assert a universal Sports fee date",
            "tests.test_packaging",
            "docs/ARCHITECTURE.md",
            "The audit does not assume every Sports v2 fill moved on that date",
            "Every Sports v2 fill moved on that date",
            "test_packaging.Package.test_historical_fee_documentation",
        ),
        (
            "append an unlinked fee citation",
            "tests.test_packaging",
            "docs/ARCHITECTURE.md",
            "trading/fees).",
            "trading/fees) and an unlinked comparison.",
            "test_packaging.Package.test_historical_fee_documentation",
        ),
    ]
)

CASES.extend(
    [
        (
            "describe unpublished files in the scrub guide",
            "tests.test_packaging",
            "CONTRIBUTING.md",
            "the full repository scrub.",
            "the full repository scrub including planning files.",
            "test_packaging.Package.test_scrub_documentation",
        ),
    ]
)

CASES.extend(
    [
        (
            "date a legacy restart from the latest tick",
            "polywitness.tape.recorder",
            "Continuity.observe",
            "last = self.confirmed",
            "pass",
            "tape.test_restart.Restart.test_legacy_ticks",
        ),
        (
            "extend old sessions through discovery metadata",
            "polywitness.tape.recorder",
            "Continuity.observe",
            'if row.get("session") is not None:',
            "if True:",
            "tape.test_restart.Restart.test_legacy_new_assets",
        ),
        (
            "ignore the following hour's first checkpoint",
            "polywitness.tape.recorder",
            "read",
            'opening.add((kind, row["asset"], session))',
            "pass",
            "tape.test_restart.Restart.test_next_hour_before_online",
        ),
        (
            "skip opening slot changes in the fast scan",
            "polywitness.tape.recorder",
            "read",
            'if opening is None or line.endswith(b\'"type":"watermark"}\\n\'):',
            "if True:",
            "tape.test_restart.Restart.test_legacy_slot_next_hour",
        ),
        (
            "treat retirement and resubscription as an unclean restart",
            "polywitness.tape.recorder",
            "read",
            'or (kind == "event" and row["event"]["kind"] == "retire")',
            "",
            "tape.test_restart.Restart.test_healthy_move",
        ),
        (
            "omit restart evidence when warming the archive by replay",
            "polywitness.tape.replay",
            "archive_rows",
            "deadline=deadline, opening=ready.opening",
            "deadline=deadline",
            "tape.test_restart.Restart.test_archive_full_read_first",
        ),
        (
            "forget opening evidence on cached index hits",
            "polywitness.tape.replay",
            "Replay.gap_index",
            "observed.openings.setdefault(hour, set()).update(index.opening)",
            "pass",
            "tape.test_restart.Restart.test_legacy_slot_next_hour",
        ),
        (
            "trust an empty track checkpoint across a restart",
            "polywitness.tape.replay",
            "reconstruct",
            "if book.synced or not continuity.inferred:",
            "if True:",
            "tape.test_restart.Restart.test_legacy_ticks",
        ),
        (
            "ignore earlier context for an initial track",
            "polywitness.tape.replay",
            "Replay.lookup",
            "or initial) and t >= HOUR",
            ") and t >= HOUR",
            "tape.test_restart.Restart.test_legacy_next_hour",
        ),
    ]
)

CASES.extend(
    [
        (
            "lose a recorder restart after a writer pause",
            "polywitness.tape.analyze",
            "analyze",
            'if kind == "start" and online:',
            "if False:",
            "tape.test_restart.Restart.test_restart_after_loss",
        ),
    ]
)

CASES.extend(
    [
        (
            "write earlier journal version",
            "polywitness.tape.core",
            "Tape.write",
            '"v": FORMAT_VERSION',
            '"v": FORMAT_VERSION - 1',
            "tape.test_format.Format.test_journal",
        ),
        (
            "write earlier loss version",
            "polywitness.tape.recorder",
            "gap",
            "v=FORMAT_VERSION",
            "v=FORMAT_VERSION - 1",
            "tape.test_format.Format.test_journal",
        ),
        (
            "omit the archive index version",
            "polywitness.tape.recorder",
            "archive_old",
            "v=FORMAT_VERSION,",
            "",
            "tape.test_format.Format.test_journal",
        ),
        (
            "accept an unversioned archive index",
            "polywitness.tape.replay",
            "load_gaps",
            'index.get("v") != FORMAT_VERSION',
            "False",
            "tape.test_format.Format.test_old_index",
        ),
        (
            "accept an older indexed gap",
            "polywitness.tape.replay",
            "load_gaps",
            'row["v"] != FORMAT_VERSION',
            "False",
            "tape.test_format.Format.test_old_index",
        ),
        (
            "start with incompatible hours",
            "polywitness.tape.recorder",
            "Recorder.__init__",
            "check_format(path)",
            "pass",
            "tape.test_format.Format.test_startup",
        ),
        (
            "write a batch with older rows",
            "polywitness.tape.recorder",
            "Recorder.flush",
            'row.get("v") != FORMAT_VERSION',
            "False",
            "tape.test_format.Format.test_batch",
        ),
        (
            "append into an older hour",
            "polywitness.tape.recorder",
            "append",
            "if info.st_size and stamp(path, info) != known:",
            "if False:",
            "tape.test_format.Format.test_append_rejects_an_older_hour",
        ),
        (
            "trust a known append target after it grows",
            "polywitness.tape.recorder",
            "append",
            "stamp(path, info) != known",
            "known is None",
            "tape.test_format.Format.test_append_rechecks_changed_known_hour",
        ),
        (
            "shadow a plain or archived hour after startup",
            "polywitness.tape.recorder",
            "Recorder._append",
            "check_format(other)",
            "pass",
            "tape.test_format.Format.test_shadow",
        ),
        (
            "move unverified hours",
            "polywitness.tape.recorder",
            "archive_old",
            "for r in read(path, digest)",
            "for r in ()",
            "tape.test_format.Format.test_late_archive",
        ),
        (
            "move an hour replaced after verification",
            "polywitness.tape.recorder",
            "archive_old",
            "if source != stamp(path):",
            "if False:",
            "tape.test_format.Format.test_changed_before_move",
        ),
        (
            "overwrite a detached archive index",
            "polywitness.tape.recorder",
            "archive_old",
            "if dest.exists() or gap_path(dest).exists():",
            "if dest.exists():",
            "tape.test_format.Format.test_orphan_index",
        ),
        (
            "skip a following watermark of any version",
            "polywitness.tape.recorder",
            "read",
            "if ORDINARY.fullmatch(line) or (len(line) <= 1024 and PRICE.fullmatch(line)):",
            "if ORDINARY.fullmatch(line) or (len(line) <= 1024 and PRICE.fullmatch(line)) "
            """or line.endswith(b'"type":"watermark"}\\n'):""",
            "tape.test_format.Format.test_adjacent",
        ),
        (
            "read an old preceding checkpoint",
            "polywitness.tape.recorder",
            "read",
            'row.get("v") != FORMAT_VERSION',
            "False",
            "tape.test_format.Format.test_adjacent",
        ),
        (
            "serve cached depth after a following hour appears",
            "polywitness.tape.replay",
            "Replay.lookup",
            "if cached and unchanged(self.root, cached[0]):",
            "if cached:",
            "tape.test_format.Format.test_live",
        ),
        (
            "hide the recovery instructions on unavailable depth",
            "polywitness.tape.ring",
            "unavailable",
            'result["message"] = FORMAT_MESSAGE',
            "pass",
            "tape.test_format.Format.test_live",
        ),
        (
            "publish partial metrics on incompatible input",
            "polywitness.tape.analyze",
            "analyze",
            'return dict(status="incomplete", reason=reason, message=FORMAT_MESSAGE)',
            "pass",
            "tape.test_format.Format.test_folder",
        ),
        (
            "check the network before refusing an old recording",
            "polywitness.tape.app",
            "serve",
            "writer = Recorder(root, settings)",
            "guard(ENDPOINT)\n    writer = Recorder(root, settings)",
            "tape.test_format.Format.test_cli",
        ),
        (
            "print only the incompatible report path",
            "polywitness.cli",
            "dispatch",
            'print(result["message"], file=sys.stderr)',
            "pass",
            "tape.test_format.Format.test_cli",
        ),
        (
            "create reports in the default directory on format refusal",
            "polywitness.tape.analyze",
            "report_with_path",
            "            return result, None",
            "            pass",
            "tape.test_format.Format.test_analyze_default",
        ),
        (
            "replace a report with one of an empty folder",
            "polywitness.tape.analyze",
            "report_with_path",
            'if reason not in ("format_version", "invalid_recording") and',
            "if False and",
            "tape.test_analyze.Quality.test_folder_without_rows_keeps_an_earlier_report",
        ),
        (
            "replace a report when no row was read before the budget ran out",
            "polywitness.tape.analyze",
            "report_with_path",
            'if reason not in ("format_version", "invalid_recording") and',
            'if reason == "no_data" and',
            "tape.test_analyze.Quality.test_analysis_that_read_no_rows_keeps_earlier_reports",
        ),
        (
            "call a print without a readable price damage",
            "polywitness.tape.analyze",
            "analyze",
            'number(event.get("price"), 1)',
            'float(event["price"])',
            "tape.test_analyze.Quality.test_unreadable_print_is_not_damage",
        ),
        (
            "stop at a print whose price is the wrong type",
            "polywitness.tape.analyze",
            "analyze",
            "except TypeError, ValueError, OverflowError:",
            "except ValueError, OverflowError:",
            "tape.test_analyze.Quality.test_unreadable_print_is_not_damage",
        ),
        (
            "stop at a print whose price is text",
            "polywitness.tape.analyze",
            "analyze",
            "except TypeError, ValueError, OverflowError:",
            "except TypeError, OverflowError:",
            "tape.test_analyze.Quality.test_unreadable_print_is_not_damage",
        ),
        (
            "stop at a print whose price is too large",
            "polywitness.tape.analyze",
            "analyze",
            "except TypeError, ValueError, OverflowError:",
            "except TypeError, ValueError:",
            "tape.test_analyze.Quality.test_unreadable_print_is_not_damage",
        ),
        (
            "stop at a print whose hash is not text",
            "polywitness.tape.analyze",
            "analyze",
            "if digest and isinstance(digest, str):",
            "if digest:",
            "tape.test_analyze.Quality.test_unreadable_print_is_not_damage",
        ),
        (
            "ignore the older hash field",
            "polywitness.tape.analyze",
            "analyze",
            'event.get("transaction_hash") or event.get("hash")',
            'event.get("transaction_hash")',
            "tape.test_analyze.Quality.test_unreadable_print_is_not_damage",
        ),
        (
            "count a numeric hash",
            "polywitness.tape.analyze",
            "analyze",
            "isinstance(digest, str)",
            "isinstance(digest, (str, int))",
            "tape.test_analyze.Quality.test_unreadable_print_is_not_damage",
        ),
        (
            "mirror prices no outcome can have",
            "polywitness.tape.analyze",
            "analyze",
            'number(event.get("price"), 1)',
            'float(event.get("price"))',
            "tape.test_analyze.Quality.test_prices_that_can_mirror",
        ),
        (
            "accept a print that was damaged under a healthy state",
            "polywitness.tape.analyze",
            "analyze",
            'if row["state"] in ("ok", "pending"):',
            'if row["state"] == "pending":',
            "tape.test_analyze.Quality.test_print_damaged_after_it_was_recorded",
        ),
        (
            "accept a print that was damaged under a pending state",
            "polywitness.tape.analyze",
            "analyze",
            'if row["state"] in ("ok", "pending"):',
            'if row["state"] == "ok":',
            "tape.test_analyze.Quality.test_print_damaged_after_it_was_recorded",
        ),
        (
            "call a moved hour damage",
            "polywitness.tape.analyze",
            "stop_reason",
            "if isinstance(exc, FileNotFoundError):",
            "if False:",
            "tape.test_analyze.Quality.test_file_trouble_is_not_damage",
        ),
        (
            "call a file in use damage",
            "polywitness.tape.analyze",
            "stop_reason",
            'return "unreadable_file" if transient_read(exc) else reason',
            "return reason",
            "tape.test_analyze.Quality.test_file_trouble_is_not_damage",
        ),
        (
            "call an hour that grew during the read damage",
            "polywitness.tape.analyze",
            "stop_reason",
            'return reason if same else "recording_changed"',
            "return reason",
            "tape.test_analyze.Quality.test_file_trouble_is_not_damage",
        ),
        (
            "call an hour changed when it could not be checked again",
            "polywitness.tape.analyze",
            "stop_reason",
            "exc = later",
            'return "recording_changed"',
            "tape.test_analyze.Quality.test_file_trouble_is_not_damage",
        ),
        (
            "blame the CPU budget for a slow drive",
            "polywitness.tape.analyze",
            "analyze",
            "except BudgetSpent:",
            "except (BudgetSpent, TimeoutError):",
            "tape.test_analyze.Quality.test_file_trouble_is_not_damage",
        ),
        (
            "answer normally when a recording cannot be opened",
            "polywitness.mcp.tools",
            "Tools.call",
            '                "unreadable_file",\n',
            "",
            "tape.test_format.Format.test_mcp_marks_an_unreadable_recording_as_an_error",
        ),
        (
            "write no report for a partial read",
            "polywitness.tape.analyze",
            "report_with_path",
            'result["first_ms"] is None',
            'reason != "recording_gap"',
            "tape.test_analyze.Quality.test_budget",
        ),
        (
            "leave an incomplete analysis unexplained",
            "polywitness.cli",
            "dispatch",
            'elif result["status"] != "complete":',
            "elif False:",
            "tape.test_analyze.Quality.test_budget",
        ),
        (
            "overwrite existing reports on format refusal",
            "polywitness.tape.analyze",
            "report_with_path",
            "if within_recording(root, destination):",
            "if within_recording(root, destination) and "
            'not (out / "validation_report.json").exists():',
            "tape.test_format.Format.test_analyze_keeps_reports",
        ),
        (
            "allow refusal reports in a recording subfolder",
            "polywitness.tape.analyze",
            "within_recording",
            "(out, *out.parents)",
            "(out,)",
            "tape.test_format.Format.test_analyze_inside",
        ),
        (
            "write refusal reports through a link into the recording",
            "polywitness.tape.analyze",
            "report_with_path",
            "destination = out.resolve()",
            "destination = out.absolute()",
            "tape.test_format.Format.test_analyze_link",
        ),
        (
            "announce a report after refusing to write it",
            "polywitness.cli",
            "dispatch",
            "if path is not None:\n            print(path)",
            'print(args.out / "validation_report.json")',
            "tape.test_format.Format.test_analyze_no_report_path",
        ),
        (
            "leave stale reports outside the refused recording",
            "polywitness.tape.analyze",
            "report_with_path",
            "if within_recording(root, destination):",
            "if True:",
            "tape.test_format.Format.test_analyze_outside",
        ),
        (
            "hide a refusal report that was written",
            "polywitness.cli",
            "dispatch",
            "if path is not None:",
            'if path is not None and "message" not in result:',
            "tape.test_format.Format.test_analyze_outside",
        ),
        (
            "write through missing directories to reach an outside destination",
            "polywitness.tape.analyze",
            "report_with_path",
            'if ".." in out.parts:\n            out = destination',
            'if ".." in out.parts:\n            destination = out',
            "tape.test_format.Format.test_analyze_outside_through_missing_directory",
        ),
        (
            "allocate a temporary directory during non-demo analysis",
            "polywitness.cli",
            "dispatch",
            "tempfile.TemporaryDirectory() if args.demo else nullcontext()",
            "tempfile.TemporaryDirectory()",
            "tape.test_format.Format.test_analyze_refusal_without_temp_directory",
        ),
        (
            "omit the recording error from the tool result",
            "polywitness.mcp.tools",
            "Tools.call",
            ", message=str(exc)",
            "",
            "tape.test_format.Format.test_mcp",
        ),
        (
            "display only a code for a rejected catalogue",
            "polywitness.web.server",
            "Lookup.run",
            '{"error": str(exc), "reason": exc.reason}',
            '{"error": exc.reason}',
            "tape.test_format.Format.test_dashboard",
        ),
        (
            "hide the dashboard lookup error",
            "polywitness.web.server",
            "Lookup.dispatch",
            'return 502, {**result, "error": result["message"]}',
            "return 200, result",
            "tape.test_format.Format.test_dashboard",
        ),
    ]
)

CASES.extend(
    [
        (
            "discard the start row below the disk floor",
            "polywitness.tape.recorder",
            "Recorder.flush",
            "self._drop(first, last, dropped, reason)\n                return",
            "self.pending_start = None\n"
            "                self._drop(first, last, dropped, reason)\n"
            "                return",
            "tape.test_restart.Restart.test_disk_floor_drops_first_batch",
        ),
        (
            "discard the start row on a continuing disk pause",
            "polywitness.tape.recorder",
            "Recorder.flush",
            "self._drop(first, last, dropped, reason)\n                return",
            "self.pending_start = None\n"
            "                self._drop(first, last, dropped, reason)\n"
            "                return",
            "tape.test_restart.Restart.test_disk_full_before_stop_and_after_restart",
        ),
        (
            "discard the start row on write error",
            "polywitness.tape.recorder",
            "Recorder.flush",
            "self.error = str(exc)",
            "self.pending_start = None\n            self.error = str(exc)",
            "tape.test_restart.Restart.test_write_error_drops_first_batch",
        ),
        (
            "leave a partial start member in the journal",
            "polywitness.tape.recorder",
            "append",
            "raw.truncate(info.st_size)",
            "pass",
            "tape.test_recorder.Writing.test_start_survives_partial_write",
        ),
        (
            "write an already sealed start again after a later append fails",
            "polywitness.tape.recorder",
            "Recorder.flush",
            "self.pending_start = None",
            "pass",
            "tape.test_recorder.Writing.test_start_stays_written_if_later_hour_fails",
        ),
        (
            "leave the start row only in the queue",
            "polywitness.tape.recorder",
            "Recorder._enqueue",
            "self.pending_start = row",
            "pass",
            "tape.test_recorder.Writing.test_start_survives_full_queue",
        ),
        (
            "let an unexpected append error stop the writer",
            "polywitness.tape.recorder",
            "Recorder.flush",
            "except Exception as exc:",
            "except DECODE_ERRORS as exc:",
            "tape.test_recorder.Writing.test_start_survives_writer_exception",
        ),
        (
            "put a delayed start row in the recovery hour",
            "polywitness.tape.recorder",
            "Recorder.flush",
            'segment(self.root, row["t"])',
            'segment(self.root, first if row is start else row["t"])',
            "tape.test_restart.Restart.test_write_resumes_hours_after_start",
        ),
        (
            "miss a start at the opening of the following hour",
            "polywitness.tape.recorder",
            "read",
            "opening.add((kind, None, None))",
            "pass",
            "tape.test_restart.Restart.test_start_in_following_hour",
        ),
        (
            "treat a start after a watermark as the opening row",
            "polywitness.tape.recorder",
            "read",
            'if kind == "start" and first:',
            'if kind == "start":',
            "tape.test_restart.Restart.test_start_after_watermark_in_following_hour",
        ),
        (
            "report an ended disk pause during an observed restart",
            "polywitness.tape.replay",
            "reconstruct",
            'if not dead_time or t <= row["t"]:',
            "if True:",
            "tape.test_restart.Restart.test_restart_after_recovered_disk_pause",
        ),
        (
            "trust pre-pause depth before a new checkpoint in the same process",
            "polywitness.tape.replay",
            "reconstruct",
            'if not dead_time or t <= row["t"]:',
            'if t <= row["t"]:',
            "tape.test_restart.Restart.test_in_process_disk_pause",
        ),
    ]
)

CASES.extend(
    [
        (
            "decode all prices during replay",
            "polywitness.tape.recorder",
            "read",
            "if match and prices.consume(match):",
            "if False:",
            "tape.test_replay.Playback.test_price_scan",
        ),
        (
            "lose deferred price changes",
            "polywitness.tape.replay",
            "PriceScan.apply",
            'apply_event(self.book, row["event"], row["t"])',
            "pass",
            "tape.test_replay.Playback.test_price_scan",
        ),
        (
            "skip a mismatched price session before a checkpoint",
            "polywitness.tape.replay",
            "PriceScan.consume",
            "match[3] != self.session",
            "False",
            "tape.test_replay.Playback.test_price_guard",
        ),
        (
            "keep the old price session across reconnects",
            "polywitness.tape.replay",
            "reconstruct",
            "apply_event(book, event, when)\n                        prices.bind(book)",
            "apply_event(book, event, when)",
            "tape.test_replay.Playback.test_price_scan",
        ),
    ]
)

CASES.extend(
    [
        (
            "treat opening metadata as a connected session",
            "polywitness.tape.recorder",
            "Continuity.observe",
            'if action != "metadata" or row.get("session") is not None:',
            "if True:",
            "tape.test_restart.Restart.test_metadata_before_track",
        ),
        (
            "confirm a session from metadata after a watermark",
            "polywitness.tape.recorder",
            "Continuity.observe",
            'if row.get("session") is not None:',
            "if True:",
            "tape.test_restart.Restart.test_metadata_before_track",
        ),
    ]
)

CASES.extend(
    [
        (
            "write reports inside an unverified recording on timeout",
            "polywitness.tape.analyze",
            "report_with_path",
            'reason in ("format_version", "cpu_budget") or not completed',
            'reason == "format_version" or (not completed and reason != "cpu_budget")',
            "tape.test_format.Format.test_budget_mixed_folder",
        ),
        (
            "probe later hours after a damaged recording stops analysis",
            "polywitness.tape.analyze",
            "report_with_path",
            "result = analyze(root, budget, _progress=completed)",
            """result = analyze(root, budget, _progress=completed)
    if result["reason"] == "invalid_recording":
        for path in segments(root):
            try:
                next(read(path), None)
            except DECODE_ERRORS:
                pass""",
            "tape.test_analyze.Quality.test_damage_does_not_probe_later_hours",
        ),
        (
            "spend the CPU budget before reading the first hour",
            "polywitness.tape.analyze",
            "analyze",
            "if checked:\n                check_budget(start, budget)\n            saved = None",
            "check_budget(start, budget)\n            saved = None",
            "tape.test_analyze.Quality.test_damage_does_not_probe_later_hours",
        ),
    ]
)

CASES.extend(
    [
        (
            "omit nested tests from the source archive",
            "tests.test_packaging",
            "MANIFEST.in",
            "recursive-include tests *.py *.cjs",
            "include tests/test*.py",
            "test_packaging.Package.test_source_archive_documents",
        ),
        (
            "omit files checked by the packaged tests",
            "tests.test_packaging",
            "MANIFEST.in",
            "include Dockerfile compose.yaml .github/workflows/ci.yml",
            "",
            "test_packaging.Package.test_source_archive_documents",
        ),
    ]
)

CASES.extend(
    [
        (
            "silence the batch failure behind a write gap",
            "polywitness.tape.recorder",
            "Recorder.flush",
            'if reason == "write_error":',
            "if False:",
            "tape.test_recorder.Writing.test_batch_failure_log",
        ),
    ]
)

CASES.extend(
    [
        (
            "show floating point noise in wallet tool output",
            "polywitness.mcp.tools",
            "Tools.call",
            "render(result, strict=True)",
            "json.dumps(result)",
            "test_mcp.Stdio.test_wallet_output_precision",
        ),
        (
            "show floating point noise in a dashboard audit",
            "polywitness.web.server",
            "WalletAudits.compute",
            "render(view, strict=True)",
            "json.dumps(view)",
            "test_web.LocalPage.test_wallet_output_precision",
        ),
        (
            "show floating point noise in a dashboard summary",
            "polywitness.web.server",
            "Lookup.run",
            "render(data, strict=True)",
            "json.dumps(data)",
            "test_web.LocalPage.test_wallet_output_precision",
        ),
    ]
)

CASES.extend(
    [
        (
            "label venue position PnL as an all-time wallet total",
            "tests.test_packaging",
            "src/polywitness/web/static/index.html",
            "Venue position PnL",
            "All-time PnL",
            "test_packaging.Package.test_dashboard_order",
        ),
        (
            "omit the exclusions from the position PnL hint",
            "polywitness.web.server",
            "Dashboard.summary",
            "Position PnL excludes rewards, rebates and yield. ",
            "",
            "test_web.LocalPage.test_position_pnl_hint",
        ),
    ]
)

CASES.extend(
    [
        (
            "hide the tape client timeout",
            "polywitness.web.server",
            "Lookup.late",
            '503, {"error": self.deadline_error',
            '503, {"error": "busy"',
            "test_web.LocalPage.test_tape_server_errors",
        ),
        (
            "overwrite an expired tape request with busy",
            "polywitness.tape.api",
            "Handler.answer",
            '"error": self.deadline_error',
            '"error": "busy"',
            "test_web.LocalPage.test_dashboard_deadline_waiting_for_tape",
        ),
        (
            "misreport tape admission refusal",
            "polywitness.web.server",
            "Lookup.dispatch",
            "if exc.status == 503:",
            "if False:",
            "test_web.LocalPage.test_tape_server_errors",
        ),
        (
            "hide a refused tape connection",
            "polywitness.web.server",
            "Lookup.dispatch",
            'return 502, {"error": "The tape server did not answer."}',
            "raise",
            "test_web.LocalPage.test_tape_server_errors",
        ),
    ]
)

CASES.extend(
    [
        (
            "reject live-sized prices from the bounded scan",
            "polywitness.tape.recorder",
            "read",
            "if prices is not None and opening is None and len(line) <= 1024:",
            "if prices is not None and opening is None and len(line) <= 512:",
            "tape.test_recorder.Writing.test_live_price_scan_is_bounded",
        ),
    ]
)

CASES.extend(
    [
        (
            "write reports inside a partially read damaged recording",
            "polywitness.tape.analyze",
            "report_with_path",
            "or not completed",
            "",
            "tape.test_format.Format.test_damage_before_later_old_member_preserves_reports",
        ),
    ]
)

CASES.extend(
    [
        (
            "leave the tape server marked silent after its response arrives",
            "polywitness.web.server",
            "Lookup.dispatch",
            "on_response=answered",
            "on_response=None",
            "test_web.LocalPage.test_dashboard_deadline_while_decoding_tape_answer",
        ),
        (
            "leave a remote tape error marked as silence",
            "polywitness.web.server",
            "Lookup.dispatch",
            'except RemoteError as exc:\n                    self.deadline_error = "busy"',
            "except RemoteError as exc:\n                    pass",
            "test_web.LocalPage.test_dashboard_deadline_after_remote_source_error",
        ),
    ]
)

CASES.extend(
    [
        (
            "accept nonfinite wallet tool output",
            "polywitness.mcp.tools",
            "Tools.call",
            "render(result, strict=True)",
            "render(result)",
            "test_mcp.Stdio.test_wallet_tools_refuse_nonfinite_numbers",
        ),
        (
            "accept nonfinite dashboard wallet summaries",
            "polywitness.web.server",
            "Lookup.run",
            "render(data, strict=True)",
            "render(data)",
            "test_web.LocalPage.test_wallet_summary_refuses_nonfinite_numbers",
        ),
        (
            "accept nonfinite dashboard wallet audits",
            "polywitness.web.server",
            "WalletAudits.compute",
            "render(view, strict=True)",
            "render(view)",
            "test_web.LocalPage.test_wallet_audit_refuses_nonfinite_numbers",
        ),
        (
            "drop strict wallet rendering inside dictionaries",
            "polywitness.wallet.report",
            "render",
            'json.dumps(k, allow_nan=not strict) + ": " + render(v, strict=strict)',
            'json.dumps(k, allow_nan=not strict) + ": " + render(v)',
            "test_mcp.Stdio.test_wallet_tools_refuse_nonfinite_numbers",
        ),
        (
            "drop strict wallet rendering inside lists",
            "polywitness.wallet.report",
            "render",
            '", ".join(render(v, strict=strict) for v in value)',
            '", ".join(render(v) for v in value)',
            "test_mcp.Stdio.test_wallet_tools_refuse_nonfinite_numbers",
        ),
    ]
)

CASES.extend(
    [
        (
            "expire before reaching the slow price change",
            "tests.tape.test_replay",
            "Playback.test_price_deadline",
            "def slow_change(book, event, t):\n            if t == 202:",
            "def slow_change(book, event, t):\n"
            "            if t == 201:\n"
            "                time.sleep(0.35)\n"
            "            if t == 202:",
            "tape.test_replay.Playback.test_price_deadline",
        ),
    ]
)

CASES.extend(
    [
        (
            "flush whenever the recorder queue becomes empty",
            "polywitness.tape.recorder",
            "Recorder._run",
            "self.queue.get(timeout=remaining)",
            "self.queue.get_nowait()",
            "tape.test_batching.Batching.test_batch_drained_on_stop",
        ),
        (
            "leave start and gap rows waiting for another item",
            "polywitness.tape.recorder",
            "Recorder._run",
            "while len(batch) < 1024 and not urgent:",
            "while len(batch) < 1024:",
            "tape.test_batching.Batching.test_urgent_rows_flush_without_another_input",
        ),
        (
            "restart the window when a row arrives",
            "polywitness.tape.recorder",
            "Recorder._run",
            "batch.extend(more[:room])",
            "batch.extend(more[:room])\n                deadline = time.monotonic() + 0.5",
            "tape.test_batching.Batching.test_deadline_is_from_first_row",
        ),
        (
            "wait past the batch size limit",
            "polywitness.tape.recorder",
            "Recorder._run",
            "len(batch) < 1024",
            "len(batch) < 1025",
            "tape.test_batching.Batching.test_full_batch_flushes_before_shutdown",
        ),
        (
            "overflow a full batch when the queue supplies a gap and row",
            "polywitness.tape.recorder",
            "Recorder._run",
            "batch.extend(more[:room])",
            "batch.extend(more)",
            "tape.test_batching.Batching.test_overflow_pair_at_batch_limit",
        ),
    ]
)

CASES.extend(
    [
        (
            "keep the previous book heading after a failed lookup",
            "tests.test_packaging",
            "src/polywitness/web/static/index.html",
            "text('quote', heading);",
            "if (heading !== 'Order book unavailable') text('quote', heading);",
            "test_packaging.Package.test_dashboard_order",
        ),
        (
            "keep the previous receive time after a failed lookup",
            "tests.test_packaging",
            "src/polywitness/web/static/index.html",
            "text('stamp', '');",
            "if (heading !== 'Order book unavailable') text('stamp', '');",
            "test_packaging.Package.test_dashboard_order",
        ),
        (
            "keep the previous depth after a failed lookup",
            "tests.test_packaging",
            "src/polywitness/web/static/index.html",
            "for (const side of ['bids', 'asks']) el(side).replaceChildren();",
            "if (heading !== 'Order book unavailable') {\n"
            "    for (const side of ['bids', 'asks']) el(side).replaceChildren();\n  }",
            "test_packaging.Package.test_dashboard_order",
        ),
    ]
)

CASES.extend(
    [
        (
            "decode every writer-shaped price in a gap scan",
            "polywitness.tape.recorder",
            "read",
            "ORDINARY.fullmatch(line) or (len(line) <= 1024 and PRICE.fullmatch(line))",
            "ORDINARY.fullmatch(line)",
            "tape.test_skip.PriceSkipping.test_real_tape_prices_are_skipped_and_archive_bytes_match",
        ),
        (
            "skip price rows before retaining opening evidence",
            "polywitness.tape.recorder",
            "read",
            "if opening is None or line.endswith(",
            "if True or line.endswith(",
            "tape.test_skip.PriceSkipping.test_opening_evidence_is_identical_when_price_ends_discovery",
        ),
        (
            "skip an old-version price row",
            "polywitness.tape.recorder",
            "read",
            "len(line) <= 1024 and PRICE.fullmatch(line)",
            "len(line) <= 1024 and PRICE.fullmatch(line.replace(b'\"v\":1', b'\"v\":2'))",
            "tape.test_skip.PriceSkipping.test_damaged_rows_have_the_same_refusal_and_digest",
        ),
        (
            "skip a malformed price number",
            "polywitness.tape.recorder",
            "read",
            "len(line) <= 1024 and PRICE.fullmatch(line)",
            "len(line) <= 1024 and PRICE.fullmatch(line.replace(b'\"size\":03', b'\"size\":3'))",
            "tape.test_skip.PriceSkipping.test_damaged_rows_have_the_same_refusal_and_digest",
        ),
        (
            "omit skipped price bytes from the archive digest",
            "polywitness.tape.recorder",
            "read",
            "if digest is not None:\n                digest.update(line)",
            "if digest is not None and not (skip_ordinary and PRICE.fullmatch(line)):\n"
            "                digest.update(line)",
            "tape.test_skip.PriceSkipping.test_real_tape_prices_are_skipped_and_archive_bytes_match",
        ),
    ]
)

CASES.extend(
    [
        (
            "stop when the first gzip member is truncated",
            "polywitness.tape.recorder",
            "Recorder.__init__",
            'if decode_reason(exc) == "format_version":\n                    raise',
            "raise",
            "tape.test_damaged_start.DamagedStart.test_truncated_first_member_does_not_block_later_hours",
        ),
        (
            "accept a recognizable old recording at startup",
            "polywitness.tape.recorder",
            "Recorder.__init__",
            'if decode_reason(exc) == "format_version":\n                    raise',
            "if False:\n                    raise",
            "tape.test_format.Format.test_startup",
        ),
        (
            "retry only the unwritable start hour",
            "polywitness.tape.recorder",
            "Recorder.flush",
            "self._append(recovery, batch[:1], start=True)",
            "raise",
            "tape.test_damaged_start.DamagedStart.test_one_batch_crosses_several_damaged_hours",
        ),
        (
            "discard restart evidence when the original hour is unwritable",
            "polywitness.tape.recorder",
            "Recorder.flush",
            "self._append(recovery, batch[:1], start=True)",
            "pass",
            "tape.test_damaged_start.DamagedStart.test_readable_start_hour_still_records_restart_evidence",
        ),
        (
            "drop later hours in a batch when an earlier hour fails",
            "polywitness.tape.recorder",
            "Recorder.flush",
            'if len({row["t"] // HOUR for row in rows}) > 1:',
            "if False:",
            "tape.test_damaged_start.DamagedStart.test_one_batch_crosses_several_damaged_hours",
        ),
        (
            "hide a recorder write error from status and health",
            "polywitness.tape.recorder",
            "Recorder.flush",
            "self.error = str(exc)",
            "self.error = None",
            "tape.test_damaged_start.DamagedStart.test_recovers_after_several_damaged_hours",
        ),
        (
            "forget rows dropped in earlier failed hours",
            "polywitness.tape.recorder",
            "Recorder._drop",
            'count += self.paused["dropped"]',
            "count = 0",
            "tape.test_damaged_start.DamagedStart.test_recovers_after_several_damaged_hours",
        ),
        (
            "write a relocated start again after the next append fails",
            "polywitness.tape.recorder",
            "Recorder.flush",
            "self.pending_start = None",
            "pass",
            "tape.test_damaged_start.DamagedStart.test_relocated_start_survives_failure_of_following_data",
        ),
    ]
)

CASES.extend(
    [
        (
            "dashboard omits the full activity count",
            "polywitness.web.server",
            "Dashboard.audit_wallet",
            '"activity_count": len(newest),',
            '"activity_count": min(len(newest), 200),',
            "test_web.LocalPage.test_newest_activity",
        ),
        (
            "dashboard charts only the ledger subset",
            "polywitness.web.server",
            "Dashboard.audit_wallet",
            '"cash_flow": cash_flow(newest),',
            '"cash_flow": cash_flow(newest[:200]),',
            "test_web.LocalPage.test_full_cash_flow",
        ),
        (
            "dashboard counts nontrade cash in the trade plot",
            "polywitness.web.server",
            "cash_flow",
            'if str(row.get("type", "")).upper() != "TRADE":',
            "if False:",
            "test_web.LocalPage.test_cash_flow_without_trades",
        ),
        (
            "dashboard omits the count of unusable trades",
            "polywitness.web.server",
            "cash_flow",
            "skipped += 1",
            "skipped += 0",
            "test_web.LocalPage.test_full_cash_flow",
        ),
        (
            "dashboard grows the plot payload with every trade",
            "polywitness.web.server",
            "cash_flow",
            "in batched(reversed(newest), width)",
            "in batched(reversed(newest), 1)",
            "test_web.LocalPage.test_full_cash_flow",
        ),
        (
            "dashboard loses the high point of each plot bucket",
            "polywitness.web.server",
            "cash_flow",
            "sorted({low, high})",
            "[low]",
            "test_web.LocalPage.test_full_cash_flow",
        ),
        (
            "dashboard loses the final plotted total",
            "polywitness.web.server",
            "cash_flow",
            "if points[-1][0] != trades:",
            "if False:",
            "test_web.LocalPage.test_full_cash_flow",
        ),
    ]
)

CASES.extend(
    (
        label,
        "tests.test_packaging",
        "src/polywitness/web/static/index.html",
        before,
        after,
        "test_packaging.Package.test_dashboard_order",
    )
    for label, before, after in [
        (
            "dashboard retains a tape error after recovery",
            "text('tapeMessage', '');\n  for (const side",
            "for (const side",
        ),
        (
            "dashboard overwrites a wallet error with a tape error",
            "text('tapeMessage', message);\n}",
            "text('tapeMessage', message);\n  text('walletMessage', message);\n}",
        ),
        (
            "dashboard clears a wallet error after tape recovery",
            "text('tapeMessage', '');\n  for (const side",
            "text('tapeMessage', '');\n  text('walletMessage', '');\n  for (const side",
        ),
        (
            "dashboard shows a ready book after a failed catalogue refresh",
            "clearRange();\n    failTape(tapeError(error));",
            "failTape(tapeError(error));\n    text('quote', 'Order book');",
        ),
        (
            "dashboard squeezes the market picker onto the time row",
            ".market-field { grid-column: 1 / -1;",
            ".market-field { grid-column: auto;",
        ),
        (
            "dashboard drops wrapping from the full market name",
            "#selectedMarket { overflow-wrap: anywhere; }",
            "#selectedMarket { white-space: nowrap; }",
        ),
        (
            "dashboard leaves narrow amount tables in desktop columns",
            "@container wallet (max-width: 34rem)",
            "@container wallet (max-width: 1rem)",
        ),
        (
            "dashboard allows figures to break across lines",
            ".metric strong, .number, .axis { white-space: nowrap; }",
            "",
        ),
        (
            "dashboard squeezes figures into fixed metric tracks",
            ".metrics { display: flex; flex-wrap: wrap;",
            ".metrics { display: grid; grid-template-columns: "
            "repeat(auto-fit, minmax(min(100%, 8rem), 1fr));",
        ),
        (
            "dashboard shows excess precision on the cash-flow scale",
            "const tickAmount = new Intl.NumberFormat('en-US', "
            "{minimumFractionDigits: 2, maximumFractionDigits: 2});",
            "const tickAmount = amount;",
        ),
        (
            "dashboard lets market columns expand the page",
            "minmax(0, 1fr) minmax(0, 1.4fr)",
            "1fr 1.4fr",
        ),
        (
            "dashboard hides the ledger cutoff",
            "matched > pageRows ? 'Rows ' +",
            "false ? 'Rows ' +",
        ),
        (
            "dashboard uses a raw tape failure",
            "return 'The tape source could not be read. Try again.';",
            "return error.message;",
        ),
        (
            "dashboard displays a raw book state",
            "lookup(bookStates, b.state, 'Order book unavailable')",
            "b.state",
        ),
        (
            "dashboard displays a raw book reason",
            "lookup(tapeReasons, reason, 'Details are unavailable.')",
            "reason",
        ),
        (
            "dashboard sends exponent notation and fractions to the tape",
            "!/^[0-9]+$/.test(t) || Number(t) > maxReceiveTime",
            "Number(t) > maxReceiveTime",
        ),
        (
            "dashboard sends out-of-range times to the tape",
            "!/^[0-9]+$/.test(t) || Number(t) > maxReceiveTime",
            "!/^[0-9]+$/.test(t)",
        ),
        (
            "dashboard leaves the tape idle while the first request runs",
            "text('health', 'Loading');\n    tapePlaceholder('Loading tape…'",
            "text('health', 'Idle');\n    tapePlaceholder('Loading tape…'",
        ),
        (
            "dashboard offers setup advice before checking for a configured source",
            'id="tapeTitle">Checking for a tape…</h3>',
            'id="tapeTitle">No tape loaded</h3>',
        ),
        (
            "dashboard keeps checking after confirming no tape is configured",
            "tape();\n  } else noTape();",
            "tape();\n  }",
        ),
        (
            "dashboard offers setup advice after a configured tape fails",
            "tapePlaceholder('Tape unavailable', sample ?",
            "tapePlaceholder('No tape loaded', sample ?",
        ),
        (
            "dashboard displays a blank plot for a wallet without trades",
            "el('plot').hidden = !ready;",
            "el('plot').hidden = false;",
        ),
        (
            "dashboard leaves the empty fee section unexplained",
            "'No fills with a visible fee classification.'",
            "''",
        ),
        (
            "dashboard leaves the empty ledger unexplained",
            "'No activity rows in the saved snapshot.'",
            "''",
        ),
        (
            "dashboard leaves the empty bid side unexplained",
            "'No ' + side + ' at this time.'",
            "''",
        ),
        (
            "dashboard sends lookup feedback away from its control",
            '      <p class="notes" id="tapeMessage" role="status"></p>\n'
            '      <p class="notes" id="timeHelp" hidden>',
            '      <p class="notes" id="timeHelp" hidden>',
        ),
        (
            "dashboard removes the visible wallet label",
            '<label for="wallet">Public wallet address</label>',
            "",
        ),
        (
            "dashboard removes the visible market label",
            '<label for="assets">Market and outcome</label>',
            "",
        ),
        (
            "dashboard removes the visible time label",
            '<label for="time">Receive time (UTC)</label>',
            "",
        ),
        (
            "dashboard leaves the ledger scroll region unnamed",
            'aria-labelledby="ledgerTitle" tabindex="0"',
            'tabindex="0"',
        ),
        (
            "dashboard gives the picker an arrow cursor",
            "button, select { cursor: pointer; }",
            "button { cursor: pointer; }",
        ),
        (
            "dashboard removes the control hover feedback",
            "button:enabled:hover, select:enabled:hover",
            "button:enabled:focus, select:enabled:focus",
        ),
        (
            "dashboard removes the control press feedback",
            "button:enabled:active, select:enabled:active",
            "button:enabled:focus, select:enabled:focus",
        ),
        (
            "dashboard dims the light theme focus outline",
            "--focus: #005d87",
            "--focus: #e3a94d",
        ),
        (
            "dashboard dims the dark theme focus outline",
            "--focus: #ffd08a",
            "--focus: #3a5357",
        ),
        (
            "dashboard leaves missing values blank",
            "const unavailable = 'Not available';",
            "const unavailable = '';",
        ),
        (
            "dashboard loses which data each wallet warning affects",
            "lookup(walletSources, warning.endpoint || warning.source || warning.field, subject)",
            "subject",
        ),
        (
            "dashboard hides how often grouped warnings occurred",
            "(times > 1 ? ' (' + count.format(times) + ')' : '')",
            "''",
        ),
        (
            "dashboard shrinks the read-only promise",
            "color: var(--masthead-muted); font-size: 14px;",
            "color: var(--masthead-muted); font-size: 9px;",
        ),
        (
            "dashboard gives the headline the same treatment as supporting figures",
            "i === 0 ? 'metric principal' : 'metric'",
            "'metric'",
        ),
        (
            "dashboard hides an incomplete wallet snapshot beside marked net",
            "(a.complete === false || a.mark_incomplete || a.unpriced?.count)",
            "(a.mark_incomplete || a.unpriced?.count)",
        ),
        (
            "dashboard hides an incomplete mark beside marked net",
            "(a.complete === false || a.mark_incomplete || a.unpriced?.count)",
            "(a.complete === false || a.unpriced?.count)",
        ),
        (
            "dashboard hides unpriced inventory beside marked net",
            "(a.complete === false || a.mark_incomplete || a.unpriced?.count)",
            "(a.complete === false || a.mark_incomplete)",
        ),
        (
            "dashboard ignores the system dark setting",
            "(prefers-color-scheme: dark)",
            "(prefers-color-scheme: light)",
        ),
        (
            "dashboard restores unreadable dark theme labels",
            "--muted: #b9d1d2; --sea: #a2e5ce;",
            "--muted: #52696e; --sea: #a2e5ce;",
        ),
        (
            "dashboard keeps the previous depth while another outcome loads",
            "clearBook('Loading order book…');",
            "text('quote', 'Loading order book…');",
        ),
        (
            "dashboard publishes an obsolete successful lookup",
            "if (stale()) return;\n    showBook(result);",
            "showBook(result);",
        ),
        (
            "dashboard replaces an unchanged picker catalogue during polling",
            "if (options.length !== selector.options.length || options.some((option, i) =>\n"
            "    option.value !== selector.options[i].value || option.textContent !== selector.options[i].textContent)) {",
            "{",
        ),
        (
            "dashboard lets an older catalogue error replace the lookup result",
            "if (current !== inspection || previous !== bookRequest) return;",
            "if (current !== inspection) return;",
        ),
        (
            "dashboard polls depth while an interactive lookup is pending",
            "(!pendingBook && previous === bookRequest)",
            "previous === bookRequest",
        ),
        (
            "dashboard polls depth after a newer interactive lookup completes",
            "(!pendingBook && previous === bookRequest)",
            "!pendingBook",
        ),
        (
            "dashboard shows amount text the server rejects",
            "!decimalText.test(value)",
            "!value.trim()",
        ),
        (
            "dashboard hides amount text with a leading plus",
            "const decimalText = /^[+-]?",
            "const decimalText = /^-?",
        ),
        (
            "dashboard hides amount text with an exponent",
            "(?:[eE][+-]?\\d+)?$/",
            "$/",
        ),
        (
            "dashboard omits the chart scale values",
            "text('chartHigh', num(high, tickAmount));",
            "text('chartHigh', '');",
        ),
        (
            "dashboard omits the latest cash flow value",
            "'Latest ', numberNode(num(latest[1])), ' USDC.' + omitted",
            "omitted",
        ),
        (
            "dashboard omits the ledger's UTC timestamps",
            "(Number.isSafeInteger(r.timestamp) && utc(r.timestamp * 1000).slice(0, 19)) || unavailable,",
            "unavailable,",
        ),
        (
            "dashboard prints raw receive milliseconds",
            "const stamp = utc(b.t);",
            "const stamp = b.t;",
        ),
        (
            "dashboard hides a known receive range",
            "start && end && first <= health.last_ms ?",
            "false ?",
        ),
        (
            "dashboard guesses a receive range from only its end",
            "const first = sample ? 0 : health.first_ms;",
            "const first = health.first_ms ?? 0;",
        ),
        (
            "dashboard prints an inverted receive range",
            "start && end && first <= health.last_ms ?",
            "start && end ?",
        ),
        (
            "dashboard poll interrupts a slider drag",
            "if (loading || !dragging) syncSlider();",
            "syncSlider();",
        ),
        (
            "dashboard arrow key moves one millisecond",
            "Math.max(1, Math.round((last - first) / 100))",
            "1",
        ),
        (
            "dashboard arrow key at a limit asks again",
            "if (target === scrub.value) return;",
            "",
        ),
        (
            "dashboard arrow key leaves the recorded range",
            "Math.min(last, Math.max(first, Number(scrub.value) + way * step))",
            "Number(scrub.value) + way * step",
        ),
        (
            "dashboard drops the selected slider millisecond",
            "el('time').value = viewTime = scrub.value;",
            "el('time').value = viewTime = scrub.max;",
        ),
        (
            "dashboard leaves the prior ledger beside a public summary",
            "auditPanels(Boolean(a));",
            "auditPanels(true);",
        ),
        (
            "dashboard leaves the prior chart after a feed loss",
            "el('depth').hidden = true;",
            "el('depth').hidden = false;",
        ),
        (
            "dashboard exposes the masthead as navigation",
            '<header><div class="masthead">',
            '<header><nav class="masthead">',
        ),
    ]
)

CASES.extend(
    (
        label,
        "tests.test_packaging",
        "docs/DESIGN.md",
        phrase,
        "",
        "test_packaging.Package.test_dashboard_design",
    )
    for label, phrase in [
        ("dashboard leaves the visual direction unstated", "quiet, local, read-only tool"),
        (
            "dashboard leaves the headline choice unexplained",
            "Marked net leads a local audit because it includes open shares",
        ),
        (
            "dashboard leaves the colour choice unexplained",
            "Blue marks the desktop action and cash-flow line",
        ),
        (
            "dashboard leaves the layout choice unexplained",
            "side by side when there is room to compare",
        ),
        (
            "dashboard leaves the type choice unexplained",
            "System sans-serif keeps labels legible and loads locally",
        ),
    ]
)

CASES.extend(
    [
        (
            "serve the page without its icon permission",
            "polywitness.web.server",
            "Page.end_headers",
            "img-src 'self'; ",
            "",
            "test_web.LocalPage.test_icon",
        ),
        (
            "allow inline image data",
            "polywitness.web.server",
            "Page.end_headers",
            "img-src 'self'; ",
            "img-src 'self' data:; ",
            "test_web.LocalPage.test_icon",
        ),
        (
            "serve the icon as a web page",
            "polywitness.web.server",
            "Page.do_GET",
            'mime="image/png"',
            'mime="text/html"',
            "test_web.LocalPage.test_icon",
        ),
        (
            "answer requests made by another website",
            "polywitness.tape.api",
            "Handler.parse_request",
            'in ("cross-site", "same-site")',
            '== "never"',
            "test_web.LocalPage.test_cross_site_requests",
        ),
        (
            "refuse a link to the dashboard",
            "polywitness.tape.api",
            "Handler.parse_request",
            '!= "/"',
            '!= "?"',
            "test_web.LocalPage.test_cross_site_requests",
        ),
        (
            "refuse the IPv6 loopback tape",
            "polywitness.tape.client",
            "Client.__init__",
            '"::1", ',
            "",
            "tape.test_api.Queries.test_local_addresses",
        ),
        (
            "accept a tape URL with only a password",
            "polywitness.tape.client",
            "Client.__init__",
            "or parts.username is not None",
            "or parts.username",
            "tape.test_api.Queries.test_local_addresses",
        ),
        (
            "crash when the recording folder disappears before the report",
            "polywitness.tape.analyze",
            "within_recording",
            "        return True\n    for directory",
            "        return False\n    for directory",
            "tape.test_format.Format.test_analyze_moved_folder",
        ),
        (
            "ignore unknown tool arguments",
            "polywitness.mcp.tools",
            "Tools.invoke",
            "if name in ARGUMENTS and (extra",
            "if False and (extra",
            "test_mcp.Stdio.test_unknown_arguments",
        ),
        (
            "drop the README independence notice",
            "tests.test_packaging",
            "README.md",
            "It is not affiliated with, endorsed by, or sponsored by Polymarket.",
            "",
            "test_packaging.Package.test_independence_notice",
        ),
        (
            "drop the dashboard independence notice",
            "tests.test_packaging",
            "src/polywitness/web/static/index.html",
            "<br>Independent open-source project. Not affiliated with or endorsed by Polymarket.",
            "",
            "test_packaging.Package.test_independence_notice",
        ),
        (
            "drop the accounting notice from the footer",
            "tests.test_packaging",
            "src/polywitness/web/static/index.html",
            "Cash floor assigns no value to open shares. ",
            "",
            "test_packaging.Package.test_independence_notice",
        ),
        (
            "dashboard loses its mark",
            "tests.test_packaging",
            "src/polywitness/web/static/index.html",
            '<svg id="mark"',
            '<svg id="cube"',
            "test_packaging.Package.test_dashboard_order",
        ),
        (
            "dashboard announces every slider step",
            "tests.test_packaging",
            "src/polywitness/web/static/index.html",
            ' aria-live="off"',
            "",
            "test_packaging.Package.test_dashboard_order",
        ),
        (
            "dashboard repeats an unchanged status",
            "tests.test_packaging",
            "src/polywitness/web/static/index.html",
            "if (el(id).textContent !== String(value)) el(id).textContent = value;",
            "el(id).textContent = value;",
            "test_packaging.Package.test_dashboard_order",
        ),
        (
            "dashboard shows raw recording milliseconds",
            "tests.test_packaging",
            "src/polywitness/web/static/index.html",
            "sample ? String(ms) + ' ms' : utc(Number(ms)) + ' UTC'",
            "String(ms) + ' ms'",
            "test_packaging.Package.test_dashboard_order",
        ),
    ]
)

CASES.extend(
    [
        (
            "ledger pages overlap",
            "polywitness.wallet.ledger",
            "Ledger.page",
            "offset : offset + limit",
            "offset : offset + limit + 1",
            "test_web.LocalPage.test_ledger_pages",
        ),
        (
            "ledger pages renumber filtered rows",
            "polywitness.wallet.ledger",
            "Ledger.page",
            "row=i + 1",
            "row=offset + 1",
            "test_web.LocalPage.test_ledger_pages",
        ),
        (
            "ledger accepts a negative offset",
            "polywitness.wallet.ledger",
            "Ledger.page",
            "if offset < 0:",
            "if False:",
            "test_web.LocalPage.test_ledger_pages",
        ),
        (
            "ledger accepts an endless search",
            "polywitness.wallet.ledger",
            "Ledger.select",
            "if len(search) > MAX_SEARCH:",
            "if False:",
            "test_web.LocalPage.test_ledger_pages",
        ),
        (
            "ledger search is case sensitive",
            "polywitness.wallet.ledger",
            "Ledger.select",
            "search.strip().casefold()",
            "search.strip()",
            "test_web.LocalPage.test_ledger_pages",
        ),
        (
            "ledger ignores the action",
            "polywitness.wallet.ledger",
            "Ledger.select",
            "(not action or self.action(row) == action)",
            "True",
            "test_web.LocalPage.test_ledger_pages",
        ),
        (
            "ledger page forgets the filter",
            "polywitness.web.server",
            "Lookup.dispatch",
            'ledger.page(int(params.get("offset", 0)), *chosen)',
            'ledger.page(int(params.get("offset", 0)))',
            "test_web.LocalPage.test_ledger_pages",
        ),
        (
            "ledger export ignores the filter",
            "polywitness.web.server",
            "Lookup.dispatch",
            "ledger.csv(*chosen)[1]",
            "ledger.csv()[1]",
            "test_web.LocalPage.test_ledger_pages",
        ),
        (
            "ledger export claims to be JSON",
            "polywitness.web.server",
            "Lookup.run",
            '"text/csv" if path.endswith(".csv")',
            '"application/json" if path.endswith(".csv")',
            "test_web.LocalPage.test_ledger_pages",
        ),
        (
            "ledger store never evicts",
            "polywitness.web.server",
            "Ledgers.keep",
            "len(self.saved) > 8 or",
            "False or",
            "test_web.LocalPage.test_ledger_survives_later_audits",
        ),
        (
            "ledger store ignores its row limit",
            "polywitness.web.server",
            "Ledgers.keep",
            "rows > LEDGER_ROWS and",
            "False and",
            "test_web.LocalPage.test_ledger_survives_later_audits",
        ),
        (
            "ledger store drops the only ledger",
            "polywitness.web.server",
            "Ledgers.keep",
            "len(self.saved) > 1",
            "len(self.saved) > 0",
            "test_web.LocalPage.test_ledger_survives_later_audits",
        ),
        (
            "ledger in use is evicted first",
            "polywitness.web.server",
            "Ledgers.get",
            "self.saved.move_to_end(key)",
            "pass",
            "test_web.LocalPage.test_ledger_survives_later_audits",
        ),
        (
            "cached audit points at a discarded ledger",
            "polywitness.web.server",
            "WalletAudits.compute",
            "(cached[3] is None or app.ledgers.get(cached[3]))",
            "True",
            "test_web.LocalPage.test_cached_audit_restores_its_ledger",
        ),
        (
            "ledger ID ignores completeness",
            "polywitness.wallet.ledger",
            "Ledger.__init__",
            "[FIELDS, self.complete]",
            "[FIELDS]",
            "wallet.test_ledger.Rows.test_identity",
        ),
        (
            "ledger ID ignores content",
            "polywitness.wallet.ledger",
            "Ledger.__init__",
            'digest.update(json.dumps(row).encode() + b"\\n")',
            "pass",
            "wallet.test_ledger.Rows.test_identity",
        ),
        (
            "ledger keeps nonfinite amounts",
            "polywitness.wallet.ledger",
            "plain",
            "math.isfinite(value)",
            "True",
            "wallet.test_ledger.Rows.test_damaged_values",
        ),
        (
            "ledger treats true as a timestamp",
            "polywitness.wallet.ledger",
            "plain",
            "type(value) is int",
            "isinstance(value, int)",
            "wallet.test_ledger.Rows.test_damaged_values",
        ),
        (
            "ledger sorts true as a timestamp",
            "polywitness.wallet.ledger",
            "timestamp",
            "type(value) is int",
            "isinstance(value, int)",
            "wallet.test_ledger.Rows.test_order",
        ),
        (
            "ledger export runs spreadsheet formulas",
            "polywitness.wallet.ledger",
            "cell",
            'return "\'" + value',
            "return value",
            "wallet.test_ledger.Rows.test_csv_formulas",
        ),
        (
            "ledger export misses indented formulas",
            "polywitness.wallet.ledger",
            "cell",
            "value.lstrip()[:1]",
            "value[:1]",
            "wallet.test_ledger.Rows.test_csv_formulas",
        ),
        (
            "ledger export quotes negative amounts",
            "polywitness.wallet.ledger",
            "cell",
            "float(value)",
            'float("x")',
            "wallet.test_ledger.Rows.test_csv_formulas",
        ),
        (
            "ledger export hides an incomplete history",
            "polywitness.wallet.ledger",
            "Ledger.csv",
            '"yes" if self.complete else "no"',
            '"yes"',
            "wallet.test_ledger.Rows.test_damaged_values",
        ),
        (
            "ledger command ignores the filter",
            "polywitness.cli",
            "wallet_command",
            "ledger.csv(args.kind, args.search, args.market)",
            "ledger.csv()",
            "wallet.test_ledger.Rows.test_command",
        ),
        (
            "dashboard shows a late ledger page",
            "tests.test_packaging",
            "src/polywitness/web/static/index.html",
            "if (request === ledgerRequest) showRows(page);",
            "showRows(page);",
            "test_packaging.Package.test_dashboard_order",
        ),
        (
            "dashboard keeps rows after a failed page",
            "tests.test_packaging",
            "src/polywitness/web/static/index.html",
            "    renderLedger([], 'The rows could not be loaded.');\n",
            "",
            "test_packaging.Package.test_dashboard_order",
        ),
        (
            "dashboard search keeps the old page",
            "tests.test_packaging",
            "src/polywitness/web/static/index.html",
            "  ledger.q = el('term').value.trim();\n  return loadRows(0);",
            "  ledger.q = el('term').value.trim();\n  return loadRows(ledger.offset);",
            "test_packaging.Package.test_dashboard_order",
        ),
        (
            "dashboard loses focus on the last page",
            "tests.test_packaging",
            "src/polywitness/web/static/index.html",
            "  if (active === older && older.disabled) newer.focus();\n",
            "",
            "test_packaging.Package.test_dashboard_order",
        ),
        (
            "dashboard skips rows between pages",
            "tests.test_packaging",
            "src/polywitness/web/static/index.html",
            "turnPage(pageRows)",
            "turnPage(pageRows + 1)",
            "test_packaging.Package.test_dashboard_order",
        ),
        (
            "dashboard export drops the filter",
            "tests.test_packaging",
            "src/polywitness/web/static/index.html",
            "get('ledger.csv', {id: key, action, q, ...only}",
            "get('ledger.csv', {id: key}",
            "test_packaging.Package.test_dashboard_order",
        ),
        (
            "dashboard ledger ignores a new wallet",
            "tests.test_packaging",
            "src/polywitness/web/static/index.html",
            "  ++ledgerRequest;\n  el('action')",
            "  el('action')",
            "test_packaging.Package.test_dashboard_order",
        ),
        (
            "dashboard pages an unfinished search",
            "tests.test_packaging",
            "src/polywitness/web/static/index.html",
            "ledger && !ledger.loading",
            "ledger",
            "test_packaging.Package.test_dashboard_order",
        ),
        (
            "dashboard downloads the previous wallet",
            "tests.test_packaging",
            "src/polywitness/web/static/index.html",
            "  ledger = null;\n  ++ledgerRequest;\n",
            "",
            "test_packaging.Package.test_dashboard_order",
        ),
        (
            "dashboard shows an unreadable history as empty",
            "tests.test_packaging",
            "src/polywitness/web/static/index.html",
            "ledger.complete ?\n    'No activity",
            "true ?\n    'No activity",
            "test_packaging.Package.test_dashboard_order",
        ),
        (
            "dashboard hides a partial ledger",
            "tests.test_packaging",
            "src/polywitness/web/static/index.html",
            "ledger.complete ? '' :",
            "true ? '' :",
            "test_packaging.Package.test_dashboard_order",
        ),
        (
            "dashboard rounds small ledger amounts to zero",
            "tests.test_packaging",
            "src/polywitness/web/static/index.html",
            "num(r.size, exact)",
            "num(r.size)",
            "test_packaging.Package.test_dashboard_order",
        ),
        (
            "dashboard loses focus after a failed page",
            "tests.test_packaging",
            "src/polywitness/web/static/index.html",
            "includes(document.activeElement)) el('term').focus();",
            "includes(document.activeElement)) ;",
            "test_packaging.Package.test_dashboard_order",
        ),
        (
            "ledger page rounds amounts",
            "polywitness.web.server",
            "Lookup.run",
            'path == "/api/wallet"\n',
            'path in ("/api/wallet", "/api/ledger")\n',
            "test_web.LocalPage.test_ledger_pages",
        ),
        (
            "ledger export ignores the deadline",
            "polywitness.wallet.ledger",
            "Ledger.csv",
            "time_left()",
            "None",
            "test_web.LocalPage.test_ledger_pages",
        ),
        (
            "ledger search misses a zero token",
            "polywitness.wallet.ledger",
            "Ledger.select",
            "row[column] is not None",
            "row[column]",
            "wallet.test_ledger.Rows.test_token_search",
        ),
        (
            "audit accepts another wallet's rows",
            "polywitness.wallet.verify",
            "verified_snapshot",
            "if owner.strip().lower() != address:",
            "if False:",
            "wallet.test_ledger.Rows.test_misplaced_wallet",
        ),
        (
            "ledger command overwrites the saved history",
            "polywitness.cli",
            "wallet_command",
            'args.out.resolve().is_relative_to((home() / "wallets").resolve())',
            "False",
            "wallet.test_ledger.Rows.test_command",
        ),
        (
            "MCP refuses null arguments",
            "polywitness.mcp.tools",
            "Tools.invoke",
            "{} if args is None else args",
            "args",
            "test_mcp.Stdio.test_empty_arguments",
        ),
        (
            "dashboard stacks repeated exports",
            "tests.test_packaging",
            "src/polywitness/web/static/index.html",
            "  if (source.saving) return;\n",
            "",
            "test_packaging.Package.test_dashboard_order",
        ),
    ]
)

if __name__ == "__main__":
    for entry in CASES:
        run(entry)
    print(f"{len(CASES)} rejected by assertion, zero errors", file=sys.stdout)
