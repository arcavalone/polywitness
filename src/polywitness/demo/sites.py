"""Synthetic Hyperliquid and Pump.fun replies. Nothing here opens a connection."""

from ..wallet import pumpfun
from ..wallet.forensics import FEE_ERA
from ..wallet.hyperliquid import HyperliquidClient
from ..wallet.pumpfun import SolanaClient, encode

DAY = 86400
# Profit after fees and funding at the start of each day. The fills come half a day before
# the points that first show them.
RESULTS = "0 0 -11.8 22.4 -14.5 31.2 48.612 20.3 64.9 81.75 120.4 97.312 141.06 164.512".split()
VOLUME = "0 0 4000 4000 4000 4000 5640 5640 5640 10640 10640 10640 10640 10640".split()
DEPOSIT = 5000


def days(first):
    """The history since one day, starting from zero."""
    start = float(RESULTS[first])
    dated = [((FEE_ERA + i * DAY) * 1000, float(v)) for i, v in enumerate(RESULTS)][first:]
    return dict(
        accountValueHistory=[[when, f"{DEPOSIT + v:.3f}"] for when, v in dated],
        pnlHistory=[[when, f"{v - start:.3f}"] for when, v in dated],
        vlm=str(int(VOLUME[-1]) - int(VOLUME[first])),
    )


def perp(coin, size, entry, value, unrealized, funding, liquidation):
    return dict(
        type="oneWay",
        position=dict(
            coin=coin,
            szi=size,
            entryPx=entry,
            positionValue=value,
            unrealizedPnl=unrealized,
            leverage=dict(type="cross", value=10),
            liquidationPx=liquidation,
            cumFunding=dict(allTime=funding, sinceOpen=funding, sinceChange="0.0"),
        ),
    )


def fill(day, coin, side, direction, price, size, closed, fee):
    when = int((FEE_ERA + (day + 0.5) * DAY) * 1000)
    row = dict(time=when, coin=coin, side=side, dir=direction, px=price, sz=size)
    return dict(row, closedPnl=closed, fee=fee, feeToken="USDC")


class DemoHyperliquid(HyperliquidClient):
    """Answer like the public service, so the demo runs the same code as a real wallet."""

    address = "0x" + "0" * 39 + "1"

    def read(self, kind, user=None, dex=None):
        if kind == "portfolio":
            last = len(RESULTS) - 1
            first = dict(day=last - 1, week=last - 7, month=0, allTime=0)
            return [[name, days(start)] for name, start in first.items()]
        if kind == "clearinghouseState":
            held = [
                perp("BTC", "0.06", "40000.0", "2490.0", "90.0", "1.2", None),
                perp("ETH", "-2.0", "2500.0", "4960.0", "40.0", "-0.5", "4870.0"),
            ]
            return dict(assetPositions=[] if dex else held)
        if kind == "spotClearinghouseState":
            return dict(balances=[dict(coin="USDC", total="5164.512", hold="745.0")])
        if kind == "userFills":
            return [
                fill(8, "ETH", "A", "Open Short", "2500.0", "2.0", "0.0", "2.25"),
                fill(5, "BTC", "A", "Close Long", "41000.0", "0.04", "40.0", "0.738"),
                fill(1, "BTC", "B", "Open Long", "40000.0", "0.1", "0.0", "1.8"),
            ]
        if kind == "frontendOpenOrders":
            if dex:
                return []
            return [
                dict(
                    timestamp=(FEE_ERA + 9 * DAY) * 1000,
                    coin="BTC",
                    side="A",
                    orderType="Limit",
                    limitPx="45000.0",
                    sz="0.06",
                    isTrigger=False,
                    triggerPx="0.0",
                    reduceOnly=True,
                )
            ]
        if kind == "perpDexs":
            return [None, dict(name="demo")]
        return "unifiedAccount"


def key(name):
    return encode(name.encode().ljust(32, b"."))


