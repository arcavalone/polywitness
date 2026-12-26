// Pure public response conversion. Unknown amounts must stay unknown.
// Keep available decimal digits through arithmetic. Reject values
// outside the supported scale rather than silently rounding them to zero.
function amount(value) {
  if (typeof value !== "string" && typeof value !== "number") return null;
  const text = String(value).trim();
  if (text.length > 90) return null;
  const m = /^([+-]?)(\d*)(?:\.(\d*))?(?:[eE]([+-]?\d+))?$/.exec(text);
  if (!m || !(m[2] || m[3])) return null;
  const exponent = Number(m[4] || 0);
  if (Math.abs(exponent) > 90) return null;
  const fraction = m[3] || "";
  let coefficient = BigInt(m[2] + fraction);
  let scale = fraction.length - exponent;
  while (scale > 0 && coefficient % 10n === 0n) {
    coefficient /= 10n;
    scale--;
  }
  if (scale > 36) return null;
  if (scale < 0) {
    coefficient *= 10n ** BigInt(-scale);
    scale = 0;
  }
  if (coefficient > 1000000000000000n * 10n ** BigInt(scale)) return null;
  return decimal(m[1] === "-" ? -coefficient : coefficient, scale);
}
function decimal(n, scale) {
  const digits = String(n < 0n ? -n : n).padStart(scale + 1, "0");
  const result = scale
    ? digits.slice(0, -scale) + "." + digits.slice(-scale)
    : digits;
  return (
    (n < 0n ? "-" : "") +
    (scale ? result.replace(/0+$/, "").replace(/\.$/, "") : result)
  );
}
function subtract(a, b) {
  const scale = Math.max(...[a, b].map((x) => x.split(".")[1]?.length || 0));
  const units = (x) =>
    BigInt(
      x.replace(".", "") + "0".repeat(scale - (x.split(".")[1]?.length || 0)),
    );
  return decimal(units(a) - units(b), scale);
}
function whole(v) {
  const n = amount(v);
  return n !== null && /^\d+$/.test(n) ? Number(n) : null;
}
function parseReply(text) {
  return JSON.parse(text, (key, v, ctx) => {
    if (typeof v !== "number") return v;
    if (ctx?.source) return ctx.source;
    // Older JSON parsers expose only the already-rounded number.
    return Number.isFinite(v) ? String(v) : null;
  });
}
function instant(v) {
  const n = whole(v);
  return n !== null && n <= 253402300799 ? n : null;
}
const periods = ["day", "week", "month", "all"];
const queries = {
  stats: ["user-stats"],
  profile: ["profile"],
  value: ["value"],
  series: ["user-pnl", { interval: "all", fidelity: "1d" }],
  ...Object.fromEntries(
    periods.map((k) => [k, ["leaderboard", { time_period: k }]]),
  ),
  open: [
    "positions",
    {
      status: "OPEN",
      include_archived: true,
      sort_by: "CURRENT_VALUE",
      sort_direction: "DESC",
      limit: 50,
    },
  ],
  closed: [
    "positions",
    {
      status: "CLOSED",
      sort_by: "TIMESTAMP",
      sort_direction: "DESC",
      limit: 50,
    },
  ],
  activity: [
    "activity",
    {
      start: 1,
      sort_by: "TIMESTAMP",
      sort_direction: "DESC",
      exclude_deposits_withdrawals: false,
      limit: 50,
    },
  ],
  trades: ["trades", { start: 1, taker_only: false, limit: 50 }],
  redeems: [
    "activity",
    {
      start: 1,
      sort_by: "TIMESTAMP",
      sort_direction: "DESC",
      exclude_deposits_withdrawals: false,
      type: "REDEEM",
      limit: 500,
    },
  ],
};
// Totals below the chart use independent lists. Do not substitute those
// partial lists for Polymarket's lifetime fees, rebates or rewards.
queries.positions = ["positions", { ...queries.open[1], limit: 1000 }];
for (const [part, type] of Object.entries({
  maker: "MAKER_REBATE",
  taker: "TAKER_REBATE",
  rewards: "REWARD",
}))
  queries[part] = ["activity", { ...queries.redeems[1], type }];

