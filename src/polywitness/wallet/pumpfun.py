"""Read a wallet's SOL, coins and Pump.fun trades from Solana's public node."""

import hashlib

from ..http import Budget, Busy, RemoteError, Response, Urllib, time_left
from .client import CursorRefused
from .sites import MARGIN, REPLY_BYTES, early, gather, post, usable

SITE = "The Solana node used for Pump.fun"
NODE = "https://api.mainnet-beta.solana.com/"
METHODS = ("getBalance", "getTokenAccountsByOwner", "getSignaturesForAddress", "getTransaction")
ALPHABET = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"
TOKEN_PROGRAMS = (
    "TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA",
    "TokenzQdBNbLqP5VEhdkAS6EPFLC1PHnBqCXEpPxuEb",
)
CURVE = "6EF8rrecthR5Dkzon8Nwu78hRvfCKubJ14M5uBEwF6P"
AMM = "pAMMBay6oceH9fJKBRHGP5D4bD4sWpmSwMn52FMfXEA"
# A curve event writes SOL as the all-zero address. PumpSwap uses the wrapped SOL mint.
NATIVE = "1" * 32
WRAPPED = "So" + "1" * 40 + "2"
SOL_DECIMALS = 9
COINS = 200
LISTED = 100
READS = 3
# Far above any real one, and small enough to decode well inside a second.
TRANSACTION_BYTES = 512 * 1024
# The node's errors about itself, not about one transaction: a block or its status not there
# yet, a node that is behind or keeps no history, storage out of reach, an internal error.
TEMPORARY = (-32004, -32005, -32011, -32014, -32016, -32019, -32603)

# The first eight bytes of an Anchor event call, then of each trade event.
EVENT = bytes.fromhex("e445a52e51cb9a1d")
TRADES = {
    (CURVE, bytes.fromhex("bddb7fd34ee661ee")): "curve",
    (CURVE, bytes.fromhex("6fb06d8b316cd5fb")): "rest",
    (AMM, bytes.fromhex("67f4521f2cf57777")): "buy",
    (AMM, bytes.fromhex("3e2f370aa503dc2a")): "sell",
}
# PumpSwap's own buys and sells. Its multi-hop swap has other accounts in places 3 and 4.
SWAPS = {
    bytes.fromhex(name)
    for name in (
        "66063d1201daebea",
        "c62e1552b4d9e870",
        "c2ab1c46684d5b2f",
        "b817ee6167c5d33d",
        "33e685a4017f83ad",
        "5df6823ce7e940b2",
    )
}
SIZES = dict(key=32, u64=8, i64=8, flag=1, text=4, shares=4)


def layout(text):
    return [part.split(":") for part in text.split()]


# The published field order, up to the last field that is used here.
CURVE_FIELDS = layout(
    "mint:key sol_amount:u64 token_amount:u64 is_buy:flag user:key timestamp:i64 "
    "virtual_sol_reserves:u64 virtual_token_reserves:u64 real_sol_reserves:u64 "
    "real_token_reserves:u64 fee_recipient:key fee_basis_points:u64 fee:u64 creator:key "
    "creator_fee_basis_points:u64 creator_fee:u64 track_volume:flag "
    "total_unclaimed_tokens:u64 total_claimed_tokens:u64 current_sol_volume:u64 "
    "last_update_timestamp:i64 ix_name:text mayhem_mode:flag cashback_fee_basis_points:u64 "
    "cashback:u64 buyback_fee_basis_points:u64 buyback_fee:u64 shareholders:shares "
    "quote_mint:key quote_amount:u64 virtual_quote_reserves:u64 real_quote_reserves:u64 "
    "holder_rewards_bps:u64 holder_rewards:u64 creator_fee_unclaimed:u64 "
    "quote_transfer_fee:u64 block0_fee:u64"
)
# A buy that completes a curve takes the rest from the coins of the future pool.
REST_FIELDS = layout(
    "user:key mint:key bonding_curve:key quote_mint:key timestamp:i64 base_out:u64 "
    "quote_in:u64 fee_basis_points:u64 fee:u64 creator_fee_basis_points:u64 creator_fee:u64 "
    "buyback_fee:u64 pool_base_reserves_before:u64 pool_quote_reserves_before:u64 "
    "pool_base_reserves_after:u64 pool_quote_reserves_after:u64"
)
SWAP_FIELDS = layout(
    "timestamp:i64 base_amount:u64 limit:u64 user_base_token_reserves:u64 "
    "user_quote_token_reserves:u64 pool_base_token_reserves:u64 "
    "pool_quote_token_reserves:u64 quote_amount:u64 lp_fee_basis_points:u64 lp_fee:u64 "
    "protocol_fee_basis_points:u64 protocol_fee:u64 quote_amount_lp:u64 "
    "user_quote_amount:u64 pool:key user:key user_base_token_account:key "
    "user_quote_token_account:key protocol_fee_recipient:key "
    "protocol_fee_recipient_token_account:key coin_creator:key "
    "coin_creator_fee_basis_points:u64 coin_creator_fee:u64"
)


