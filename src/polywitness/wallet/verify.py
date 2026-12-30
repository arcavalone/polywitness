"""Offline audit of a local snapshot, including endpoint completeness."""

from .breakdown import Trace, breakdown
from .claim import beyond, check
from .collector import (
    ATTEMPTS,
    FILE_ERRORS,
    FILES,
    HISTORIES,
    RECORDS,
    SNAPSHOTS,
    WALK_VERSION,
    directory,
    file_for,
    fingerprint,
    local_files,
    matches_signature,
    read,
    valid_progress,
)
from .comparison import MAX_CLOCK, comparison, valid_clock
from .forensics import INVALID, audit, finite_result, numeric, signed_delta
from .normalize import combo_condition, normalize_address


def metadata(root):
    try:
        meta = read(root, "meta", None)
        if meta is None and not file_for(root, "meta").exists():
            if not any(local_files(root)):
                return {}
    except FILE_ERRORS:
        meta = None
    if (
        not isinstance(meta, dict)
        or type(meta.get("complete")) is not bool
        or ("walk" in meta and type(meta["walk"]) is not int)
    ):
        return {name: dict(reason="unreadable_file") for name in FILES}
    for name in FILES:
        progress = meta.get(name)
        if not isinstance(progress, dict):
            meta[name] = dict(reason="unreadable_file")
            continue
        if not valid_progress(progress, name if meta.get("walk") == WALK_VERSION else None):
            meta[name] = dict(reason="unreadable_file")
    if "generation" in meta and not isinstance(meta["generation"], str):
        meta.pop("generation")
    return meta


def read_snapshot(root):
    """Only publish an audit of the bytes we actually hashed and decoded."""
    for attempt in range(ATTEMPTS):
        current = metadata(root)
        if not current:
            if attempt:
                # Recovery may move the old receipt before publishing its replacement.
                changed = True
                continue
            raise ValueError(
                "No local snapshot. Run polywitness wallet collect <address> first."
            )
        meta = current
        activity = []
        unreadable = set()
        combos = set()
        signatures = {}
        for name in HISTORIES:
            try:
                signatures[name] = fingerprint(
                    file_for(root, name),
                    activity if name == "activity" else None,
                    combos=combos if name == "trades" else None,
                )
            except FILE_ERRORS as exc:
                signatures[name] = {}
                progress = meta[name]
                # Complete histories already fail the signature check and retain
                # their readable prefix for the existing mismatch diagnostic.
                if not progress.get("complete") and not (
                    isinstance(exc, FileNotFoundError) and progress.get("count", 0) == 0
                ):
                    if name == "activity":
                        activity.clear()
                    unreadable.add(name)
        snapshots = {}
        for name in SNAPSHOTS:
            signatures[name] = {}
            expected = dict if name in RECORDS else list
            try:
                value = read(root, name, expected(), signatures[name])
                if not isinstance(value, expected):
                    raise ValueError("invalid snapshot")
                snapshots[name] = expected() if "earlier_whole" in meta[name] else value
            except FILE_ERRORS:
                snapshots[name] = expected()
                unreadable.add(name)
        after = metadata(root)
        try:
            changed = meta != after
        except RecursionError:
            changed = True
        mismatches = set()
        for name, actual in signatures.items():
            progress = meta.get(name, {})
            if progress.get("complete") and not matches_signature(progress, actual):
                mismatches.add(name)
        if not changed and not mismatches and not unreadable:
            break
    combos.update(cid for row in snapshots["closed_positions"] if (cid := combo_condition(row)))
    return meta, activity, snapshots, mismatches, unreadable, changed, combos


def verify(home, address, claimed_pnl=None, default_fee_rate=None, *, claim_timestamp=None):
    return verified_snapshot(
        home, address, claimed_pnl, default_fee_rate, claim_timestamp=claim_timestamp
    )[0]