function summary(raw, now) {
  const found = raw.stats || {},
    p = found.all_time_pnl || {};
  const stats = {
    pnl: amount(p.position_pnl),
    realized: amount(p.realized_pnl),
    unrealized: amount(p.unrealized_pnl),
    markets: whole(found.trades),
    trades: whole(p.trade_count),
    views: whole(found.views),
  };
  for (const k of [
    "fees_refunded",
    "maker_rebate",
    "taker_rebate",
    "reward_income",
    "yield_income",
    "referral_income",
  ])
    stats[k] = amount(p[k]);
  const fee = amount(p.fees_paid);
  stats.fees_paid = fee === null ? null : subtract("0", fee);
  const boards = {};
  for (const k of periods) {
    const b = raw[k] || {};
    boards[k] = {
      board: amount(b.pnl),
      volume: amount(b.volume),
      pnl_rank: whole(b.rank_pnl) || null,
      volume_rank: whole(b.rank_volume) || null,
    };
  }
  const list = Array.isArray(raw.series?.points) ? raw.series.points : [];
  if (list.length > 10000) return summary({ ...raw, series: null }, now);
  const dated = list
    .map((p) => [instant(p?.timestamp), amount(p?.position_pnl)])
    .filter(([t]) => t !== null)
    .sort((a, b) => a[0] - b[0]);
  const points = dated.filter(([, v]) => v !== null),
    changes = {};
  if (dated.length)
    for (const [k, n] of Object.entries({ day: 1, week: 7, month: 30 })) {
      let i = dated.length - 1;
      while (i >= 0 && dated[i][0] > now - n * 86400) i--;
      const before = dated[i],
        last = dated[dated.length - 1][1];
      const valid =
        dated.length === list.length &&
        last !== null &&
        (before || dated[0])[1] !== null;
      changes[k] = {
        since: (before || dated[0])[0],
        pnl: valid ? subtract(last, before ? before[1] : "0") : null,
      };
    }
  return {
    stats,
    value: amount(raw.value?.value),
    periods: boards,
    series: { points, changes, skipped: list.length - points.length },
  };
}
function pagination(payload, limit, seen) {
  const rows = payload?.data,
    more = payload?.pagination?.has_more,
    next = payload?.pagination?.next_cursor;
  if (
    !Array.isArray(rows) ||
    rows.length > limit ||
    rows.some((r) => !r || typeof r !== "object" || Array.isArray(r)) ||
    typeof more !== "boolean" ||
    (more
      ? !rows.length ||
        typeof next !== "string" ||
        !next ||
        next.length > 2048 ||
        seen.has(next)
      : next !== null)
  )
    throw Error("Invalid page");
  return next;
}
function addMoney(a, b) {
  if (a == null || b == null) return null;
  return subtract(a, b.startsWith("-") ? b.slice(1) : "-" + b);
}
function payment(payload, address, part) {
  const open = part === "open";
  const next = pagination(payload, open ? 1000 : 500, new Set());
  const rows = payload.data.filter(
    (r) =>
      typeof r.proxy_wallet === "string" &&
      r.proxy_wallet.trim().toLowerCase() === address,
  );
  const excluded = payload.data.length - rows.length;
  const result = {
    excluded,
    count: rows.length,
    complete: next === null && !excluded,
  };
  function sum(list, field) {
    if (excluded && !rows.length) return null;
    let total = "0";
    for (const row of list) {
      const n = amount(row[field]);
      if (n === null || (!open && n.startsWith("-"))) return null;
      total = addMoney(total, n);
    }
    return total;
  }
  if (!open) return { ...result, total: sum(rows, "usdc_size") };
  const ready = rows.filter((r) => r.redeemable === true);
  const value = sum(ready, "current_value");
  const unknown =
    (excluded && !rows.length) ||
    rows.some((r) => typeof r.redeemable !== "boolean");
  const redeemable = unknown
    ? { count: null, value: null, worthless: null }
    : {
        count: ready.length,
        value,
        worthless:
          value === null
            ? null
            : ready.filter((r) => amount(r.current_value) === "0").length,
      };
  const cost = sum(rows, "total_cost_usdc"),
    basis = sum(rows, "entry_cost_usdc");
  return {
    ...result,
    fees: sum(rows, "entry_fees_usdc"),
    implied: cost === null || basis === null ? null : subtract(cost, basis),
    redeemable,
  };
}
function records(payload, address, kind, seen = new Set()) {
  const next = pagination(payload, 50, seen);
  if (!Array.isArray(payload?.data) || payload.data.length > 50)
    throw Error("Invalid page");
  const rows = [];
  for (const r of payload.data) {
    if (
      typeof r?.proxy_wallet !== "string" ||
      r.proxy_wallet.trim().toLowerCase() !== address
    )
      continue;
    const item = { timestamp: instant(r.timestamp) };
    for (const key of [
      "title",
      "type",
      "side",
      "outcome",
      "event_slug",
      "slug",
    ])
      item[key] = typeof r[key] === "string" ? r[key].slice(0, 300) : null;
    for (const [key, field] of Object.entries({
      size: kind === "open" ? "current_size" : "size",
      average: "avg_price",
      price: kind === "open" ? "current_price" : "price",
      value: "current_value",
      fees: "entry_fees_usdc",
      bought: "entry_cost_usdc",
      cash: "usdc_size",
      pnl: kind === "open" ? "unrealized_pnl" : "realized_pnl",
    }))
      item[key] = amount(r[field]);
    if (["open", "closed"].includes(kind) && typeof r.token_id === "string")
      item.token_id = r.token_id;
    rows.push(item);
  }
  return {
    rows,
    excluded: payload.data.length - rows.length,
    more: next !== null,
    next,
  };
}
async function readPublic(key, address, signal, cursor = null) {
  if (!/^0x[a-f0-9]{40}$/.test(address)) throw Error("Invalid address");
  const [route, params] = queries[key];
  const url = new URL("https://data-api.polymarket.com/v2/" + route);
  url.search = new URLSearchParams({ user: address, ...params });
  if (cursor !== null) url.searchParams.set("cursor", cursor);
  if (key === "profile") {
    url.href = "https://polymarket.com/api/profile/userData";
    url.searchParams.set("address", address);
  }
  // Keep cancellation and the deadline active until the body has been read.
  const controller = new AbortController();
  const abort = () => controller.abort();
  if (signal.aborted) abort();
  signal.addEventListener("abort", abort, { once: true });
  const timer = setTimeout(abort, 9000);
  try {
    return await readBody(url, key, controller.signal);
  } finally {
    clearTimeout(timer);
    signal.removeEventListener("abort", abort);
  }
}
async function readBody(url, key, signal) {
  const response = await fetch(url, {
    signal,
    credentials: "omit",
    cache: "no-store",
    redirect: "error",
    referrerPolicy: "no-referrer",
  });
  if (response.status === 429) throw Error("Busy");
  if (key === "profile" && response.status === 404) return {};
  if (!response.ok) throw Error("Unavailable");
  const reader = response.body.getReader(),
    decoder = new TextDecoder();
  let size = 0,
    text = "";
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    size += value.byteLength;
    if (size > 2000000) {
      await reader.cancel();
      throw Error("Response too large");
    }
    text += decoder.decode(value, { stream: true });
  }
  return parseReply(text + decoder.decode());
}

function partData(reply) {
  if (!reply || !Object.hasOwn(reply, "data")) throw Error("Missing data");
  const value = reply.data;
  if (
    value === null ||
    value === "" ||
    value === false ||
    value === 0 ||
    (Array.isArray(value) && !value.length)
  )
    return {};
  if (typeof value !== "object" || Array.isArray(value))
    throw Error("Invalid data");
  return value;
}