class NodeError(RuntimeError):
    def __init__(self, code):
        self.code = code
        super().__init__("the node refused this call")


class SolanaClient:
    def __init__(self, transport=None, reads=None, others=None):
        self.transport = transport or Urllib()
        # The node refuses faster reads of transactions. One every two seconds is answered.
        self.reads = reads or Budget(0.5)
        self.others = others or Budget(2)

    def call(self, method, *params):
        if method not in METHODS:
            raise ValueError("unsupported read")
        (self.reads if method == "getTransaction" else self.others).spend()
        body = dict(jsonrpc="2.0", id=1, method=method, params=params)
        limit = TRANSACTION_BYTES if method == "getTransaction" else REPLY_BYTES
        reply = post(self.transport, NODE, body, limit)
        if error := reply.get("error"):
            code = error.get("code") if isinstance(error, dict) else None
            if code == 429:
                raise Busy("too many requests")
            raise NodeError(code)
        return reply["result"]


def decode(text):
    """Read base58. The bound keeps the arithmetic short for any reply."""
    if not isinstance(text, str) or not 0 < len(text) <= 4000:
        raise ValueError("invalid base58")
    n = 0
    for c in text:
        n = n * 58 + ALPHABET.index(c)
    zeros = len(text) - len(text.lstrip("1"))
    return b"\0" * zeros + n.to_bytes((n.bit_length() + 7) // 8)


def encode(raw):
    n, text = int.from_bytes(raw), ""
    while n:
        n, digit = divmod(n, 58)
        text = ALPHABET[digit] + text
    return "1" * (len(raw) - len(raw.lstrip(b"\0"))) + text


def sized(text, size):
    try:
        return len(decode(text)) == size
    except ValueError:
        return False


def solana_address(value):
    if not sized(value, 32):
        raise ValueError("expected a Solana address")
    return value


def scaled(units, decimals):
    """Exact decimal text for a whole number of the smallest units."""
    if units is None or decimals is None:
        return None
    text = str(units).rjust(decimals + 1, "0")
    split = len(text) - decimals
    return (text[:split] + "." + text[split:]).rstrip("0").rstrip(".")


def counted(value):
    """A 64-bit whole number, given as digits."""
    if not (isinstance(value, str) and value.isascii() and value.isdigit() and len(value) < 21):
        raise ValueError("invalid amount")
    return int(value)


def places(value):
    if type(value) is not int or not 0 <= value <= 255:
        raise ValueError("invalid decimals")
    return value


def balance(client, address):
    units = client.call("getBalance", address)["value"]
    if type(units) is not int or units < 0:
        raise ValueError("invalid balance")
    return scaled(units, SOL_DECIMALS)


def holdings(client, address):
    held = {}
    for program in TOKEN_PROGRAMS:
        chosen = dict(programId=program), dict(encoding="jsonParsed")
        for row in client.call("getTokenAccountsByOwner", address, *chosen)["value"]:
            info = row["account"]["data"]["parsed"]["info"]
            mint, amount = info["mint"], info["tokenAmount"]
            units, decimals = counted(amount["amount"]), places(amount["decimals"])
            if info["owner"] != address or not sized(mint, 32):
                raise ValueError("invalid account")
            before, same = held.get(mint, (0, decimals))
            if same != decimals:
                raise ValueError("invalid decimals")
            held[mint] = before + units, decimals
    return [
        dict(mint=mint, amount=scaled(units, decimals), decimals=decimals)
        for mint, (units, decimals) in sorted(held.items())
        if units
    ]


def overview(client, address):
    address = solana_address(address)
    found, errors = gather(
        SITE,
        dict(
            sol=lambda: balance(client, address),
            tokens=lambda: holdings(client, address),
        ),
    )
    tokens = found["tokens"]
    return dict(
        site="pumpfun",
        address=address,
        sol=found["sol"],
        tokens=None if tokens is None else tokens[:COINS],
        tokens_total=None if tokens is None else len(tokens),
        errors=errors,
    )


def fields(order, raw):
    """Read an event in its published order. Fields past the end stay unknown."""
    found, at = {}, 0
    for name, kind in order:
        part = raw[at : at + SIZES[kind]]
        at += SIZES[kind]
        if at > len(raw):
            break
        if kind in ("text", "shares"):
            # A length, then that many letters or entries of an address and a share.
            at += int.from_bytes(part, "little") * (34 if kind == "shares" else 1)
        elif kind == "key":
            found[name] = encode(part)
        elif kind == "flag":
            found[name] = {0: False, 1: True}[part[0]]
        else:
            found[name] = int.from_bytes(part, "little", signed=kind == "i64")
    return found


def decimals_of(meta):
    known = {}
    for row in [*meta["preTokenBalances"], *meta["postTokenBalances"]]:
        mint, value = row["mint"], places(row["uiTokenAmount"]["decimals"])
        known[mint] = value if known.get(mint, value) == value else None
    return known | {NATIVE: SOL_DECIMALS, WRAPPED: SOL_DECIMALS}


def pool_mint(found, tx, part):
    """The coin of the trader's own account, or of the pool's account with these reserves."""
    keys = [key["pubkey"] for key in tx["transaction"]["message"]["accountKeys"]]
    meta = tx["meta"]
    reserves = str(found.get(f"pool_{part}_token_reserves"))
    mints = {
        row["mint"]
        for row in [*meta["preTokenBalances"], *meta["postTokenBalances"]]
        if keys[row["accountIndex"]] == found.get(f"user_{part}_token_account")
    } or {
        row["mint"]
        for row in meta["preTokenBalances"]
        if row.get("owner") == found["pool"] and row["uiTokenAmount"]["amount"] == reserves
    }
    return mints.pop() if len(mints) == 1 else None


def curve_trade(found):
    # In real trades the fee contains the block 0 fee, and the creator fee contains the
    # holder rewards. How these two would change the cost is not known.
    extras = ("cashback", "quote_transfer_fee")
    plain = all(found.get(name) == 0 for name in extras)
    return dict(
        program="curve",
        side="buy" if found["is_buy"] else "sell",
        coin=(found["mint"], found["token_amount"]),
        quote=(found.get("quote_mint"), found.get("quote_amount")),
        fee=found["fee"] + found["creator_fee"] if plain else None,
        fee_mint=found.get("quote_mint"),
    )


def rest_trade(found):
    """What a completing buy took past the end of the curve. The curve part has its own event."""
    names = ("pool_quote_reserves_after", "pool_quote_reserves_before", "quote_in")
    after, before, amount = (found.get(name) for name in names)
    # The pool keeps the amount without the fees. Anything else is not understood.
    plain = after is not None and after - before == amount
    return dict(
        program="curve",
        side="buy",
        coin=(found["mint"], found.get("base_out")),
        quote=(found.get("quote_mint"), amount if plain else None),
        fee=found["fee"] + found["creator_fee"] if plain else None,
        fee_mint=found.get("quote_mint"),
    )


def swap_trade(found, tx, parent, side):
    accounts = parent.get("accounts") or []
    if decode(parent["data"])[:8] in SWAPS and len(accounts) > 4:
        base, quote = accounts[3], accounts[4]
    else:
        base, quote = pool_mint(found, tx, "base"), pool_mint(found, tx, "quote")
    # One of the two amounts contains the fees. Which one depends on the instruction.
    amounts = sorted((found["quote_amount"], found["user_quote_amount"]))
    names = ("lp_fee", "protocol_fee", "coin_creator_fee")
    fee = sum(found[name] for name in names) if names[-1] in found else None
    if fee is None or amounts[1] - amounts[0] != fee:
        amount = fee = None
    else:
        amount = amounts[0] if side == "buy" else amounts[1]
    coin, paid = (base, found["base_amount"]), (quote, amount)
    if base == WRAPPED and quote != WRAPPED:
        # A pool that prices SOL in the coin. The trader who sells it SOL buys the coin.
        # The coin amount is what the wallet paid or received, so the fee is already in it.
        if amount is not None:
            amount = amounts[1] if side == "buy" else amounts[0]
        coin, paid = (quote, amount), coin
        side = "sell" if side == "buy" else "buy"
    # The pool takes its fees in its own quote coin, whichever way the trade is shown.
    return dict(program="amm", side=side, coin=coin, quote=paid, fee=fee, fee_mint=quote)


def trade(item, parent, tx, address):
    """One of the program's own trade events for this wallet, or None."""
    program = item["programId"]
    if program not in (CURVE, AMM) or parent["programId"] != program:
        return None
    raw = decode(item["data"])
    kind = TRADES.get((program, raw[8:16]))
    if raw[:8] != EVENT or kind is None:
        return None
    order = dict(curve=CURVE_FIELDS, rest=REST_FIELDS).get(kind, SWAP_FIELDS)
    found = fields(order, raw[16:])
    if found["user"] != address:
        return None
    if kind == "curve":
        view = curve_trade(found)
    elif kind == "rest":
        view = rest_trade(found)
    else:
        view = swap_trade(found, tx, parent, kind)
    known = decimals_of(tx["meta"])
    coin, coin_units = view["coin"]
    quote, quote_units = view["quote"]
    return dict(
        time=found.get("timestamp"),
        program=view["program"],
        side=view["side"],
        coin_mint=coin,
        coin_amount=scaled(coin_units, known.get(coin)),
        quote_mint=quote,
        quote_amount=scaled(quote_units, known.get(quote)),
        # Where fee_mint is the quote coin, quote_amount is before this fee: a buyer paid it
        # on top, and a seller received that much less. Where fee_mint is the traded coin,
        # coin_amount is the wallet's own and already counts this fee. Never add the two.
        fee=scaled(view["fee"], known.get(view["fee_mint"])),
        fee_mint=view["fee_mint"],
        # Only the bonding curve proves that Pump.fun made the coin.
        pump_coin=view["program"] == "curve",
    )


def trades(tx, address):
    """This wallet's trades in one transaction, or None if the transaction failed."""
    meta = tx["meta"]
    if meta["err"] is not None:
        return None
    outer = tx["transaction"]["message"]["instructions"]
    groups = meta["innerInstructions"]
    if len(outer) > 256 or sum(len(group["instructions"]) for group in groups) > 1024:
        raise ValueError("too many instructions")
    shown = []
    outer = dict(enumerate(outer))
    for group in groups:
        # The calls that are open at this point, outermost first.
        calls = [outer[group["index"]]]
        for item in group["instructions"]:
            height = item["stackHeight"]
            if type(height) is not int or not 2 <= height <= len(calls) + 1:
                raise ValueError("invalid call depth")
            del calls[height - 1 :]
            shown.append(trade(item, calls[-1], tx, address))
            calls.append(item)
    return [row for row in shown if row is not None]


def marked(address, signature):
    """A cursor that only this wallet can use. Another wallet's would skip trades."""
    return signature + "." + hashlib.sha256(address.encode()).hexdigest()[:16]


def rows(client, address, kind, cursor):
    address = solana_address(address)
    if kind != "trades":
        raise ValueError("unknown kind of rows")
    last = None
    if cursor:
        last = cursor.partition(".")[0]
        if not sized(last, 64):
            raise ValueError("invalid cursor")
        if cursor != marked(address, last):
            raise CursorRefused(Response(409, b"", {}))
    with usable(SITE):
        return history(client, address, last)


def temporary(error):
    """No time, no connection, too many requests or a node in trouble. Asking later may work."""
    if isinstance(error, NodeError):
        return error.code in TEMPORARY
    return isinstance(error, (OSError, RemoteError))


def history(client, address, last):
    chosen = dict(limit=LISTED) if last is None else dict(limit=LISTED, before=last)
    listed = client.call("getSignaturesForAddress", address, chosen)
    if not isinstance(listed, list) or len(listed) > LISTED:
        raise ValueError("invalid list")
    options = dict(encoding="jsonParsed", maxSupportedTransactionVersion=1)
    shown, asked, read, unread, failed = [], 0, 0, 0, 0
    more = len(listed) == LISTED
    for item in listed:
        signature = item["signature"]
        if not sized(signature, 64):
            raise ValueError("invalid signature")
        if item.get("err") is not None:
            failed += 1
            last = signature
            continue
        left = time_left()
        # Leave room for one spaced read, so that the reads made so far are not lost.
        if asked == READS or (asked and left is not None and left < 3):
            more = True
            break
        try:
            # A later read ends early enough to return the rows of the reads before it.
            with early(MARGIN if asked else 0):
                reply = client.call("getTransaction", signature, options)
            found = trades(reply, address)
        except Exception as exc:
            if temporary(exc):
                if not asked:
                    raise
                # What was read is returned, and the next page starts at this one.
                more = True
                break
            # Asking for this one again would end here for ever.
            unread += 1
        else:
            if found is None:
                failed += 1
            else:
                read += 1
                shown += [dict(row, signature=signature) for row in found]
        asked += 1
        last = signature
    return dict(
        rows=shown,
        read=read,
        unread=unread,
        failed=failed,
        next=marked(address, last) if more else None,
    )
