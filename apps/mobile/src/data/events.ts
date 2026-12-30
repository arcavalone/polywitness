import {row, list, timestamp, type Row} from './common';

function requireData(ok: unknown): asserts ok {
  if (!ok) throw Error('Invalid Solana record.');
}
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
export function decode58(s: string) {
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
function encode58(bytes: Uint8Array) {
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
function hex(bytes: Uint8Array) {
  return Array.from(bytes, (n) => n.toString(16).padStart(2, "0")).join("");
}


export function scaled(n: bigint, scale: number) {
  const digits = String(n).padStart(scale + 1, '0');
  if (!scale) return digits;
  return (digits.slice(0, -scale) + '.' + digits.slice(-scale)).replace(/0+$/, '').replace(/\.$/, '');
}

function fields(raw: Uint8Array, layout: string[][]) {
  const view = new DataView(raw.buffer, raw.byteOffset, raw.length);
  const out: Record<string, string|bigint|boolean> = {};
  let i = 16;
  for (const [key,type] of layout) {
    const width: Record<string, number> = {key:32, u64:8, i64:8, flag:1, text:4, shares:4};
    const len = width[type];
    if (i + len > raw.length) break;
    if (type === 'text' || type === 'shares') i += view.getUint32(i, true) * (type === 'shares' ? 34 : 1);
    else if (type === 'key') out[key] = encode58(raw.slice(i,i+32));
    else if (type === 'flag') {
      requireData(raw[i] < 2);
      out[key] = !!raw[i];
    } else {
      // Avoid relying on native DataView.getBigUint64.
      out[key] = BigInt(view.getUint32(i,true)) + (BigInt(view.getUint32(i+4,true)) << 32n);
    }
    i += len;
  }
  return out;
}

function event(item: Row, parent: Row, user: string, decimals: Map<string, number|null>) {
  const program = item.programId;
  if ((program !== spec.curve && program !== spec.amm) || program !== parent.programId) return;
  const raw = decode58(String(item.data));
  if (hex(raw.slice(0,8)) !== 'e445a52e51cb9a1d') return;
  const kind = spec.events[hex(raw.slice(8,16)) as keyof typeof spec.events];
  if (!kind) return;
  const curve = kind === 'curve' || kind === 'rest';
  requireData(curve === (program === spec.curve));
  const f = fields(raw, curve ? spec.layout[kind] : spec.layout.swap);
  requireData(f.user);
  if (f.user !== user) return;
  let mint = f.mint;
  let side = kind === 'curve' ? (f.is_buy ? 'Buy' : 'Sell') : kind === 'sell' ? 'Sell' : 'Buy';
  let quantity = kind === 'curve' ? f.token_amount : kind === 'rest' ? f.base_out : f.base_amount;
  if (!curve) {
    requireData(spec.swaps.includes(hex(decode58(String(parent.data)).slice(0,8))));
    const accounts = list(parent.accounts,256);
    mint = String(accounts[3]);
    if (mint === spec.wrapped && accounts[4] !== spec.wrapped) {
      mint = String(accounts[4]);
      side = side === 'Buy' ? 'Sell' : 'Buy';
      // Wrapped-base swaps require fee reconciliation to identify the token quantity.
      return {side, mint: checkedMint(mint), quantity:'—', ms:timestamp(Number(f.timestamp))*1000};
    }
  }
  requireData(typeof quantity === 'bigint');
  const coin = checkedMint(mint);
  const d = decimals.get(coin);
  return {side, mint:coin, quantity:d == null ? '—' : scaled(quantity,d), ms:timestamp(Number(f.timestamp))*1000};
}

function checkedMint(mint: unknown) {
  requireData(typeof mint === 'string' && decode58(mint).length === 32);
  return mint;
}

export function trades(tx: Row, user: string) {
  const meta = row(tx.meta);
  requireData(meta.err === null);
  const decimals = new Map<string,number|null>();
  for (const item of [...list(meta.preTokenBalances,512), ...list(meta.postTokenBalances,512)]) {
    const r = row(item);
    const mint = checkedMint(r.mint);
    const value = row(r.uiTokenAmount).decimals;
    requireData(typeof value === 'string' && /^\d{1,3}$/.test(value) && Number(value) <= 255);
    const d = Number(value);
    decimals.set(mint, decimals.has(mint) && decimals.get(mint) !== d ? null : d);
  }
  const outer = list(row(row(tx.transaction).message).instructions,256);
  const matches = [];
  let count = 0;
  for (const group of list(meta.innerInstructions,256)) {
    const chain = [row(outer[Number(row(group).index)])];
    for (const instruction of list(row(group).instructions,1024)) {
      requireData(++count <= 1024);
      const item = row(instruction);
      const depth = Number(item.stackHeight);
      requireData(Number.isInteger(depth) && depth >= 2 && depth <= chain.length + 1);
      chain.length = depth - 1;
      const trade = event(item,chain[chain.length-1],user,decimals);
      if (trade) matches.push(trade);
      chain.push(item);
    }
  }
  return matches;
}