def signed(name):
    return encode(name.encode().ljust(64, b"."))


def pack(order, **values):
    """Write an event in the published field order, with zero for every other field."""
    raw = b""
    for name, kind in order:
        size = pumpfun.SIZES[kind]
        value = values.get(name, 0)
        if kind == "key":
            raw += pumpfun.decode(value) if value else bytes(size)
        else:
            raw += int(value).to_bytes(size, "little", signed=kind == "i64")
    return raw


class DemoSolana(SolanaClient):
    """Two made-up coins: one bought and partly sold on the curve, one bought later."""

    address = key("Polywitness demo wallet")
    first = key("Made-up coin one")
    second = key("Made-up coin two")
    # Day, kind, coin units, lamports before fees and fee in lamports.
    history = (
        (9, "amm buy", 250_000_000, 500_000_000, 6_250_000),
        (8, "failed", 0, 0, 0),
        (6, "curve sell", 400_000_000_000, 600_000_000, 7_500_000),
        (3, "curve buy", 1_000_000_000_000, 1_000_000_000, 12_500_000),
        (1, "deposit", 0, 10_000_000_000, 0),
    )

    def call(self, method, *params):
        if method == "getBalance":
            return dict(value=9_073_750_000)
        if method == "getTokenAccountsByOwner":
            held = [(self.first, 600_000_000_000), (self.second, 250_000_000)]
            main = params[1]["programId"] == pumpfun.TOKEN_PROGRAMS[0]
            return dict(value=[self.holding(*row) for row in held] if main else [])
        if method == "getSignaturesForAddress":
            listed = [
                dict(signature=signed(row[1]), err="made up" if row[1] == "failed" else None)
                for row in self.history
            ]
            names = [row["signature"] for row in listed]
            before = params[1].get("before")
            return listed[names.index(before) + 1 :] if before in names else listed
        return next(self.transaction(*r) for r in self.history if signed(r[1]) == params[0])

    def holding(self, mint, units):
        amount = dict(amount=str(units), decimals=6)
        info = dict(mint=mint, owner=self.address, tokenAmount=amount)
        return dict(account=dict(data=dict(parsed=dict(info=info))))

    def transaction(self, day, kind, units, lamports, fee):
        program, _, side = kind.partition(" ")
        coin = self.second if program == "amm" else self.first
        inner = []
        outer = dict(programId=key("Made-up program"), accounts=[], data="1")
        if side:
            common = dict(user=self.address, timestamp=FEE_ERA + day * DAY)
            if program == "curve":
                outer["programId"] = pumpfun.CURVE
                body = pack(
                    pumpfun.CURVE_FIELDS,
                    mint=coin,
                    token_amount=units,
                    is_buy=side == "buy",
                    quote_amount=lamports,
                    fee=fee,
                    **common,
                )
            else:
                outer["programId"] = pumpfun.AMM
                outer["data"] = encode(min(pumpfun.SWAPS))
                outer["accounts"] = [self.address] * 3 + [coin, pumpfun.WRAPPED]
                body = pack(
                    pumpfun.SWAP_FIELDS,
                    base_amount=units,
                    quote_amount=lamports,
                    user_quote_amount=lamports + fee,
                    lp_fee=fee,
                    **common,
                )
            name = "curve" if program == "curve" else side
            tags = {kind: tag for (_, tag), kind in pumpfun.TRADES.items()}
            data = encode(pumpfun.EVENT + tags[name] + body)
            event = dict(programId=outer["programId"], data=data, stackHeight=2)
            inner.append(dict(index=0, instructions=[event]))
        amount = dict(mint=coin, uiTokenAmount=dict(decimals=6))
        meta = dict(err=None, innerInstructions=inner)
        meta |= dict(preTokenBalances=[], postTokenBalances=[amount])
        return dict(meta=meta, transaction=dict(message=dict(instructions=[outer])))
