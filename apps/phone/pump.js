// Event layouts and program addresses from wallet/pumpfun.py.
const spec = {
  curve: "6EF8rrecthR5Dkzon8Nwu78hRvfCKubJ14M5uBEwF6P",
  amm: "pAMMBay6oceH9fJKBRHGP5D4bD4sWpmSwMn52FMfXEA",
  native: "1".repeat(32),
  wrapped: "So" + "1".repeat(40) + "2",
  tokens: [
    "TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA",
    "TokenzQdBNbLqP5VEhdkAS6EPFLC1PHnBqCXEpPxuEb",
  ],
  layout: {
    curve: [
      ["mint", "key"],
      ["sol_amount", "u64"],
      ["token_amount", "u64"],
      ["is_buy", "flag"],
      ["user", "key"],
      ["timestamp", "i64"],
      ["virtual_sol_reserves", "u64"],
      ["virtual_token_reserves", "u64"],
      ["real_sol_reserves", "u64"],
      ["real_token_reserves", "u64"],
      ["fee_recipient", "key"],
      ["fee_basis_points", "u64"],
      ["fee", "u64"],
      ["creator", "key"],
      ["creator_fee_basis_points", "u64"],
      ["creator_fee", "u64"],
      ["track_volume", "flag"],
      ["total_unclaimed_tokens", "u64"],
      ["total_claimed_tokens", "u64"],
      ["current_sol_volume", "u64"],
      ["last_update_timestamp", "i64"],
      ["ix_name", "text"],
      ["mayhem_mode", "flag"],
      ["cashback_fee_basis_points", "u64"],
      ["cashback", "u64"],
      ["buyback_fee_basis_points", "u64"],
      ["buyback_fee", "u64"],
      ["shareholders", "shares"],
      ["quote_mint", "key"],
      ["quote_amount", "u64"],
      ["virtual_quote_reserves", "u64"],
      ["real_quote_reserves", "u64"],
      ["holder_rewards_bps", "u64"],
      ["holder_rewards", "u64"],
      ["creator_fee_unclaimed", "u64"],
      ["quote_transfer_fee", "u64"],
      ["block0_fee", "u64"],
    ],
    rest: [
      ["user", "key"],
      ["mint", "key"],
      ["bonding_curve", "key"],
      ["quote_mint", "key"],
      ["timestamp", "i64"],
      ["base_out", "u64"],
      ["quote_in", "u64"],
      ["fee_basis_points", "u64"],
      ["fee", "u64"],
      ["creator_fee_basis_points", "u64"],
      ["creator_fee", "u64"],
      ["buyback_fee", "u64"],
      ["pool_base_reserves_before", "u64"],
      ["pool_quote_reserves_before", "u64"],
      ["pool_base_reserves_after", "u64"],
      ["pool_quote_reserves_after", "u64"],
    ],
    swap: [
      ["timestamp", "i64"],
      ["base_amount", "u64"],
      ["limit", "u64"],
      ["user_base_token_reserves", "u64"],
      ["user_quote_token_reserves", "u64"],
      ["pool_base_token_reserves", "u64"],
      ["pool_quote_token_reserves", "u64"],
      ["quote_amount", "u64"],
      ["lp_fee_basis_points", "u64"],
      ["lp_fee", "u64"],
      ["protocol_fee_basis_points", "u64"],
      ["protocol_fee", "u64"],
      ["quote_amount_lp", "u64"],
      ["user_quote_amount", "u64"],
      ["pool", "key"],
      ["user", "key"],
      ["user_base_token_account", "key"],
      ["user_quote_token_account", "key"],
      ["protocol_fee_recipient", "key"],
      ["protocol_fee_recipient_token_account", "key"],
      ["coin_creator", "key"],
      ["coin_creator_fee_basis_points", "u64"],
      ["coin_creator_fee", "u64"],
    ],
  },
  events: {
    bddb7fd34ee661ee: "curve",
    "6fb06d8b316cd5fb": "rest",
    "67f4521f2cf57777": "buy",
    "3e2f370aa503dc2a": "sell",
  },
  swaps: [
    "33e685a4017f83ad",
    "5df6823ce7e940b2",
    "66063d1201daebea",
    "b817ee6167c5d33d",
    "c2ab1c46684d5b2f",
    "c62e1552b4d9e870",
  ],
};

