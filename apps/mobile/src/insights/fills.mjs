// A frame describes the displayed book at a local receive time in milliseconds.
// The sample is a sequence of state changes. A single imported frame is a point.
export const demoRecording = [
  {asset: '1', t: 1000, state: 'ok', bids: [[.48, 6], [.47, 12], [.45, 20]], asks: [[.50, 4], [.51, 8], [.54, 15]]},
  {asset: '1', t: 1500, state: 'ok', bids: [[.49, 3], [.48, 9]], asks: [[.52, 5], [.53, 7]]},
  {asset: '1', t: 2000, state: 'dirty'},
  {asset: '1', t: 2500, state: 'ok', bids: [[.46, 7], [.45, 5]], asks: [[.49, 3], [.50, 10]]},
  {asset: '1', t: 3000, state: 'ok', bids: [[.47, 4], [.46, 10]], asks: [[.50, 5], [.51, 6]]},
];

const digits = 12;
const scale = 10n ** BigInt(digits);
const maxAgeMs = 500;

function decimal(value, name) {
  const numeric = typeof value === 'number';
  if ((!numeric && typeof value !== 'string') || (numeric && Math.abs(value) > Number.MAX_SAFE_INTEGER))
    throw Error('Enter a decimal value for ' + name + '.');
  const text = String(value).trim();
  const match = text.length <= 48 && /^(\d{0,18})(?:\.(\d{1,30}))?(?:[eE]([+-]?\d{1,2}))?$/.exec(text);
  if (!match || !(match[1] || match[2])) throw Error('Invalid decimal for ' + name + '.');
  const [, whole, fraction = '', exponent = '0'] = match;
  const amount = BigInt(whole + fraction);
  const shift = digits + Number(exponent) - fraction.length;
  const factor = 10n ** BigInt(Math.abs(shift));
  if (shift < 0 && amount % factor !== 0n)
    throw Error('Use at most 12 decimal places for ' + name + '.');
  const units = shift < 0 ? amount / factor : amount * factor;
  if (units >= 10n ** 30n) throw Error('Value too large for ' + name + '.');
  return units;
}

function format(amount, places = digits) {
  if (amount < 0n) return '-' + format(-amount, places);
  const text = String(amount).padStart(places + 1, '0');
  const fraction = text.slice(-places).replace(/0+$/, '');
  return text.slice(0, -places) + (fraction ? '.' + fraction : '');
}

function price(value) {
  const p = decimal(value, 'price');
  if (p > scale) throw Error('Price must be between 0 and 1.');
  return p;
}

function time(value) {
  if (!Number.isSafeInteger(value) || value < 0 || value > 8640000000000000)
    throw Error('Enter time and delay in whole, nonnegative milliseconds.');
  return value;
}

function assetId(asset) {
  if (typeof asset !== 'string' || !/^\d{1,78}$/.test(asset))
    throw Error('Use a decimal asset ID in quotes.');
  return asset;
}

function depth(rows, side) {
  if (!Array.isArray(rows) || rows.length > 10000)
    throw Error('Expected a list of up to 10,000 ' + side + '.');
  const levels = [];
  let previous;
  for (const row of rows) {
    if (!Array.isArray(row) || row.length !== 2)
      throw Error('Each level needs a price and a size.');
    const p = price(row[0]);
    const size = decimal(row[1], 'level size');
    if (!size) throw Error('Level size must be positive.');
    if (previous !== undefined && (side === 'bids' ? p >= previous : p <= previous))
      throw Error('Use distinct prices in best-first order for ' + side + '.');
    levels.push([format(p), format(size)]);
    previous = p;
  }
  return levels;
}

function snapshot(raw) {
  const asset = assetId(raw?.asset);
  const t = time(raw.t);
  if (raw.state !== 'ok' || raw.reason != null ||
      (raw.reasons !== undefined && (!Array.isArray(raw.reasons) || raw.reasons.length)))
    throw Error('Coverage gap. Only a clean book with state "ok" can be used.');
  const bids = depth(raw.bids, 'bids');
  const asks = depth(raw.asks, 'asks');
  if (bids.length && asks.length && price(bids[0][0]) >= price(asks[0][0]))
    throw Error('The book is locked or crossed.');
  return {asset, t, state: 'ok', bids, asks};
}

export function serializeSnapshot(book) {
  return JSON.stringify(snapshot(book));
}

export function parseSnapshot(text) {
  if (typeof text !== 'string' || text.length > 2_000_000)
    throw Error('Use one JSON book of at most 2 million characters.');
  let raw;
  try {
    raw = JSON.parse(text);
  } catch {
    throw Error('Paste a valid JSON book.');
  }
  if (!raw || Array.isArray(raw) || typeof raw !== 'object')
    throw Error('Expected one JSON book object.');
  // Preserve numeric wire tokens even on engines without JSON reviver context.
  // Keep asset and time types strict and verify the original time was integral.
  const fields = new Set();
  let depth = 0;
  const tokens = /"(?:[^"\\]|\\.)*"(?:\s*:)?|[{}]|-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?/g;
  const exact = JSON.parse(text.replace(tokens, token => {
    if (token === '{') depth++;
    else if (token === '}') depth--;
    else if (!token.startsWith('"')) return '"' + token + '"';
    else if (depth === 1 && token.endsWith(':')) {
      const key = JSON.parse(token.slice(0, -1));
      if (fields.has(key)) throw Error('Duplicate field in the book.');
      fields.add(key);
    }
    return token;
  }));
  if (!/^\d+$/.test(exact.t)) throw Error('Expected a whole millisecond timestamp.');
  return snapshot({...exact, asset: raw.asset, t: raw.t});
}

