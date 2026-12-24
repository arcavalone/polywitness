"""One self-contained page for a wallet result. It runs no script and loads nothing."""

import re
from collections import Counter
from datetime import UTC, datetime, timedelta
from html import escape

from .. import __version__
from .breakdown import NET_LINES
from .claim import UNSETTLED
from .comparison import valid_clock
from .forensics import SEPARATE_CASH
from .notices import excluded, summarize

MARKETS = 200
VERDICTS = {
    "consistent": "Consistent",
    "different": "Different",
    "cannot_tell": "Cannot tell",
}
LINES = {
    "sells": "Sales",
    "payouts": "Payouts",
    "merges": "Merges",
    "conversion_releases": "Conversion releases",
    "buys": "Purchases",
    "splits": "Splits",
    "rewards": "Rewards",
    "rebates": "Rebates",
    "fees": "Separate fees",
    **{name: name.replace("_", " ").capitalize() for name in SEPARATE_CASH.values()},
}
STYLE = """
:root { color-scheme: light dark; }
body { max-width: 60rem; margin: 2rem auto; padding: 0 1rem; font: 16px/1.5 system-ui, sans-serif; }
h1 { font-size: 1.6rem; } h2 { font-size: 1.2rem; margin-top: 2rem; }
table { width: 100%; border-collapse: collapse; font-variant-numeric: tabular-nums; }
th, td { padding: .35rem .5rem; border-bottom: 1px solid #8886; text-align: right; overflow-wrap: anywhere; }
th:first-child, td:first-child { text-align: left; }
.total td { font-weight: 700; } .box { border: 2px solid #888; padding: .5rem 1rem; }
.scroll { overflow-x: auto; } code { overflow-wrap: anywhere; }
"""


def money(value):
    return "Not available" if value is None else f"{round(value, 2) + 0:,.2f}"


def moment(seconds):
    if not valid_clock(seconds):
        return "Unknown"
    return (datetime(1970, 1, 1) + timedelta(seconds=seconds)).isoformat(" ") + " UTC"


def text(value):
    # Bidirectional controls in a market name could reorder the text around it.
    value = re.sub(r"[\u202a-\u202e\u2066-\u2069]", "", str(value))
    return escape(value.encode("utf8", "replace").decode("utf8"))


def rows(items, heads=()):
    head = "".join(f'<th scope="col">{text(h)}</th>' for h in heads)
    body = "".join(
        f"<tr{' class="total"' if total else ''}>"
        + "".join(f"<td>{text(cell)}</td>" for cell in cells)
        + "</tr>"
        for total, *cells in items
    )
    head = f"<thead><tr>{head}</tr></thead>" if head else ""
    return f'<div class="scroll"><table>{head}<tbody>{body}</tbody></table></div>'


def times(line):
    """Count saved rows apart from payouts that only the combo feed shows."""
    inferred = f" + {line['inferred']:,} inferred" if line["inferred"] else ""
    return f"{line['rows']:,}{inferred}"


def named(markets):
    """Two markets can share a title, so add the start of the ID where they do."""
    seen = Counter(market["title"] for market in markets)
    for market in markets:
        cid = market["condition_id"]
        name = market["title"] or f"Unnamed market {cid}"
        yield f"{name} ({cid})" if market["title"] and seen[market["title"]] > 1 else name


def worth(market):
    if not market["unpriced"]:
        return money(market["open_value"])
    return (
        f"{money(market['open_value'])}, some unpriced" if market["open_value"] else "No price"
    )


def totals(result):
    lines = result["cash_by_market"]["lines"]
    items = [
        (
            False,
            LINES[line],
            times(lines[line]),
            money(sign * lines[line]["cash"]),
        )
        for line, sign in NET_LINES.items()
        if line in lines
    ]
    items.append((True, "Cash floor", "", money(result["floor_net"])))
    items.append((False, "Value of open shares", "", money(result["mark_value"])))
    items.append((True, "Marked net", "", money(result["mark_to_market_net"])))
    return rows(items, ("Recorded cash", "Rows", "USDC"))


def by_market(detail):
    markets = detail["markets"]
    items = []
    for item in detail["other"]:
        name = LINES[item["line"]]
        if item["event_slug"]:
            name += f" in {item['event_slug']}, not assigned to one market"
        items.append((False, name, "", "", money(item["cash"]), "", money(item["cash"])))
    for market, name in zip(markets[:MARKETS], named(markets)):
        if market["left_out"]:
            name += f" ({market['left_out']:,} rows left out)"
        if market["inferred"]:
            name += f" ({market['inferred']:,} inferred)"
        value = worth(market)
        items.append(
            (
                False,
                name,
                money(market["paid"]),
                money(market["received"]),
                money(market["cash"]),
                value,
                money(market["net"]),
            )
        )
    if rest := markets[MARKETS:]:
        missing = sum(m["unpriced"] for m in rest)
        note = f", {missing:,} with missing prices" if missing else ""
        items.append(
            (False, f"{len(rest):,} other markets{note}")
            + tuple(
                money(sum(m[key] for m in rest))
                for key in ("paid", "received", "cash", "open_value", "net")
            )
        )
    return rows(items, ("Market", "Paid", "Received", "Cash", "Open value", "Result"))


