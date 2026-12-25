"""Synthetic venue replies for the overview page. Nothing here opens a connection."""

from ..wallet.client import PROFILE, PolymarketClient
from ..wallet.forensics import FEE_ERA

DAY = 86400
# Profit at the end of each day. The fills and the redeem below follow the same days.
RESULTS = [
    0,
    -1.1,
    -1.4,
    -6.2,
    -8.5,
    -12.3,
    -9,
    -3.4,
    2.6,
    6.1,
    4.2,
    9.8,
    126.4,
    130.87,
]


def held(address, token, title, outcome, size, average, price, **extra):
    paid = round(size * average, 2)
    fee = round(paid * 0.01, 2)
    return dict(
        dict(
            proxy_wallet=address,
            token_id=token,
            title=title,
            outcome=outcome,
            current_size=size,
            avg_price=average,
            current_price=price,
            current_value=round(size * price, 2),
            entry_cost_usdc=paid,
            entry_fees_usdc=fee,
            total_cost_usdc=round(paid + fee, 2),
            redeemable=False,
            unrealized_pnl=round(size * price - paid, 2),
        ),
        **extra,
    )


class DemoVenue(PolymarketClient):
    """Answer like the public service, so the demo runs the same code as a real wallet."""

    @staticmethod
    def now():
        return FEE_ERA + (len(RESULTS) - 1) * DAY

    def get(self, url, **params):
        if url == PROFILE:
            return dict(
                name="Demo wallet",
                bio="A made-up wallet with made-up figures.",
                createdAt="2026-01-05T09:00:00Z",
                takerTierName="Bronze",
            )
        route = url.rsplit("/", 1)[1]
        if route in ("positions", "activity", "trades"):
            rows = self.rows(route, params)
            return dict(data=rows, pagination=dict(has_more=False, next_cursor=None))
        return dict(data=self.figures(route, params))

    def figures(self, route, params):
        if route == "user-stats":
            pnl = dict(
                position_pnl=RESULTS[-1],
                realized_pnl=119.2,
                unrealized_pnl=11.67,
                fees_paid=-3.3,
                fees_refunded=0.4,
                maker_rebate=2.35,
                taker_rebate=0,
                reward_income=4.1,
                yield_income=0.62,
                referral_income=0,
                trade_count=5,
            )
            return dict(trades=4, views=27, all_time_pnl=pnl)
        if route == "value":
            return dict(value=88.35)
        if route == "leaderboard":
            pnl, volume, rank = dict(
                day=(4.47, 0, None), week=(139.87, 14.5, 2210), month=(130.87, 183.18, 1875)
            ).get(params["time_period"], (119.2, 183.18, 1902))
            return dict(pnl=pnl, volume=volume, rank_pnl=rank, rank_volume=rank and rank * 2)
        return dict(
            points=[
                dict(timestamp=FEE_ERA + i * DAY, position_pnl=value)
                for i, value in enumerate(RESULTS)
            ]
        )

    def rows(self, route, params):
        wallet = params["user"]
        rain, snow = "Rain by noon?", "Snow this weekend?"
        if route == "positions":
            if params["status"] == "OPEN":
                return [
                    held(wallet, "1", rain, "Rain", 105, 0.4, 0.55),
                    held(wallet, "2", rain, "Dry", 68, 0.51, 0.45),
                ]
            return [
                held(
                    wallet, "3", snow, "Snow", 0, 0.35, 0, entry_cost_usdc=70, realized_pnl=130
                ),
                held(
                    wallet, "4", snow, "Clear", 0, 0.6, 0, entry_cost_usdc=12, realized_pnl=-12
                ),
            ]
        # These add up to the all-time figures above.
        payments = [
            dict(day=day, type=kind, title=title, size=amount, usdc_size=amount)
            for day, kind, title, amount in (
                (12, "REDEEM", snow, 200),
                (10, "REWARD", rain, 1.6),
                (9, "MAKER_REBATE", rain, 0.85),
                (6, "REWARD", rain, 2.5),
                (5, "MAKER_REBATE", rain, 1.5),
            )
        ]
        fills = [
            (9, "SELL", rain, "Rain", 25, 0.58),
            (5, "BUY", rain, "Rain", 130, 0.4),
            (4, "BUY", rain, "Dry", 68, 0.51),
            (2, "BUY", snow, "Clear", 20, 0.6),
            (1, "BUY", snow, "Snow", 200, 0.35),
        ]
        rows = [] if route == "trades" else payments
        rows += [
            dict(
                day=day,
                type="TRADE",
                side=side,
                title=title,
                outcome=outcome,
                size=size,
                price=price,
                usdc_size=round(size * price, 2),
            )
            for day, side, title, outcome, size, price in fills
        ]
        rows.sort(key=lambda row: -row["day"])
        return [
            dict(row, proxy_wallet=wallet, timestamp=FEE_ERA + row["day"] * DAY)
            for row in rows
            if params.get("type") in (None, row["type"])
        ]
