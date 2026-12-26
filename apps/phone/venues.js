// Cross-origin public reads. One queue per venue survives wallet changes.
const hyperURL = "https://api.hyperliquid.xyz/info",
  solURL = "https://api.mainnet-beta.solana.com/";
const weights = {
  portfolio: 20,
  clearinghouseState: 2,
  spotClearinghouseState: 2,
  userAbstraction: 20,
  userFills: 20,
  frontendOpenOrders: 20,
  perpDexs: 20,
};
const rpcNames = [
  "getBalance",
  "getTokenAccountsByOwner",
  "getSignaturesForAddress",
  "getTransaction",
];
const waits = new Map();
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
function requireData(ok) {
  if (!ok) throw Error("Invalid public reply");
}
function paused(url) {
  return Date.now() < (waits.get(url) || 0);
}
function refuse(url, status) {
  const msg =
    status === 429
      ? "Rate limit reached. Wait a minute."
      : url === solURL
        ? "The public Solana node refused this browser. Live Pump.fun data is unavailable."
        : "Hyperliquid refused this browser.";
  waits.set(url, Date.now() + 60000);
  throw Object.assign(Error(msg), { stop: true });
}
async function publicPost(url, body, signal, limit) {
  if (paused(url))
    throw Object.assign(Error("Public requests paused. Wait a minute."), {
      stop: true,
    });
  const cancel = new AbortController(),
    abort = () => cancel.abort();
  if (signal.aborted) throw new DOMException("Cancelled", "AbortError");
  signal.addEventListener("abort", abort, { once: true });
  const timer = setTimeout(abort, 10000);
  try {
    const res = await fetch(url, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
      credentials: "omit",
      cache: "no-store",
      redirect: "error",
      referrerPolicy: "no-referrer",
      signal: cancel.signal,
    });
    if ([403, 429].includes(res.status)) refuse(url, res.status);
    if (!res.ok) throw Error("Public request failed");
    const reader = res.body.getReader(),
      decoder = new TextDecoder();
    let text = "",
      size = 0;
    for (;;) {
      const { done, value } = await reader.read();
      if (done) break;
      size += value.length;
      if (size > limit) {
        await reader.cancel();
        throw Error("Response too large");
      }
      text += decoder.decode(value, { stream: true });
    }
    return parseReply(text + decoder.decode());
  } finally {
    clearTimeout(timer);
    signal.removeEventListener("abort", abort);
  }
}
function serial() {
  let tail = Promise.resolve();
  return (fn) => {
    const reply = tail.then(fn);
    tail = reply.catch(() => {});
    return reply;
  };
}
const hyperQueue = serial(),
  solQueue = serial();
let credit = 200,
  lastSpend = performance.now(),
  nextRPC = 0,
  nextTransaction = 0;
function hyperRead(type, user, dex, signal) {
  requireData(Object.hasOwn(weights, type) && /^0x[0-9a-f]{40}$/.test(user));
  return hyperQueue(async () => {
    if (signal.aborted) throw new DOMException("Cancelled", "AbortError");
    const cost = weights[type];
    const refill = () => {
      const now = performance.now();
      credit = Math.min(200, credit + (now - lastSpend) / 100);
      lastSpend = now;
    };
    refill();
    if (credit < cost) {
      const delay = Math.ceil((cost - credit) * 100);
      if (delay > 8000) throw Object.assign(Error("This app paused its own requests before contacting Hyperliquid. Wait a few seconds and try again."), {reason:"busy", stop:true});
      await sleep(delay);
      refill();
    }
    if (signal.aborted) throw new DOMException("Cancelled", "AbortError");
    credit -= cost;
    const body = type === "perpDexs" ? { type } : { type, user };
    if (dex && dex !== "default") {
      requireData(["clearinghouseState", "frontendOpenOrders"].includes(type));
      body.dex = dex;
    }
    const data = await publicPost(hyperURL, body, signal, 16 * 1024 * 1024);
    if (type === "userFills" && Array.isArray(data))
      credit -= Math.ceil(data.length / 20);
    return data;
  });
}
function solRead(method, params, signal) {
  requireData(rpcNames.includes(method));
  return solQueue(async () => {
    if (signal.aborted) throw new DOMException("Cancelled", "AbortError");
    const tx = method === "getTransaction";
    await sleep(
      Math.max(
        0,
        nextRPC - performance.now(),
        tx ? nextTransaction - performance.now() : 0,
      ),
    );
    if (signal.aborted) throw new DOMException("Cancelled", "AbortError");
    nextRPC = performance.now() + 501;
    if (tx) nextTransaction = performance.now() + 2001;
    const r = await publicPost(
      solURL,
      { jsonrpc: "2.0", id: 1, method, params },
      signal,
      tx ? 524288 : 16777216,
    );
    if (Number(r.error?.code) === 429) refuse(solURL, 429);
    if (r.error || !Object.hasOwn(r, "result"))
      throw Error("Solana could not complete the public read.");
    return r.result;
  });
}
const words = (x) =>
  typeof x === "string" ? x.trim().slice(0, 60) || null : null;