def claim_box(claim):
    said = f"Claimed {money(claim['claimed_pnl'])} USDC"
    if claim["claim_timestamp"] is not None:
        said += f" at {moment(claim['claim_timestamp'])}"
    said = "" if claim["claimed_pnl"] is None else said + "."
    parts = [
        f"<h2>Claim check</h2><div class='box'><p><strong>{VERDICTS[claim['verdict']]}</strong></p>",
        f"<p>{text(said)} {text(claim['message'])}</p>",
    ]
    if claim["lowest"] is not None:
        parts.append(
            f"<p>Possible results at that time run from {money(claim['lowest'])} "
            f"to {money(claim['highest'])} USDC.</p>"
        )
    parts.extend(f"<p>{text(note)}</p>" for note in claim["notes"])
    return "".join(parts) + "</div>"


def page(result, *, ledger=None, synthetic=False):
    """Return the page as text. Every value from the venue is escaped."""
    detail = result["cash_by_market"]
    coverage = result["coverage"]
    end = coverage["activity"].get("end")
    # A claim that differs says nothing about the audit itself.
    reasons = [r for r in result["reasons"] if r["reason"] != "claim_difference"]
    sound = result["complete"] and not result["mark_incomplete"] and not reasons
    sound = sound and detail["agrees"]
    sound = sound and not detail["uncovered"] and not detail["balances_differ"]
    warnings = list(filter(None, [result.get("totals_scope")]))
    if result["unpriced"]["count"]:
        warnings.append("Open shares without a price are not included in the value.")
    if not detail["agrees"]:
        warnings.append("The lines and markets below do not add up to the totals.")
    if detail["uncovered"]:
        warnings.append(UNSETTLED["missing_source"])
    if detail["balances_differ"]:
        warnings.append(UNSETTLED["balances_differ"])
    warnings.extend(summarize(reasons))
    warnings.extend(excluded(reasons))
    outside = [
        (False, LINES[line], times(cash), money(cash["cash"]))
        for line, cash in detail["lines"].items()
        if line not in NET_LINES
    ]
    parts = [
        "<!doctype html><html lang='en'><head><meta charset='utf-8'>",
        "<meta http-equiv='Content-Security-Policy' content=\"default-src 'none'; "
        "style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'\">",
        "<meta name='referrer' content='no-referrer'>",
        "<meta name='viewport' content='width=device-width, initial-scale=1'>",
        f"<title>Polywitness wallet result</title><style>{STYLE}</style></head><body>",
        "<h1>Wallet result</h1>",
        "<p><strong>Synthetic demo data.</strong></p>" if synthetic else "",
        f"<p>Wallet <code>{text(result['address'])}</code><br>",
        f"Activity recorded up to {text(moment(end))}<br>",
        "Status: "
        + ("complete" if sound else "<strong>incomplete, see the warnings</strong>")
        + "</p>",
        claim_box(result["claim_check"]) if "claim_check" in result else "",
        "<h2>Where the total comes from</h2>",
        totals(result),
        "<p>An inferred payout comes from the combo feed and has no saved activity row.</p>"
        if any(line["inferred"] for line in detail["lines"].values())
        else "",
        "<h2>Result by market</h2>",
        "<p>Conversion releases come first, then the markets by size of gain or loss. Cash is what was received less what was paid. "
        "A conversion moves shares between the questions of one event, so a single "
        "question's result can look one-sided.</p>",
        by_market(detail),
    ]
    if outside:
        parts += [
            "<h2>Not part of the total</h2>",
            rows(outside, ("Recorded cash", "Rows", "USDC")),
        ]
    parts += [
        "<h2>Warnings</h2>",
        "<ul>" + "".join(f"<li>{text(line)}</li>" for line in warnings) + "</ul>"
        if warnings
        else "<p>None.</p>",
        f"<p>{detail['left_out_rows']:,} saved rows were left out of the total.</p>",
        "<h2>Coverage</h2>",
        rows(
            [
                (
                    False,
                    name.replace("_", " ").capitalize(),
                    f"{part['count']:,}",
                    "Yes" if part["complete"] else "No",
                )
                for name, part in coverage.items()
            ],
            ("Saved data", "Rows", "Complete"),
        ),
        "<h2>About this page</h2>",
        "<p>The cash floor gives open shares no value. The marked net values them at the prices "
        "saved when the wallet was collected, which can be later than the activity above. "
        "All amounts are in USDC. This is a reconstruction from public data, not a statement "
        "from the venue. Anyone can edit a saved page, so collect the wallet yourself to "
        "confirm it.</p>",
        f"<p>Made with Polywitness {text(__version__)} on "
        f"{datetime.now(UTC).strftime('%Y-%m-%d %H:%M')} UTC.",
        f" Ledger <code>{text(ledger)}</code>." if ledger else "",
        " Independent open-source project. Not affiliated with or endorsed by Polymarket.</p>",
        "</body></html>\n",
    ]
    return "".join(parts)
