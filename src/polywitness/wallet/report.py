"""Stable numeric JSON and a human-readable receipt."""

import json
import math
from datetime import UTC, datetime, timedelta
from pathlib import Path

from ..tape.analyze import atomic
from .forensics import PAYOUT_TOLERANCE, SEPARATE_CASH


def render(value, *, strict=False):
    if isinstance(value, float):
        if not math.isfinite(value):
            if strict:
                raise ValueError("nonfinite number in wallet output")
            return "null"
        return format(value, ".10f")
    if isinstance(value, dict):
        return (
            "{"
            + ", ".join(
                json.dumps(k, allow_nan=not strict) + ": " + render(v, strict=strict)
                for k, v in sorted(value.items())
            )
            + "}"
        )
    if isinstance(value, (list, tuple)):
        return "[" + ", ".join(render(v, strict=strict) for v in value) + "]"
    return json.dumps(value, ensure_ascii=True, allow_nan=not strict)


def amount(value, spec=".8f"):
    return "unknown" if value is None or not math.isfinite(value) else format(value, spec)


def literal(value):
    return (
        "`"
        + str(value)
        .encode("utf8", "replace")
        .decode("utf8")
        .replace("`", "\\u0060")
        .replace("|", "\\u007c")
        .replace("<", "\\u003c")
        .replace("\n", " ")
        .replace("\r", " ")
        + "`"
    )


def comparison_lines(item):
    def stamp(value):
        # Platform time conversion can reject valid UTC years on Windows.
        if value is None:
            return "unknown"
        return (datetime(1970, 1, 1, tzinfo=UTC) + timedelta(seconds=value)).isoformat()

    clock = item["timing"]
    lines = [
        "",
        "## Venue-style estimate (experimental)",
        "",
        f"Activity cutoff {stamp(clock['activity_end'])}. Claim time {stamp(clock['claim_timestamp'])}.",
        f"Timing check {literal(clock['status'])}. Last-event times do not date price marks. "
        "Activity counts include the separate combo feed.",
        "",
    ]
    for key in ("activity", "positions"):
        part = clock[key]
        lines.append(
            f"- {key} — latest {stamp(part['latest'])}, {part['after_claim']} after claim, "
            f"{part['after_end']} after activity cutoff, {part['unknown']} unknown."
        )
    if item.get("unavailable"):
        return lines + ["", f"Estimate withheld ({literal(item['unavailable'])})."]
    lines.extend(
        [
            "",
            f"Position estimate {amount(item['position_pnl'])} USDC. "
            "This uses reported positions and an inferred settlement allocation. "
            "It cannot independently verify the claim or change recorded cash.",
            "",
            f"- Market position totals {amount(item['market_rows'])} USDC",
            f"- Less estimated inactive outcome basis on settled events {amount(item['settled_basis'])} USDC",
            f"- Plus resolved combo payouts less entry costs {amount(item['resolved_combos'])} USDC",
            f"- Unique market positions {item['unique_positions']}, agreeing duplicate rows {item['duplicate_rows']}",
        ]
    )
    if item["resolved_combos"]:
        lines.append(
            "- Combo estimates use reported payouts and entry costs. Fee treatment can differ from the headline."
        )
    if item["minus_claim"] is not None:
        lines.append(
            f"- Position estimate minus claim {amount(item['minus_claim'], '+.8f')} USDC"
        )
    return lines


