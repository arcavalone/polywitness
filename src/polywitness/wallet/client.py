import json
import time
from urllib.parse import urlencode

from ..http import (
    Offline,
    RemoteError,
    Response,
    TokenBucket,
    Urllib,
    parse_retry_after,
    time_left,
)
from .normalize import INVALID, normalize_address, numeric

DATA = "https://data-api.polymarket.com/v2"
PROFILE = "https://polymarket.com/api/profile/userData"
MARKETS = "https://gamma-api.polymarket.com/markets"
EVENTS = "https://gamma-api.polymarket.com/events"
COMBO_ENDPOINTS = ("combo_activity", "combo_positions")
COMBO_PAGE = dict(combo_activity=500, combo_positions=100)
ENDPOINTS = ("activity", "trades", "positions", "closed_positions")
# Descending sorts for showing one page at a time. A collection never asks for one.
SORTS = dict(positions="CURRENT_VALUE", closed_positions="TIMESTAMP")


PAGE_MAX = 1000


class CursorRefused(RemoteError):
    pass


class PaginationError(ValueError):
    pass


class CursorRepeated(PaginationError):
    pass


def query(endpoint, address, limit, cursor, end, activity_type, sort=None):
    if (
        endpoint not in ENDPOINTS + COMBO_ENDPOINTS
        or type(limit) is not int
        or not 1 <= limit <= PAGE_MAX
        or (sort is not None and sort != SORTS.get(endpoint))
    ):
        raise ValueError("invalid page")
    params = dict(user=normalize_address(address), limit=limit)
    if cursor is not None:
        if not isinstance(cursor, str) or not cursor:
            raise ValueError("invalid cursor")
        params["cursor"] = cursor
    if endpoint in COMBO_ENDPOINTS:
        params["limit"] = min(limit, COMBO_PAGE[endpoint])
        if endpoint == "combo_positions":
            params.update(updated_after=0, sort_by="UPDATED", sort_direction="ASC")
        endpoint = endpoint.removeprefix("combo_") + "/combos"
    elif endpoint in ("activity", "trades"):
        params["start"] = 1
        if end is not None:
            params["end"] = end
        if endpoint == "activity":
            params.update(
                sort_by="TIMESTAMP", sort_direction="DESC", exclude_deposits_withdrawals="false"
            )
            if activity_type is not None:
                params["type"] = activity_type
        else:
            params["taker_only"] = "false"
    else:
        params.update(sort_by="TIMESTAMP", sort_direction="ASC", status="CLOSED")
        if endpoint == "positions":
            params.update(status="OPEN", include_archived="true")
        if sort is not None:
            params.update(sort_by=sort, sort_direction="DESC")
        endpoint = "positions"
    return DATA + "/" + endpoint, params


def page_envelope(result, limit, cursor=None):
    try:
        rows = result["data"]
        pagination = result["pagination"]
        more = pagination["has_more"]
        following = pagination["next_cursor"]
    except (KeyError, TypeError) as exc:
        raise PaginationError("invalid page response") from exc
    if (
        not isinstance(rows, list)
        or len(rows) > limit
        or not all(isinstance(r, dict) for r in rows)
        or type(more) is not bool
        or more != (following is not None)
        or (more and (not rows or not isinstance(following, str) or not following))
    ):
        raise PaginationError("invalid page response")
    if following is not None and following == cursor:
        raise CursorRepeated("invalid page response")
    return rows, following


