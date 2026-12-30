"""Compare temporally compatible readings and attach independently scoped activity."""

from decimal import Decimal, localcontext

from .catalog import AMOUNTS, CONTEXT, DAY, FACTS, Problem, require_mode
from .public import HISTORY, SCOPE, STATS, amount, millis, reading_at


def reading(raw):
    if any(abs(Decimal(raw[k])) > 10**15 for k in AMOUNTS if k in raw):
        raise Problem("Reading exceeds the app's supported range.")
    return dict(
        site="polymarket",
        address=raw["address"].lower(),
        demo=False,
        metric="Position PnL",
        asOf=raw["as_of_ms"],
        unit="USD",
        value=float(raw["position_pnl"]),
        exact=raw["position_pnl"],
        evidence={k: raw[field] for k, field in FACTS.items() if field in raw},
        activity=[],
    )


def daily(public, address, window):
    history = public.data(HISTORY, address, interval="all", fidelity="1d")
    if history.get("fidelity") != "1d":
        raise Problem("Daily history returned a different resolution.")
    samples = history.get("points")
    if not isinstance(samples, list) or not 2 <= len(samples) <= 10000:
        raise Problem("Need at least two dated PnL samples.")
    now = public.clock()
    cutoff = now - {"day": 1, "week": 7, "month": 30}[window] * DAY
    values = {}
    for sample in samples:
        t = millis(sample.get("timestamp")) if isinstance(sample, dict) else None
        if not t or t > now or t in values:
            raise Problem(
                "Invalid, future or duplicate daily timestamp. No change was inferred."
            )
        values[t] = sample
    times = sorted(values)
    i = len(times) - 1
    while i >= 0 and times[i] > cutoff:
        i -= 1
    if i < 0 or i == len(times) - 1:
        raise Problem(
            "Insufficient dated coverage for the requested window. No zero baseline was substituted."
        )
    chosen = times[i:]
    if any(amount(values[t].get("position_pnl")) is None for t in chosen):
        raise Problem("Missing daily PnL inside the window.")
    old, fresh = (reading_at(address, values[t], now) for t in (chosen[0], chosen[-1]))
    return old, fresh, dict(window=window, times=chosen, asOf=now)


def changes(public, args):
    source = args["source"]
    details = {}
    extra = {}
    notes = [
        "Only changes in realized and open PnL are used for the split. Fees are shown as costs. Rebates, refunds and rewards are context. Never add them twice.",
        "Missing components and an unknown residual are null. Events near a change do not establish its cause.",
    ]
    if source == "sample":
        require_mode(args)
        result = public.engine("changes", sample=True)
        details.update(
            wallet="Cedar", source_note="Invented sample. No public wallet was queried."
        )
    else:
        if source == "history":
            require_mode(args, ["address"], ["window", "activity_limit"])
            old, fresh, extra = daily(public, args["address"], args.get("window", "week"))
            details.update(
                endpoint=HISTORY,
                window=extra["window"],
                samples=len(extra["times"]),
                checked_at_ms=extra["asOf"],
                source_note="Daily endpoints, including any partial day. The actual times define the comparison. Component changes need values at both endpoints.",
                scope=SCOPE,
            )
        elif source == "refresh":
            require_mode(args, ["address", "before"], ["activity_limit"])
            old = args["before"]
            if old["address"].lower() != args["address"] or old["as_of_ms"] >= public.clock():
                raise Problem("Supply an older reading for this same wallet.")
            fresh = public.summary(args["address"])["reading"]
            details.update(
                endpoint=STATS,
                source_note="Caller-supplied starting observation and the latest published reading.",
                scope=SCOPE,
            )
        else:
            require_mode(args, ["before", "after"])
            old, fresh = args["before"], args["after"]
            details.update(
                source_note="Both readings are caller-supplied. Their source has not been independently verified."
            )
        if source == "refresh" and old["as_of_ms"] == fresh["as_of_ms"]:
            raise Problem(
                "The venue has not published a newer observation. Keep the earlier reading."
            )
        if (
            old["address"].lower() != fresh["address"].lower()
            or old["as_of_ms"] >= fresh["as_of_ms"]
        ):
            raise Problem("Use two strictly ordered readings for the same proxy wallet.")
        prior, current = reading(old), reading(fresh)
        with localcontext() as ctx:
            ctx.prec = 64
            details["context_changes_usdc"] = {
                key: format(Decimal(fresh[key]) - Decimal(old[key]), "f")
                if key in fresh and key in old
                else None
                for key in CONTEXT
            }
        notes.append(
            "Context fields overlap. Economic PnL includes wallet income. Deposits and withdrawals are transfers, not profit."
        )
        details.update(address=current["address"], before=old, after=fresh)
        if args.get("activity_limit"):
            page = public.page(
                "activity", dict(address=current["address"], limit=args["activity_limit"])
            )
            current["activity"] = [dict(item, ms=item["timestamp_ms"]) for item in page["rows"]]
            details["activity_page"] = dict(
                source=page["source"],
                read_at_ms=page["as_of_ms"],
                rows_checked=page["count"],
                excluded=page["excluded"],
                next_cursor=page["next_cursor"],
                scope="One newest activity page filtered to (from_ms,to_ms]. Continue via get_activity. An empty match does not prove no activity.",
            )
        result = public.engine("changes", old=prior, fresh=current, **extra)
    missing = [row["label"] for row in result["components"] if row["delta"] is None]
    result["incomplete"] = result["incomplete"] or bool(missing)
    if source != "sample" and not args.get("activity_limit"):
        notes.append(
            "Activity was not requested. An empty events list says nothing about trading."
        )
    if result["unexplained_usd"] not in (None, 0):
        notes.append(
            "The reported components do not sum to the change. The remainder is unresolved."
        )
    return dict(
        source=source,
        sample=source == "sample",
        **details,
        **result,
        component_coverage="partial" if missing else "both endpoints",
        missing_components=missing,
        activity_requested=bool(args.get("activity_limit")),
        notes=notes,
    )