// Only the selected frame contributes depth. A gap invalidates the previous
// frame until the next clean one. Never extrapolate past the recording end.
export function selectBook(recording, asset, t) {
  assetId(asset);
  time(t);
  if (!Array.isArray(recording) || !recording.length) throw Error('No recording coverage.');
  let selected;
  let last = -1;
  for (const frame of recording) {
    if (frame?.asset !== asset) throw Error('The book belongs to a different asset.');
    if (time(frame.t) <= last) throw Error('Book times must be strictly increasing.');
    last = frame.t;
    if (last <= t) selected = frame;
  }
  if (!selected || t > last) throw Error('Arrival is outside recording coverage.');
  if (t - selected.t > maxAgeMs) throw Error('Stale book. Choose a time within 500 ms of a frame.');
  return snapshot(selected);
}

// A scenario reuses the same visible depth independently for each order size.
export function compareSizes(recording, request, reference = null) {
  const base = decimal(request.shares, 'shares');
  const benchmark = reference == null ? null : price(reference);
  const sizes = [base, base * 2n];
  return sizes.map(size => {
    const f = simulateFill(recording, {...request, shares:format(size)});
    const filled = decimal(f.filled, 'filled');
    let adverseUsd = null;
    if (benchmark !== null && filled) {
      const amount = f.levels.reduce((sum,l)=>sum+price(l.price)*decimal(l.shares,'shares'),0n);
      const diff = (amount - benchmark * filled) * (f.side==='buy'?1n:-1n);
      adverseUsd = format(diff*scale*10000n + amount*decimal(f.feeBps,'fee'),40);
    }
    const {shares,status,reason,vwap,fee,cash,bookMs,arrivalMs} = f;
    // Compare the whole order. A better price on a partial fill cannot match it.
    const match = status !== 'full' ? 'insufficient'
      : adverseUsd === null ? 'no_reference'
      : adverseUsd === '0' || adverseUsd.startsWith('-') ? 'at_or_better' : 'worse';
    return {shares,filled:f.filled,status,reason,vwap,fee,cash,bookMs,arrivalMs,adverseUsd,match};
  });
}

export function simulateFill(recording, request) {
  const {asset, t, delayMs = 0, side, limit} = request;
  const arrivalMs = time(t) + time(delayMs);
  const book = selectBook(recording, asset, arrivalMs);
  if (side !== 'buy' && side !== 'sell') throw Error('Choose buy or sell.');
  const buy = side === 'buy';
  const shares = decimal(request.shares, 'shares');
  if (!shares) throw Error('Shares must be positive.');
  const bound = limit == null || limit === '' ? null : price(limit);
  const bps = decimal(request.feeBps, 'fee in basis points');
  if (bps > 10000n * scale) throw Error('Fee must be between 0 and 10,000 basis points.');

  const rows = buy ? book.asks : book.bids;
  const best = rows[0]?.[0] ?? null;
  const spread = book.asks.length && book.bids.length
    ? format(price(book.asks[0][0]) - price(book.bids[0][0])) : null;
  const levels = [];
  let remaining = shares;
  let notional = 0n;
  let reason = 'depth';
  for (const [quote, size] of rows) {
    const p = price(quote);
    if (bound !== null && (buy ? p > bound : p < bound)) {
      reason = 'limit';
      break;
    }
    const available = decimal(size, 'level size');
    const taken = remaining < available ? remaining : available;
    const cost = p * taken;
    levels.push({price: quote, shares: format(taken), notional: format(cost, 2 * digits)});
    notional += cost;
    remaining -= taken;
    if (!remaining) break;
  }

  const filled = shares - remaining;
  // Keep the full product precision through fee and signed cash calculations.
  // The only rounded values are ratios, each rounded independently, half up.
  const fee = notional * bps;
  const cash = (buy ? -notional : notional) * scale * 10000n - fee;
  const cashDigits = 3 * digits + 4;
  const average = value => format((value + filled / 2n) / filled);
  const difference = filled ? notional - price(best) * filled : 0n;
  return {
    asset, side, t, arrivalMs, bookMs: book.t,
    status: !filled ? 'none' : remaining ? 'partial' : 'full',
    reason: remaining ? reason : null,
    shares: format(shares), filled: format(filled), remaining: format(remaining),
    limit: bound === null ? null : format(bound), feeBps: format(bps),
    best, spread, vwap: filled ? average(notional) : null,
    slippage: filled ? average(buy ? difference : -difference) : null,
    notional: format(notional, 2 * digits),
    fee: format(fee, cashDigits), cash: format(cash, cashDigits), levels,
    assumptions: [
      'Assumes displayed shares are available at arrival. Depth beyond the supplied levels is unknown.',
      bps ? 'Assumed fee of ' + format(bps) + ' bps on filled notional.' : 'Assumes zero fees.',
      'Slippage is the adverse price change per share from the best quote, before fees.',
    ],
  };
}