const alphabet = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz";
function decode58(s) {
  requireData(typeof s === "string" && s.length > 0 && s.length <= 4000);
  let n = 0n;
  for (const c of s) {
    const i = alphabet.indexOf(c);
    requireData(i >= 0);
    n = n * 58n + BigInt(i);
  }
  const bytes = [];
  while (n) {
    bytes.push(Number(n % 256n));
    n /= 256n;
  }
  for (const c of s) {
    if (c !== "1") break;
    bytes.push(0);
  }
  return Uint8Array.from(bytes.reverse());
}
function encode58(bytes) {
  let result = "",
    n = 0n;
  for (const b of bytes) n = 256n * n + BigInt(b);
  while (n) {
    result = alphabet[Number(n % 58n)] + result;
    n /= 58n;
  }
  for (const b of bytes) {
    if (b) break;
    result = "1" + result;
  }
  return result;
}
function hex(bytes) {
  return Array.from(bytes, (n) => n.toString(16).padStart(2, "0")).join("");
}
function places(v) {
  const n = whole(v);
  requireData(n !== null && n <= 255);
  return n;
}
function units(v) {
  requireData(typeof v === "string" && /^\d{1,20}$/.test(v));
  return BigInt(v);
}
function scaled(n, d) {
  return n == null || d == null ? null : decimal(n, d);
}
async function pumpOverview(user, call) {
  const errors = {};
  let sol = null,
    tokens = null;
  function failed(e, k) {
    if (e.stop || e.name === "AbortError") throw e;
    errors[k] = "Solana did not return this part.";
  }
  try {
    sol = scaled(units((await call("getBalance", [user])).value), 9);
  } catch (e) {
    failed(e, "sol");
  }
  try {
    const held = new Map();
    for (const programId of spec.tokens) {
      const result = await call("getTokenAccountsByOwner", [
        user,
        { programId },
        { encoding: "jsonParsed" },
      ]);
      for (const row of result.value) {
        const { mint, owner, tokenAmount: t } = row.account.data.parsed.info;
        requireData(owner === user && decode58(mint).length === 32);
        const decimals = places(t.decimals),
          previous = held.get(mint);
        requireData(!previous || previous.decimals === decimals);
        held.set(mint, { decimals, n: (previous?.n ?? 0n) + units(t.amount) });
      }
    }
    tokens = [...held.keys()]
      .sort()
      .filter((m) => held.get(m).n)
      .map((mint) => {
        const { n, decimals } = held.get(mint);
        return { mint, decimals, amount: scaled(n, decimals) };
      });
  } catch (e) {
    failed(e, "tokens");
  }
  if (sol === null && !tokens)
    throw Error("The public Solana node is unavailable from this browser.");
  return {
    site: "pumpfun",
    address: user,
    sol,
    tokens: tokens?.slice(0, 200) ?? null,
    tokens_total: tokens?.length ?? null,
    errors,
  };
}
function eventFields(raw, layout) {
  const view = new DataView(raw.buffer, raw.byteOffset, raw.length),
    out = {};
  let i = 0;
  for (const [key, type] of layout) {
    const len = { key: 32, u64: 8, i64: 8, flag: 1, text: 4, shares: 4 }[type];
    if (i + len > raw.length) break;
    if (type === "text" || type === "shares")
      i += view.getUint32(i, true) * (type === "shares" ? 34 : 1);
    else if (type === "key") out[key] = encode58(raw.slice(i, i + 32));
    else if (type === "flag") {
      requireData(raw[i] < 2);
      out[key] = !!raw[i];
    } else
      out[key] =
        type === "u64" ? view.getBigUint64(i, true) : view.getBigInt64(i, true);
    i += len;
  }
  return out;
}
function poolMint(tx, f, part) {
  const { preTokenBalances: before, postTokenBalances: after } = tx.meta,
    keys = tx.transaction.message.accountKeys;
  const own = [...before, ...after].filter(
    (r) => keys[r.accountIndex].pubkey === f["user_" + part + "_token_account"],
  );
  const found = own.length
    ? own
    : before.filter(
        (r) =>
          r.owner === f.pool &&
          r.uiTokenAmount.amount ===
            String(f["pool_" + part + "_token_reserves"]),
      );
  const unique = new Set(found.map((r) => r.mint));
  return unique.size === 1 ? [...unique][0] : null;
}
function pumpEvent(item, parent, tx, user) {
  const program = item.programId;
  if (![spec.curve, spec.amm].includes(program) || parent.programId !== program)
    return null;
  const raw = decode58(item.data),
    kind = spec.events[hex(raw.slice(8, 16))];
  if (!kind || hex(raw.slice(0, 8)) !== "e445a52e51cb9a1d") return null;
  const curve = kind === "curve" || kind === "rest";
  if (curve !== (program === spec.curve)) return null;
  const f = eventFields(
    raw.slice(16),
    curve ? spec.layout[kind] : spec.layout.swap,
  );
  requireData(!!f.user);
  if (f.user !== user) return null;
  let side,
    coin = f.mint,
    quote = f.quote_mint ?? null,
    feeMint = quote,
    amount,
    paid,
    fee = null;
  if (kind === "curve") {
    side = f.is_buy ? "buy" : "sell";
    amount = f.token_amount;
    paid = f.quote_amount;
    if (f.cashback === 0n && f.quote_transfer_fee === 0n)
      fee = f.fee + f.creator_fee;
  } else if (kind === "rest") {
    side = "buy";
    amount = f.base_out;
    if (
      f.pool_quote_reserves_after !== undefined &&
      f.pool_quote_reserves_after - f.pool_quote_reserves_before === f.quote_in
    ) {
      paid = f.quote_in;
      fee = f.fee + f.creator_fee;
    }
  } else {
    side = kind;
    if (
      spec.swaps.includes(hex(decode58(parent.data).slice(0, 8))) &&
      parent.accounts?.length > 4
    )
      [coin, quote] = parent.accounts.slice(3, 5);
    else {
      coin = poolMint(tx, f, "base");
      quote = poolMint(tx, f, "quote");
    }
    feeMint = quote;
    const [low, high] =
      f.quote_amount < f.user_quote_amount
        ? [f.quote_amount, f.user_quote_amount]
        : [f.user_quote_amount, f.quote_amount];
    if (
      f.coin_creator_fee != null &&
      high - low === f.lp_fee + f.protocol_fee + f.coin_creator_fee
    ) {
      fee = high - low;
      paid = side === "buy" ? low : high;
    }
    amount = f.base_amount;
    if (coin === spec.wrapped && quote !== spec.wrapped) {
      [coin, quote] = [quote, coin];
      side = side === "buy" ? "sell" : "buy";
      amount = fee === null ? null : side === "sell" ? high : low;
      paid = f.base_amount;
    }
  }
  const ds = new Map();
  for (const row of [
    ...tx.meta.preTokenBalances,
    ...tx.meta.postTokenBalances,
  ]) {
    const d = places(row.uiTokenAmount.decimals);
    ds.set(row.mint, ds.has(row.mint) && ds.get(row.mint) !== d ? null : d);
  }
  ds.set(spec.native, 9);
  ds.set(spec.wrapped, 9);
  return {
    time: Number(f.timestamp),
    program: curve ? "curve" : "amm",
    side,
    coin_mint: coin,
    coin_amount: scaled(amount, ds.get(coin)),
    quote_mint: quote,
    quote_amount: scaled(paid, ds.get(quote)),
    fee: scaled(fee, ds.get(feeMint)),
    fee_mint: feeMint,
    pump_coin: curve,
  };
}
function pumpTrades(tx, user) {
  const meta = tx.meta;
  requireData(Object.hasOwn(meta, "err"));
  if (meta.err !== null) return null;
  const outer = tx.transaction.message.instructions,
    shown = [];
  requireData(
    outer.length <= 256 &&
      meta.innerInstructions.reduce((n, g) => n + g.instructions.length, 0) <=
        1024,
  );
  for (const group of meta.innerInstructions) {
    const chain = [outer[group.index]];
    requireData(!!chain[0]);
    for (const item of group.instructions) {
      const depth = whole(item.stackHeight);
      requireData(depth >= 2 && depth <= chain.length + 1);
      chain.length = depth - 1;
      const row = pumpEvent(item, chain[chain.length - 1], tx, user);
      if (row) shown.push(row);
      chain.push(item);
    }
  }
  return shown;
}
async function pumpHistory(user, before, call) {
  const entries = await call("getSignaturesForAddress", [
    user,
    { limit: 100, ...(before ? { before } : {}) },
  ]);
  requireData(Array.isArray(entries) && entries.length <= 100);
  const result = { rows: [], read: 0, failed: 0, unread: 0, next: null };
  let last = before,
    asked = 0,
    more = entries.length === 100;
  for (const { signature, err } of entries) {
    requireData(decode58(signature).length === 64 && signature !== before);
    if (err != null) {
      result.failed++;
      last = signature;
      continue;
    }
    if (asked === 3) {
      more = true;
      break;
    }
    let tx;
    try {
      tx = await call("getTransaction", [
        signature,
        { encoding: "jsonParsed", maxSupportedTransactionVersion: 1 },
      ]);
    } catch (e) {
      if (!asked || e.stop || e.name === "AbortError") throw e;
      more = true;
      break;
    }
    asked++;
    try {
      const rows = pumpTrades(tx, user);
      if (rows === null) result.failed++;
      else {
        result.read++;
        for (const row of rows) result.rows.push({ ...row, signature });
      }
    } catch {
      result.unread++;
    }
    last = signature;
  }
  result.next = more ? last : null;
  return result;
}