def verified_snapshot(
    home,
    address,
    claimed_pnl=None,
    default_fee_rate=None,
    *,
    claim_timestamp=None,
    trace=None,
):
    if claim_timestamp is not None and claimed_pnl is None:
        raise ValueError("claim_timestamp requires claimed_pnl")
    if claim_timestamp is not None and not valid_clock(claim_timestamp):
        raise ValueError(
            f"claim_timestamp must be integer Unix seconds from 1 through {MAX_CLOCK}"
        )
    address = normalize_address(address)
    meta, activity, snapshots, mismatches, unreadable, changed, combos = read_snapshot(
        directory(home, address)
    )
    for owner in {str(row["proxy_wallet"]) for row in activity if row.get("proxy_wallet")}:
        if owner.strip().lower() != address:
            raise ValueError("This wallet folder holds rows from another wallet.")
    incomplete = []
    mark_incomplete = False
    coverage = {}
    folder_complete = meta.get("complete") is True and all(
        meta.get(name, {}).get("complete") is True for name in FILES
    )
    for endpoint in FILES:
        progress = meta.get(endpoint, {})
        reason = progress.get("reason", "partial_walk")
        complete = progress.get("complete") is True
        if (
            meta.get("complete")
            and type(meta.get("walk")) is int
            and meta.get("walk", WALK_VERSION) < WALK_VERSION
        ):
            complete = False
            reason = "legacy_receipt"
        elif changed:
            complete = False
            reason = "generation_changed"
        elif endpoint in unreadable:
            complete = False
            reason = "unreadable_file"
        elif complete and endpoint in mismatches:
            complete = False
            reason = (
                "stored_history_mismatch" if endpoint in HISTORIES else "generation_changed"
            )
        elif complete and (meta.get("walk") != WALK_VERSION or not meta.get("generation")):
            complete = False
            reason = "legacy_receipt" if folder_complete else "partial_walk"
        coverage[endpoint] = dict(
            complete=complete, pages=progress.get("pages", 0), count=progress.get("count", 0)
        )
        for key in ("end", "excluded", "repeated", "zero_clock"):
            if key in progress:
                coverage[endpoint][key] = progress[key]
        if "earlier_whole" in progress:
            coverage[endpoint].update(count=0, pages=0)
            incomplete.append(
                dict(reason="earlier_snapshot", endpoint=endpoint, count=progress["count"])
            )
        if endpoint in ("positions", "markets") and not complete:
            mark_incomplete = True
        if endpoint == "markets" and progress.get("estimated"):
            coverage[endpoint]["estimated"] = progress["estimated"]
            mark_incomplete = True
        if not complete:
            warning = dict(reason=reason, endpoint=endpoint, count=coverage[endpoint]["count"])
            if endpoint == "events" and progress.get("missing"):
                warning["missing_events"] = progress["missing"]
            incomplete.append(warning)
    trace = Trace() if trace is None else trace
    result = audit(
        activity,
        snapshots["markets"],
        snapshots["positions"],
        default_fee_rate,
        combo_ids=combos,
        closed_positions=snapshots["closed_positions"],
        events=snapshots["events"],
        combo_activity=snapshots["combo_activity"],
        combo_positions=snapshots["combo_positions"],
        certified=frozenset(name for name, value in coverage.items() if value["complete"]),
        activity_end=meta["activity"].get("end"),
        trace=trace,
    )
    result["cash_by_market"] = breakdown(
        result,
        trace,
        activity,
        snapshots,
        end=meta["activity"].get("end"),
        listed=coverage["positions"]["complete"] and coverage["closed_positions"]["complete"],
    )
    result["mark_incomplete"] |= mark_incomplete
    result["reasons"].extend(incomplete)
    covered = all(r["complete"] for r in coverage.values())
    if not folder_complete and covered:
        result["reasons"].append(dict(reason="snapshot_in_progress"))
    result["complete"] = folder_complete and covered
    if not result["complete"]:
        scope = (
            f"Totals use only the activity rows read ({len(activity)}). "
            "Missing or unreadable data may affect the estimates."
        )
        result["totals_scope"] = (scope + " " + result.get("totals_scope", "")).rstrip()
    result.update(
        address=address,
        coverage=coverage,
        generation=meta.get("generation") if result["complete"] else None,
    )
    stated = claimed_pnl
    if claimed_pnl is not None:
        try:
            exact_claim = numeric(claimed_pnl, signed=True, exact=True)
            claimed_pnl = float(exact_claim)
        except INVALID:
            claimed_pnl = None
            result["reasons"].append(dict(reason="invalid_value", field="claimed_pnl"))
        result["claimed_pnl"] = claimed_pnl
        result["reconstructed_minus_claim"] = {
            k: signed_delta(result[k], claimed_pnl)
            if claimed_pnl is not None and result[k] is not None
            else None
            for k in ("floor_net", "mark_to_market_net")
        }
        difference = result["reconstructed_minus_claim"]["mark_to_market_net"]
        tolerance = result["tolerance"]
        result["claim_differs"] = (
            result["complete"]
            and not result["mark_incomplete"]
            and difference is not None
            and tolerance is not None
            and beyond(result, exact_claim)
        )
        if result["claim_differs"]:
            result["reasons"].append(
                dict(reason="claim_difference", difference=difference, tolerance=tolerance)
            )
    result["incomplete_walk_warning"] = any(
        r["reason"] != "claim_difference" for r in result["reasons"]
    )
    result["venue_estimate"] = comparison(result, activity, snapshots, claim_timestamp)
    result = finite_result(result)
    if "claimed_pnl" in result:
        result["claim_check"] = check(result, stated, claim_timestamp)
    return result, activity