def accounting_sections(result):
    lines = []
    if pair := result.get("ordinary_reconciliation"):
        disagrees = any(r["reason"] == "net_disagreement" for r in result["reasons"])
        verdict = "disagree beyond" if disagrees else "agree within"
        lines.extend(
            [
                "",
                "Wallet realized and unrealized PnL and the average-cost total are not computed "
                "because conversions move shares between questions.",
                "",
                f"For ordinary lots and accounted combos, cash flow {amount(pair['cash_flow_net'])} USDC "
                f"and average cost {amount(pair['share_weighted_net'])} USDC {verdict} "
                f"the {amount(pair.get('tolerance', result['tolerance']))} USDC tolerance.",
            ]
        )
    failed = [r for r in result.get("reasons", ()) if r["reason"] == "conversion_unverified"]
    if result.get("converted_events") or failed:
        lines.extend(
            [
                "",
                "## Converted events",
                "",
                "| Slug | Conversions | Shares | Released (USDC) | Active / inactive | Floor (USDC) | Mark (USDC) |",
                "|---|---:|---:|---:|---:|---:|---:|",
            ]
        )
        for event in result["converted_events"]:
            lines.append(
                f"| {literal(event['event_slug'])} | {event['conversions']} | {amount(event['amount'])} | "
                f"{amount(event['released'])} | {event['questions']} / {event['inactive']} | "
                f"{amount(event['floor'])} | {amount(event['mark'])} |"
            )
        if failed:
            lines.append("")
        for reason in failed:
            checks = ", ".join(sorted({check["check"] for check in reason["checks"]}))
            lines.append(
                f"- Excluded {literal(reason['event_slug'])}. Failed checks {checks}. "
                f"{reason['excluded_rows']} rows, {amount(reason['paid'])} USDC paid and "
                f"{amount(reason['received'])} USDC received."
                + (" " + reason["note"] if "note" in reason else "")
            )
    if summary := result.get("combo_summary"):
        lines.extend(
            [
                "",
                "## Combo positions",
                "",
                f"{summary['accounted']} accounted, {summary['inferred_redeems']} inferred "
                f"{'redemption' if summary['inferred_redeems'] == 1 else 'redemptions'}, "
                f"{summary['unpriced']} unpriced, {summary['excluded']} excluded.",
            ]
        )
    return lines


def breakdown_lines(detail):
    shown = detail["markets"][:20]
    lines = [
        "",
        "## Largest results by market",
        "",
        f"{len(shown)} of {len(detail['markets'])} markets. `audit.json` holds the full list "
        "in `cash_by_market`.",
        "",
        "| Market | Cash (USDC) | Open shares (USDC) | Result (USDC) |",
        "|---|---:|---:|---:|",
    ]
    for market in shown:
        name = market["title"] or market["condition_id"]
        value = "no price" if market["unpriced"] else amount(market["open_value"])
        lines.append(
            f"| {literal(name)} | {amount(market['cash'])} | {value} | {amount(market['net'])} |"
        )
    for item in detail["other"]:
        name = f"{item['line']} in {item['event_slug']}"
        lines.append(f"| {literal(name)} | {amount(item['cash'])} | | {amount(item['cash'])} |")
    return lines