class PolymarketClient:
    def __init__(self, transport=None, bucket=None, retries=2, sleep=time.sleep):
        self.transport = transport or Urllib()
        self.bucket = bucket or TokenBucket(3)
        self.retries = retries
        self.sleep = sleep

    def get(self, url, **params):
        query = url + "?" + urlencode(params, doseq=True)
        for attempt in range(self.retries + 1):
            self.bucket.wait()
            timeout = time_left()
            if timeout is not None:
                # Dashboard requests share one budget across every page and bucket wait.
                reply = self.transport.request(query, timeout=timeout)
                time_left()
                return reply.json()
            try:
                response = self.transport.request(query)
            except Offline:
                raise
            except OSError:
                if attempt == self.retries:
                    raise
                self.sleep(2**attempt)
                continue
            if attempt == self.retries or (response.status != 429 and response.status < 500):
                return response.json()
            self.sleep(parse_retry_after(response.headers, response.body) or 2**attempt)

    def page(
        self,
        endpoint,
        address,
        limit=50,
        cursor=None,
        *,
        end=None,
        activity_type=None,
        sort=None,
    ):
        url, params = query(endpoint, address, limit, cursor, end, activity_type, sort)
        try:
            result = self.get(url, **params)
        except RemoteError as exc:
            if cursor is not None and exc.status == 400:
                try:
                    detail = json.loads(exc.body)
                except ValueError:
                    detail = None
                if isinstance(detail, dict) and detail.get("error") == "invalid cursor":
                    raise CursorRefused(Response(exc.status, exc.body.encode(), {})) from exc
            raise
        return page_envelope(result, params["limit"], cursor)

    def events(self, slug):
        rows = self.get(EVENTS, slug=slug)
        if rows == []:
            return None
        if (
            not isinstance(rows, list)
            or len(rows) != 1
            or not isinstance(rows[0], dict)
            or rows[0].get("slug") != slug
            or not isinstance(rows[0].get("markets"), list)
        ):
            raise ValueError("invalid event response")
        event = rows[0]
        markets = []
        for market in event["markets"]:
            if not isinstance(market, dict) or not isinstance(market.get("conditionId"), str):
                raise ValueError("invalid event response")
            outcomes = market.get("outcomes")
            if isinstance(outcomes, str):
                try:
                    outcomes = json.loads(outcomes)
                except ValueError as exc:
                    raise ValueError("invalid event response") from exc
            if not isinstance(outcomes, list) or not all(isinstance(s, str) for s in outcomes):
                raise ValueError("invalid event response")
            markets.append(
                dict(
                    conditionId=market["conditionId"].lower(),
                    active=market.get("active"),
                    outcomes=outcomes,
                    negRiskMarketID=market.get("negRiskMarketID"),
                )
            )
        return dict(
            slug=slug,
            negRiskAugmented=event.get("negRiskAugmented"),
            negRiskMarketID=event.get("negRiskMarketID"),
            markets=markets,
        )

    def markets(self, ids):
        requested = {cid.lower() for cid in ids}
        found = {}
        for closed in ("false", "true"):
            missing = sorted(requested - found.keys())
            if not missing:
                break
            rows = self.get(MARKETS, condition_ids=missing, closed=closed, limit=len(missing))
            if not isinstance(rows, list):
                raise ValueError("invalid market response")
            for row in rows:
                if not isinstance(row, dict) or not isinstance(row.get("conditionId"), str):
                    raise ValueError("invalid market response")
                cid = row["conditionId"].lower()
                previous = found.get(cid)
                if previous is not None and (
                    json.dumps(previous, sort_keys=True) != json.dumps(row, sort_keys=True)
                ):
                    raise ValueError("invalid market response")
                found[cid] = row
        return found

    def summary(self, address):
        address = normalize_address(address)

        def data(route, **params):
            payload = self.get(DATA + "/" + route, user=address, **params)["data"]
            return payload if isinstance(payload, dict) else {}

        def preview_sum(values):
            try:
                return sum(numeric(v, signed=True) for v in values)
            except INVALID:
                return None

        def rank(value):
            return None if not value or value == "0" else value

        p = self.get(PROFILE, address=address) or {}
        if isinstance(p, list):
            p = p[0]
        if not isinstance(p, dict):
            p = {}
        stats = data("user-stats")
        value = data("value")
        preview_limit = 25
        preview = self.get(
            DATA + "/positions",
            user=address,
            limit=preview_limit,
            sort_by="CURRENT_VALUE",
            sort_direction="DESC",
        )
        positions, _ = page_envelope(preview, preview_limit)
        owned = []
        for row in positions:
            wallet = row.get("proxy_wallet")
            if not isinstance(wallet, str):
                continue
            try:
                wallet = normalize_address(wallet)
            except ValueError:
                continue
            if wallet == address:
                owned.append(row)

        windows = {}
        for period in ("day", "week", "month", "all"):
            board = data("leaderboard", time_period=period)
            windows[period] = dict(
                pnl=board.get("pnl"),
                pnl_rank=rank(board.get("rank_pnl")),
                volume=board.get("volume"),
                volume_rank=rank(board.get("rank_volume")),
            )
        profile = dict(
            name=p.get("name") or p.get("pseudonym"),
            pseudonym=p.get("pseudonym"),
            bio=p.get("bio"),
            image=p.get("profileImage"),
            verified=bool(p.get("verifiedBadge")),
            joined=p.get("createdAt") or stats.get("join_date"),
            taker_tier=p.get("takerTierName") or p.get("takerTier"),
            proxy_wallet=p.get("proxyWallet") or address,
        )
        details = dict(
            markets_traded=stats.get("trades"),
            largest_win=stats.get("biggest_win"),
            views=stats.get("views"),
            portfolio_value=value.get("value"),
            open_positions_preview_value=preview_sum(row.get("current_value") for row in owned),
            open_unrealized_preview=preview_sum(row.get("unrealized_pnl") for row in owned),
            all_time_pnl=stats.get("all_time_pnl"),
        )
        series, month = [
            data("user-pnl", interval=i, fidelity="1d").get("points") for i in ("all", "1m")
        ]
        return dict(
            address=address,
            profile=profile,
            stats=details,
            open_positions_preview_excluded=len(positions) - len(owned),
            windows=windows,
            pnl_series=series,
            pnl_series_1m=month,
            sources={"official": [DATA, PROFILE]},
            errors={},
        )