function seconds(x) {
  const n = whole(x);
  return n === null ? null : Math.floor(n / 1000);
}
function portfolio(raw) {
  const parts = Object.fromEntries(raw),
    periods = {}, series = {};
  function history(arr) {
    return (arr ?? [])
      .map(([t, v]) => [seconds(t), amount(v)])
      .sort((a, b) => a[0] - b[0]);
  }
  for (const key of ["day", "week", "month", "all"]) {
    const item = parts[key === "all" ? "allTime" : key] || {},
      listed = item.pnlHistory ?? [];
    requireData(Array.isArray(listed) && listed.length <= 2000);
    const a = history(listed);
    if (a.some(([t]) => t === null)) a.length = 0;
    const points = a.at(-1)?.[1] == null ? [] : a.filter(([,v])=>v!==null);
    series[key] = {points, skipped: listed.length-points.length};
    periods[key] = {
      since: a[0]?.[0] ?? null,
      pnl: a[a.length - 1]?.[1] ?? null,
      volume: amount(item.vlm),
    };
  }
  const values = history(parts.day?.accountValueHistory);
  return {
    value: values.some(([t]) => t === null)
      ? null
      : (values[values.length - 1]?.[1] ?? null),
    periods,
    series,
  };
}
function perpPositions(data) {
  requireData(
    Array.isArray(data.assetPositions) && data.assetPositions.length <= 2000,
  );
  return data.assetPositions.map(({ position: p }) => {
    const size = amount(p.szi);
    return {
      coin: words(p.coin),
      size: size?.replace(/^-/, "") ?? null,
      side: size > 0 ? "long" : size < 0 ? "short" : null,
      entry: amount(p.entryPx),
      value: amount(p.positionValue),
      unrealized: amount(p.unrealizedPnl),
      leverage: amount(p.leverage?.value),
      liquidation: amount(p.liquidationPx),
      funding: amount(p.cumFunding?.sinceOpen),
    };
  });
}
function hyperRows(data, fills) {
  requireData(Array.isArray(data) && data.length <= (fills ? 2000 : 5000));
  return data
    .map((r) => {
      const shared = {
        time: seconds(fills ? r.time : r.timestamp),
        coin: words(r.coin),
        side: r.side === "B" ? "buy" : r.side === "A" ? "sell" : null,
        size: amount(r.sz),
      };
      return fills
        ? {
            ...shared,
            direction: words(r.dir),
            price: amount(r.px),
            closed_pnl: amount(r.closedPnl),
            fee: amount(r.fee),
            fee_token: words(r.feeToken),
          }
        : {
            ...shared,
            type: words(r.orderType),
            price: amount(r.limitPx),
            trigger: r.isTrigger === true ? amount(r.triggerPx) : null,
            reduce_only:
              typeof r.reduceOnly === "boolean" ? r.reduceOnly : null,
          };
    })
    .sort((a, b) => b.time - a.time);
}
function hyperReader(read) {
  let exchanges = null;
  const pages = new Map();
  return async function ({ kind, cursor, exchange = "default" }) {
    if (!kind) {
      const errors = {};
      async function piece(k, t, shape) {
        try {
          return shape(await read(t));
        } catch (e) {
          if (e.stop || e.name === "AbortError") throw e;
          errors[k] = "This part did not load.";
          return null;
        }
      }
      const figures = await piece("portfolio", "portfolio", (raw) => {
        const result = portfolio(raw);
        requireData(
          result.value !== null ||
            Object.values(result.series).some(item => item.points.length) ||
            Object.values(result.periods).some(
              (v) => v.volume !== null || v.since !== null,
            ),
        );
        return result;
      });
      const positions = await piece(
        "positions",
        "clearinghouseState",
        perpPositions,
      );
      const balances = await piece("balances", "spotClearinghouseState", (r) =>
        r.balances.map((b) => ({
          coin: words(b.coin),
          total: amount(b.total),
          hold: amount(b.hold),
        })),
      );
      const mode = await piece("mode", "userAbstraction", (v) => {
        requireData(
          [
            "unifiedAccount",
            "portfolioMargin",
            "disabled",
            "default",
            "dexAbstraction",
          ].includes(v),
        );
        return v;
      });
      if (!figures && !positions && !balances && !mode)
        throw Error("Hyperliquid is unavailable from this browser.");
      return {
        site: "hyperliquid",
        ...(figures || { ...portfolio([]), series: null }),
        positions,
        positions_exchange: "default",
        balances,
        mode,
        errors,
      };
    }
    const fills = kind === "fills";
    requireData(
      ["positions", "orders", "fills"].includes(kind) &&
        (exchange === "default" || (!fills && exchanges?.includes(exchange))),
    );
    if (kind === "positions") {
      const rows = perpPositions(await read("clearinghouseState", exchange));
      if (exchange === "default") {
        exchanges = null;
        try {
          const names = await read("perpDexs");
          requireData(Array.isArray(names) && names[0] === null);
          exchanges = names
            .slice(1)
            .map((n) => words(n?.name))
            .filter((n) => n && n !== "default");
        } catch (e) {
          if (e.name === "AbortError") throw e;
        }
      }
      return { rows, next: null, exchange, exchanges };
    }
    const key = kind + ":" + exchange;
    if (!cursor) {
      const raw = await read(
        fills ? "userFills" : "frontendOpenOrders",
        fills ? undefined : exchange,
      );
      if (pages.size >= 8) pages.delete(pages.keys().next().value);
      pages.set(key, {
        rows: hyperRows(raw, fills),
        expires: Date.now() + 600000,
      });
    }
    const page = pages.get(key);
    if (!page || page.expires < Date.now())
      throw Object.assign(Error("Reload this list."), {
        reason: "cursor_refused",
      });
    const i = Number(cursor || 0);
    return {
      rows: page.rows.slice(i, i + 50),
      next: i + 50 < page.rows.length ? String(i + 50) : null,
      ...(fills ? { capped: page.rows.length === 2000 } : { exchange }),
    };
  };
}