def markdown(result):
    lines = [
        "# Wallet audit",
        "",
        f"Wallet `{result.get('address', 'unknown')}`",
        "",
        "## Reconciliation",
        "",
    ]
    if "totals_scope" in result:
        lines += [result["totals_scope"], ""]
    lines += ["| Measure | USDC |", "|---|---:|"]
    for key in (
        "floor_net",
        "mark_to_market_net",
        "cash_flow_net",
        "share_weighted_net",
        "realized",
        "unrealized",
        "mark_value",
        "buys",
        "sells",
        "splits",
        "merges",
        "payouts",
        "conversion_releases",
    ):
        lines.append(f"| {key} | {amount(result[key])} |")
    for key in ("fees", "rebates", "rewards", *SEPARATE_CASH.values()):
        lines.append(f"| {key} (outside the nets) | {amount(result[key])} |")
    if summary := result.get("combo_summary"):
        lines.append(
            f"| combo_summary.open_entry_cost (outside the nets) | {amount(summary['open_entry_cost'])} |"
        )
    implied = result["implied_trade_fees"]
    lines += [
        "",
        f"Implied trade fees {amount(implied['estimate'])} USDC "
        f"(estimate derived from price and cash, {implied['covered']} rows covered, "
        f"{implied['uncomputable']} uncomputable).",
    ]
    if fees_excluded := implied.get("excluded_trades"):
        lines += ["", f"Uncomputable trades include {fees_excluded} from excluded conditions."]
    lines += [
        "",
        "Nets use the recorded trade cash, which includes any embedded fees. "
        "The estimate is never deducted. The fees line covers explicit FEE rows only.",
        "",
        "Zero-value REDEEM rows consume available shares and realize their remaining "
        "cost as a loss. Only positive payouts establish winners. Unplaced shares "
        "appear in the warnings.",
        "",
        "When several legs hold shares, a blank REDEEM needs exactly one venue price "
        f"within {PAYOUT_TOLERANCE} USDC per share of the payout. "
        "Multiple matches leave the shares unplaced and the payout in cash. "
        "For a sole remaining leg, a known venue price outside that tolerance also "
        "leaves a blank redemption unplaced. A named leg priced at zero also triggers "
        "this check. The warning lists the leg and both prices.",
    ]
    lines.extend(accounting_sections(result))
    if "venue_estimate" in result:
        lines.extend(comparison_lines(result["venue_estimate"]))
    if "claimed_pnl" in result:
        lines += [
            "",
            "## Reconstructed minus claim",
            "",
            f"Claimed PnL is {amount(result['claimed_pnl'])} USDC.",
            "",
        ]
        if result.get("venue_estimate", {}).get("timing", {}).get("status") != "same_cutoff":
            lines.extend(
                [
                    "These cash differences are arithmetic only. The time windows are unconfirmed.",
                    "",
                ]
            )
        for name, diff in result["reconstructed_minus_claim"].items():
            lines.append(f"- {name} {amount(diff, '+.8f')} USDC")
        if any(r["reason"] == "claim_difference" for r in result["reasons"]):
            lines += [
                "",
                "The marked estimate differs from the claim beyond the audit tolerance. "
                "Compare time windows, included cash flows and pricing before relying on either value.",
            ]
    if claim := result.get("claim_check"):
        verdict = claim["verdict"].replace("_", " ").capitalize()
        lines += ["", "## Claim check", "", f"**{verdict}.** {claim['message']}"]
        for note in claim["notes"]:
            lines += ["", note]
    if detail := result.get("cash_by_market"):
        lines += breakdown_lines(detail)
    lines += [
        "",
        "## Fee-visible fills",
        "",
        "| Role | Count | Count share | Dollars | Dollar share |",
        "|---|---:|---:|---:|---:|",
    ]

    def pct(v):
        return "unknown" if v is None else f"{v:.2%}"

    posture = result["posture"]
    for role in ("maker", "taker"):
        item = posture[role]
        lines.append(
            f"| {role} | {item['count']} | {pct(item['count_share'])} | {amount(item['dollars'], '.6f')} | {pct(item['dollar_share'])} |"
        )
    lines += [
        "",
        *(f"- {name} {posture[name]}" for name in ("pre_era", "fee_blind", "unclassifiable")),
        f"- Schedule conflicts included in unclassifiable: {posture.get('schedule_conflicts', 0)}",
        "",
        "Fee rates used for visibility are provisional. Historical rates are inferred "
        "from the fill date and market family. Recorded cash already includes trade fees.",
        *(
            f"- {name}: {count}"
            for name, count in sorted(posture.get("rate_sources", {}).items())
        ),
        "",
        "## Coverage and warnings",
        "",
        "Amounts above 1e15 USDC or shares are invalid. Venue marks must be between 0 and 1.",
        "",
        "A complete history is one descending read of a fixed window, from the first "
        "record to an end pinned five minutes before the walk began, followed by a "
        "matching read of its newest rows at a different page size, including at least "
        "the entire newest second with wallet activity. "
        "Activity after the pinned end is not in the receipt; coverage shows the end.",
        "",
    ]
    for reason in result.get("reasons", ()):
        if missing := reason.get("missing_events"):
            lines += ["Missing event records for " + ", ".join(map(literal, missing)) + ".", ""]
        if reason["reason"] == "uncertified_combo_feeds":
            lines += [
                "Combo feeds could not be verified. Check coverage before relying on these totals.",
                "",
            ]
        if reason["reason"] == "combo_excluded":
            lines += [
                f"Combo positions excluded across {len(reason['conditions'])} identified conditions "
                f"({reason['excluded_rows']} activity rows). Recorded cash paid "
                f"{amount(reason['paid'])} USDC and received {amount(reason['received'])} USDC.",
                "",
            ]
            for failure in reason.get("failures", ()):
                lines.append(
                    (
                        "- Unidentified token"
                        if failure["token_id"] is None
                        else f"- Token {literal(failure['token_id'])}"
                    )
                    + f" failed {literal(failure['failure'])}."
                    + (" " + failure["note"] if "note" in failure else "")
                )
            lines.append("")
    for name in (
        "incomplete_walk_warning",
        "converted_events",
        "combo_summary",
        "ordinary_reconciliation",
        "mark_incomplete",
        "unpriced",
        "unsupported_conversion",
        "winner_count",
        "coverage",
        "reasons",
    ):
        if name not in result:
            continue
        text = render(result.get(name, {})).replace("`", "\\u0060").replace("<", "\\u003c")
        lines.append(f"- {name} `{text}`")
    return "\n".join(lines) + "\n"


def write(result, out):
    atomic(Path(out) / "audit.json", render(result) + "\n")
    atomic(Path(out) / "audit.md", markdown(result))
