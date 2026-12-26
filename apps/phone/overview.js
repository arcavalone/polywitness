"use strict";
const el = (id) => document.getElementById(id);
const text = (id, value) => {
  if (el(id).textContent !== String(value)) el(id).textContent = value;
};
const node = (tag, value, className = "") => {
  const n = document.createElement(tag);
  n.textContent = value;
  n.className = className;
  return n;
};
el("mode").onclick = () => {
  const light = document.documentElement.getAttribute("data-theme") !== "light";
  document.documentElement.setAttribute("data-theme", light ? "light" : "dark");
  text("mode", light ? "Dark mode" : "Light mode");
};

const unavailable = "Not available";
const cents = { minimumFractionDigits: 2, maximumFractionDigits: 2 };
const dollars = new Intl.NumberFormat("en-US", {
  style: "currency",
  currency: "USD",
  ...cents,
});
const wholeDollars = new Intl.NumberFormat("en-US", {
  style: "currency",
  currency: "USD",
  maximumFractionDigits: 0,
});
const shares = new Intl.NumberFormat("en-US", cents);
const priced = new Intl.NumberFormat("en-US", {
  minimumFractionDigits: 3,
  maximumFractionDigits: 3,
});
const count = new Intl.NumberFormat("en-US");
const fine = new Intl.NumberFormat("en-US", {
  minimumFractionDigits: 2,
  maximumFractionDigits: 8,
});

function show(value, formatter) {
  if (value == null || !Number.isFinite(Number(value))) return unavailable;
  const written = formatter.format(value);
  // A tiny loss rounds to zero, which has no sign.
  return /[1-9]/.test(written) ? written : written.replace("-", "");
}
const usd = (value) =>
  show(value, Math.abs(value) >= 1000 ? wholeDollars : dollars);
const rank = (value) => show(value, count).replace(/^(?=\d)/, "#");
function tone(written) {
  if (!/[1-9]/.test(written)) return "";
  return written.startsWith("-") ? "neg" : "pos";
}
const gain = (value) => node("span", usd(value), tone(usd(value)));

function when(seconds, length = 19) {
  if (!Number.isSafeInteger(seconds) || seconds <= 0 || seconds > 32503680000)
    return unavailable;
  return new Date(seconds * 1000)
    .toISOString()
    .replace("T", " ")
    .slice(0, length);
}

function market(row) {
  const title = row.title || row.outcome || "Unnamed market";
  const slug = [row.event_slug, row.slug].find(
    (name) => typeof name === "string" && /^[a-z0-9-]+$/.test(name),
  );
  if (!slug) return node("span", title);
  const link = node("a", title);
  link.href = "https://polymarket.com/event/" + slug;
  link.target = "_blank";
  link.rel = "noopener noreferrer";
  return link;
}

const evm = /^0x[\da-f]{40}$/i,
  solana = /^[1-9A-HJ-NP-Za-km-z]{32,44}$/;
const meaning = "After fees, before rebates and rewards.";
// The words and the parts of each site. A part that a site does not name is hidden there.
const sites = {
  polymarket: {
    title: "Wallet overview",
    address: evm,
    hint: "0x wallet / Polymarket proxy",
    intro:
      "Enter a public wallet address to see the figures Polymarket reports for it.",
    wrong:
      "Enter a wallet address: 0x followed by 40 letters a to f or digits.",
    source: "Official Polymarket data",
    result: "All-time PnL",
    first: "Portfolio value",
    measure: "Realized and open positions. " + meaning,
    periods: "Wallet PnL and Polymarket leaderboard",
    payments: "Payments",
    cards: "Fees, rebates, redeems and rewards",
    read: "Redeems, counts and open positions",
    about:
      "Figures are reported by Polymarket and are not audited here. Day, week and month are worked out from its profit history. " +
      "Results that Polymarket lists only as combos are not in the tables or redeems.",
    owner: "Polymarket",
    kinds: ["open", "closed", "activity", "trades"],
    parts: [
      "tier",
      "bio",
      "joined",
      "pnlRankBox",
      "volumeRankBox",
      "facts",
      "chartCard",
      "paymentsCard",
      "periodsCard",
      "see-chart",
      "see-payments",
      "feesCard",
      "rebatesCard",
      "redeemsCard",
      "rewardsCard",
    ],
  },
  hyperliquid: {
    title: "Hyperliquid wallet",
    address: evm,
    hint: "0x wallet on Hyperliquid",
    intro:
      "Enter a public wallet address to see the figures Hyperliquid reports for it.",
    wrong:
      "Enter a wallet address: 0x followed by 40 letters a to f or digits.",
    source: "Official Hyperliquid data",
    result: "All-time profit",
    first: "Account value",
    measure: "After fees and funding.",
    periods: "Profit and volume reported by Hyperliquid",
    payments: "Account",
    cards: "Balances, fees paid and account mode",
    read: "Balances, account mode and exchanges",
    about:
      "Figures are reported by Hyperliquid and are not audited here. Sub-accounts, staking and the trades of a vault are not covered.",
    owner: "Hyperliquid",
    kinds: ["positions", "orders", "fills"],
    parts: [
      "chartCard",
      "paymentsCard",
      "periodsCard",
      "see-chart",
      "see-payments",
      "balancesCard",
      "spentCard",
      "accountCard",
    ],
  },
  pumpfun: {
    title: "Pump.fun wallet",
    address: solana,
    hint: "Solana wallet address",
    intro:
      "Enter a public Solana address to see its SOL, its coins and its Pump.fun trades.",
    wrong:
      "Enter a Solana address: 32 to 44 letters and digits, without 0, O, I or l.",
    source: "Data from a public Solana node",
    result: "SOL balance",
    first: "Coins held",
    about:
      "Balances and transactions come from a public Solana node and are not audited here. Trades are read from the events of Pump.fun and PumpSwap only.",
    owner: "Pump.fun or Solana",
    kinds: ["coins", "swaps"],
    parts: [],
  },
};

let site = "polymarket";
let wallet = "";
const demo = {
  overview: {
    address: "Synthetic wallet",
    profile: {
      name: "Demo wallet",
      bio: "A made-up wallet with made-up figures.",
      joined: "2026-01-05",
      tier: "Bronze",
      picture: null,
    },
    stats: {
      fees_refunded: 0.4,
      maker_rebate: 2.35,
      taker_rebate: 0.0,
      reward_income: 4.1,
      yield_income: 0.62,
      referral_income: 0.0,
      pnl: 130.87,
      realized: 119.2,
      unrealized: 11.67,
      fees_paid: 3.3,
      trades: 5,
      markets: 4,
      views: 27,
      joined: null,
    },
    value: 88.35,
    periods: {
      day: {
        board: 4.47,
        volume: 0.0,
        pnl_rank: null,
        volume_rank: null,
      },
      week: {
        board: 139.87,
        volume: 14.5,
        pnl_rank: 2210,
        volume_rank: 4420,
      },
      month: {
        board: 130.87,
        volume: 183.18,
        pnl_rank: 1875,
        volume_rank: 3750,
      },
      all: {
        board: 119.2,
        volume: 183.18,
        pnl_rank: 1902,
        volume_rank: 3804,
      },
    },
    series: {
      points: [
        [1777377600, 0.0],
        [1777464000, -1.1],
        [1777550400, -1.4],
        [1777636800, -6.2],
        [1777723200, -8.5],
        [1777809600, -12.3],
        [1777896000, -9.0],
        [1777982400, -3.4],
        [1778068800, 2.6],
        [1778155200, 6.1],
        [1778241600, 4.2],
        [1778328000, 9.8],
        [1778414400, 126.4],
        [1778500800, 130.87],
      ],
      skipped: 0,
      changes: {
        day: {
          pnl: 4.469999999999999,
          since: 1778414400,
        },
        week: {
          pnl: 139.87,
          since: 1777896000,
        },
        month: {
          pnl: 130.87,
          since: 1777377600,
        },
      },
    },
    errors: {},
  },
  rows: {
    open: {
      rows: [
        {
          title: "Rain by noon?",
          event_slug: null,
          outcome: "Rain",
          token_id: "1",
          size: 105.0,
          average: 0.4,
          price: 0.55,
          value: 57.75,
          pnl: 15.75,
          fees: 0.42,
        },
        {
          title: "Rain by noon?",
          event_slug: null,
          outcome: "Dry",
          token_id: "2",
          size: 68.0,
          average: 0.51,
          price: 0.45,
          value: 30.6,
          pnl: -4.08,
          fees: 0.35,
        },
      ],
      excluded: 0,
      next: null,
    },
    closed: {
      rows: [
        {
          title: "Snow this weekend?",
          event_slug: null,
          outcome: "Snow",
          token_id: "3",
          bought: 70.0,
          average: 0.35,
          pnl: 130.0,
        },
        {
          title: "Snow this weekend?",
          event_slug: null,
          outcome: "Clear",
          token_id: "4",
          bought: 12.0,
          average: 0.6,
          pnl: -12.0,
        },
      ],
      excluded: 0,
      next: null,
    },
    activity: {
      rows: [
        {
          title: "Snow this weekend?",
          event_slug: null,
          type: "REDEEM",
          side: null,
          cash: 200.0,
          size: 200.0,
          timestamp: 1778414400,
        },
        {
          title: "Rain by noon?",
          event_slug: null,
          type: "REWARD",
          side: null,
          cash: 1.6,
          size: 1.6,
          timestamp: 1778241600,
        },
        {
          title: "Rain by noon?",
          event_slug: null,
          type: "MAKER_REBATE",
          side: null,
          cash: 0.85,
          size: 0.85,
          timestamp: 1778155200,
        },
        {
          title: "Rain by noon?",
          event_slug: null,
          type: "TRADE",
          side: "SELL",
          cash: 14.5,
          size: 25.0,
          timestamp: 1778155200,
        },
        {
          title: "Rain by noon?",
          event_slug: null,
          type: "REWARD",
          side: null,
          cash: 2.5,
          size: 2.5,
          timestamp: 1777896000,
        },
        {
          title: "Rain by noon?",
          event_slug: null,
          type: "MAKER_REBATE",
          side: null,
          cash: 1.5,
          size: 1.5,
          timestamp: 1777809600,
        },
        {
          title: "Rain by noon?",
          event_slug: null,
          type: "TRADE",
          side: "BUY",
          cash: 52.0,
          size: 130.0,
          timestamp: 1777809600,
        },
        {
          title: "Rain by noon?",
          event_slug: null,
          type: "TRADE",
          side: "BUY",
          cash: 34.68,
          size: 68.0,
          timestamp: 1777723200,
        },
        {
          title: "Snow this weekend?",
          event_slug: null,
          type: "TRADE",
          side: "BUY",
          cash: 12.0,
          size: 20.0,
          timestamp: 1777550400,
        },
        {
          title: "Snow this weekend?",
          event_slug: null,
          type: "TRADE",
          side: "BUY",
          cash: 70.0,
          size: 200.0,
          timestamp: 1777464000,
        },
      ],
      excluded: 0,
      next: null,
    },
    trades: {
      rows: [
        {
          title: "Rain by noon?",
          event_slug: null,
          outcome: "Rain",
          side: "SELL",
          price: 0.58,
          size: 25.0,
          timestamp: 1778155200,
        },
        {
          title: "Rain by noon?",
          event_slug: null,
          outcome: "Rain",
          side: "BUY",
          price: 0.4,
          size: 130.0,
          timestamp: 1777809600,
        },
        {
          title: "Rain by noon?",
          event_slug: null,
          outcome: "Dry",
          side: "BUY",
          price: 0.51,
          size: 68.0,
          timestamp: 1777723200,
        },
        {
          title: "Snow this weekend?",
          event_slug: null,
          outcome: "Clear",
          side: "BUY",
          price: 0.6,
          size: 20.0,
          timestamp: 1777550400,
        },
        {
          title: "Snow this weekend?",
          event_slug: null,
          outcome: "Snow",
          side: "BUY",
          price: 0.35,
          size: 200.0,
          timestamp: 1777464000,
        },
      ],
      excluded: 0,
      next: null,
    },
  },
  extras: {
    open: {
      count: 2,
      complete: true,
      excluded: 0,
      fees: 0.77,
      implied: 0.77,
      redeemable: {
        count: 0,
        worthless: 0,
        value: 0.0,
      },
    },
    redeems: {
      count: 1,
      complete: true,
      excluded: 0,
      total: 200.0,
    },
    maker: {
      count: 2,
      complete: true,
      excluded: 0,
      total: 2.35,
    },
    taker: {
      count: 0,
      complete: true,
      excluded: 0,
      total: 0.0,
    },
    rewards: {
      count: 2,
      complete: true,
      excluded: 0,
      total: 4.1,
    },
  },
};
let controller;
let availableAt = 0;
let busyUntil = 0;
const busyMessage = "Polymarket is busy. Wait a minute before trying again.";
async function request(key, address, signal, cursor) {
  if (Date.now() < busyUntil) throw Error(busyMessage);
  if (availableAt - Date.now() > 1800)
    throw Object.assign(
      Error("This app paused its own requests before contacting Polymarket. Wait a few seconds and try again."),
      { reason: "busy", stop: true },
    );
  const start = Math.max(Date.now(), availableAt);
  availableAt = start + 350;
  await new Promise((resolve) => setTimeout(resolve, start - Date.now()));
  if (signal.aborted) throw Error("Cancelled");
  if (Date.now() < busyUntil) throw Error(busyMessage);
  try {
    return await readPublic(key, address, signal, cursor);
  } catch (error) {
    if (error.message === "Busy") {
      busyUntil = Date.now() + 60000;
      throw Error(busyMessage);
    }
    throw error;
  }
}
function profileData(p) {
  const clean = (v) => (typeof v === "string" ? v.trim().slice(0, 300) : "");
  const photo = p?.profileImage;
  return {
    name: clean(p?.name) || clean(p?.pseudonym),
    bio: clean(p?.bio),
    tier: clean(p?.takerTierName) || clean(p?.takerTier),
    joined: /^\d{4}-\d\d-\d\d/.test(clean(p?.createdAt))
      ? p.createdAt.slice(0, 10)
      : null,
    picture:
      typeof photo === "string" &&
      photo.startsWith("https://polymarket-upload.s3.us-east-2.amazonaws.com/")
        ? photo
        : null,
  };
}
let hyper;
async function get(path, params = {}) {
  const { part, kind, cursor, exchange } = params;
  if (site !== "polymarket") {
    if (sample) {
      const data = examples[site];
      if (!kind) return data.overview;
      if (cursor) return data.later;
      if (exchange)
        return { rows: [], exchange, next: null, exchanges: ["demo"] };
      return data.rows[kind];
    }
    const user = wallet,
      signal = controller.signal;
    if (site === "hyperliquid") {
      const reply = await hyper(params);
      return kind ? reply : { ...reply, address: user };
    }
    requireData(site === "pumpfun" && decode58(user).length === 32);
    const call = (method, args) => solRead(method, args, signal);
    if (!kind) return pumpOverview(user, call);
    requireData(kind === "trades");
    const current = list;
    if (cursor) current.seen.add(cursor);
    const page = await pumpHistory(user, cursor, call);
    if (page.next && current.seen.has(page.next))
      throw Object.assign(Error("Page repeated. Reload the wallet."), {
        reason: "cursor_refused",
      });
    return page;
  }

  if (sample)
    return path === "overview"
      ? demo.overview
      : part
        ? demo.extras[part]
        : demo.rows[kind];
  const signal = controller.signal,
    address = wallet;
  if (part)
    return payment(
      await request(part === "open" ? "positions" : part, address, signal),
      address,
      part,
    );
  if (kind) {
    const current = list;
    const payload = await request(kind, address, signal, cursor);
    if (cursor) current.seen.add(cursor);
    try {
      return records(payload, address, kind, current.seen);
    } catch {
      throw Object.assign(
        Error("Paging stopped. Reload the wallet for fresh records."),
        { reason: "cursor_refused" },
      );
    }
  }
  const raw = {},
    errors = {};
  for (const key of ["stats", "profile", "value", "series", ...periods]) {
    if (signal.aborted) throw Error("Cancelled");
    try {
      const reply = await request(key, address, signal);
      if (key === "profile")
        raw.profile = profileData(Array.isArray(reply) ? reply[0] : reply);
      else raw[key] = partData(reply);
    } catch (error) {
      if (signal.aborted || error.stop || error.message === busyMessage) throw error;
      errors[key] = "Polymarket did not return this part.";
    }
  }
  if (!Object.keys(raw).some((k) => k !== "profile"))
    throw Error(
      "Public data unavailable. Check your connection or try the demo.",
    );
  return {
    ...summary(raw, Date.now() / 1000),
    profile: raw.profile || {},
    errors,
    address,
  };
}
const reported = "All time, reported by Polymarket.";

const short = (address) => address.slice(0, 6) + "…" + address.slice(-4);
function showName(name, address) {
  text("name", name);
  text("shown", address);
  el("avatar").replaceChildren(node("span", [...name][0].toUpperCase()));
}

function showProfile(data, current) {
  const { profile, stats, errors, address } = data;
  // Polymarket names a wallet after its own address until the owner picks a name.
  const named = profile?.name && !/^0x[\da-f]{40}/i.test(profile.name);
  showName(named ? profile.name : short(address), address);
  text(
    "bio",
    errors.profile ? "Profile: " + errors.profile : profile.bio || "",
  );
  text(
    "tier",
    "Tier " + (profile?.tier?.replace(/^tier /i, "") || unavailable),
  );
  text("joined", "Joined " + (profile?.joined || stats?.joined || unavailable));
  text("markets", "Markets traded " + show(stats?.markets, count));
  text("count", "Trades " + show(stats?.trades, count));
  text("views", "Views " + show(stats?.views, count));
  if (!profile?.picture) return;
  const image = document.createElement("img");
  image.alt = "";
  image.onload = () => {
    if (current === turn) el("avatar").replaceChildren(image);
  };
  image.referrerPolicy = "no-referrer";
  image.src = profile.picture;
}

const spans = { day: "Day", week: "Week", month: "Month", all: "All time" };
function figure(label, value) {
  const n = node("small", label + " ");
  n.append(node("b", value));
  return n;
}

function showResult(written, sign = "") {
  text("pnl", written);
  el("pnl").className = ["value", sign, written.length > 13 ? "long" : ""]
    .join(" ")
    .trim();
}

function showPeriods(read, any) {
  el("periods").replaceChildren(
    ...Object.keys(spans).map((period) => {
      const { pnl, note, details } = read(period);
      const card = node("div", "", "period"),
        result = node("button", ""),
        detail = node("div", "", "detail");
      result.append(
        node("small", spans[period]),
        node("strong", pnl, "value " + tone(pnl)),
        node("small", note),
      );
      detail.append(...details);
      result.type = "button";
      result.disabled = !any;
      result.onclick = () => {
        showRange(period);
        // On a phone the chart may be out of sight.
        if (matchMedia("(max-width: 740px)").matches) {
          see("chart");
          el(points.length ? "chart" : "range-" + period).focus();
        }
      };
      card.append(result, detail);
      return card;
    }),
  );
}

let totals = null;
function showNumbers({ stats, value, periods, series, errors }) {
  text("portfolio", usd(value));
  text("portfolioNote", errors.value || "");
  showResult(usd(stats?.pnl), tone(usd(stats?.pnl)));
  text(
    "pnlNote",
    errors.stats ||
      "Realized " +
        usd(stats?.realized) +
        " · Open " +
        usd(stats?.unrealized) +
        ". " +
        meaning,
  );
  text("pnlRank", rank(periods.all?.pnl_rank));
  text("volumeRank", rank(periods.all?.volume_rank));
  text("pnlRankNote", errors.all || "");
  text("volumeRankNote", errors.all || "");
  showPeriods((period) => {
    const found = periods[period],
      change = series?.changes?.[period];
    return {
      pnl: usd(period === "all" ? stats?.pnl : change?.pnl),
      note:
        period === "all"
          ? errors.stats || "Realized and open"
          : errors.series || (change ? "Since " + when(change.since, 10) : ""),
      details: errors[period]
        ? [node("small", errors[period])]
        : [
            figure("Board PnL", usd(found.board)),
            figure("Volume", usd(found.volume)),
            figure("PnL rank", rank(found.pnl_rank)),
            figure("Volume rank", rank(found.volume_rank)),
          ],
    };
  }, series?.points.length);
  const notes = (id, lines) =>
    el(id).replaceChildren(
      ...(errors.stats ? [errors.stats] : [...lines, reported]).map((line) =>
        node("p", line),
      ),
    );
  totals = stats;
  text("fees", usd(stats?.fees_paid));
  notes("feesNote", [
    "Paid, after refunds of " + usd(stats?.fees_refunded) + ".",
  ]);
  const rebates = [stats?.maker_rebate, stats?.taker_rebate];
  text("rebates", usd(addMoney(...rebates.map(amount))));
  notes("rebatesNote", []);
  text("rewards", usd(stats?.reward_income));
  notes("rewardsNote", [
    "Yield " +
      usd(stats?.yield_income) +
      " · Referrals " +
      usd(stats?.referral_income),
  ]);
}

// Lists that came with the overview reply.
let saved = {};
const modes = {
  unifiedAccount: "Unified account",
  portfolioMargin: "Portfolio margin",
  disabled: "Abstraction off",
  default: "Default",
  dexAbstraction: "DEX abstraction",
};

function paintHyperliquid({
  address,
  value,
  periods,
  series,
  positions,
  balances,
  mode,
  errors,
}) {
  showName(sample ? "Demo wallet" : short(address), address);
  const pnl = usd(periods.all.pnl);
  showResult(pnl, tone(pnl));
  text("pnlNote", errors.portfolio || "After fees and funding.");
  text("portfolio", usd(value));
  text("portfolioNote", errors.portfolio || "Includes vault deposits.");
  showPeriods(
    (period) => ({
      pnl: usd(periods[period].pnl),
      note: errors.portfolio || "Since " + when(periods[period].since, 16),
      details: [figure("Volume", usd(periods[period].volume))],
    }),
    series && Object.values(series).some(item => item.points.length),
  );
  showChart(series && { own: series, changes: periods }, errors.portfolio);
  saved = {
    positions,
    incomplete: Boolean(errors.positions || errors.balances || errors.mode),
  };
  el("balances").replaceChildren(
    ...(balances || []).map(({ coin, total, hold }) => {
      const line = node(
        "p",
        show(total, fine) + " " + (coin || "of an unknown coin"),
      );
      line.append(node("small", show(hold, fine) + " on hold"));
      return line;
    }),
  );
  text(
    "balancesNote",
    errors.balances ||
      (balances.length ? "" : "None. ") + "Never added to the account value.",
  );
  text("account", modes[mode] || unavailable);
  text(
    "accountNote",
    errors.mode || (modes[mode] ? "Hyperliquid calls this " + mode + "." : ""),
  );
}

function paintPumpfun({ address, sol, tokens, tokens_total, errors }) {
  showName(sample ? "Demo wallet" : short(address), address);
  showResult(sol === null ? unavailable : exact(sol) + " SOL");
  text(
    "pnlNote",
    (errors.sol ? errors.sol + " " : "") +
      "Profit, value and rank are not shown, because the free public data does not support a reliable profit figure.",
  );
  text("portfolio", show(tokens_total, count));
  text("portfolioNote", errors.tokens || "");
  saved = { tokens, total: tokens_total };
}

function paint(data, current) {
  if (site === "hyperliquid") return paintHyperliquid(data);
  if (site === "pumpfun") return paintPumpfun(data);
  showProfile(data, current);
  showNumbers(data);
  showChart(data.series, data.errors.series);
}

const views = ["overview", "chart", "records", "payments"];
function see(name) {
  el("board").setAttribute("data-view", name);
  press("see-", views, name);
  scrollTo(0, 0);
}
for (const name of views) el("see-" + name).onclick = () => see(name);

let shown = null;
let range = "all",
  style = "line";
let points = [],
  spots = [],
  at = 0;

function press(prefix, names, chosen) {
  for (const name of names)
    el(prefix + name).setAttribute("aria-pressed", String(name === chosen));
}

function showChart(series, error) {
  shown = series;
  // Hyperliquid sends a history for each period. Polymarket sends one for all of them.
  const all = series?.own ? Object.values(series.own) : series ? [series] : [];
  const any = all.some(found => found.points.length);
  nameChart();
  el('controls').hidden = !any;
  if (any) return showRange('all');
  points = [];
  el('plot').hidden = true;
  text('chartNote', error || (all.some(found => found.skipped) ? 'The profit history could not be read.' : 'No profit history is available.'));
}

// A period's own history starts at zero, so it must not look like the all-time profit.
function nameChart(since) {
  const title = since === undefined ? 'PnL history' : 'Profit since ' + when(since, 16);
  text('chartTitle', title);
  el('chart').setAttribute('aria-label', title + ', one point at a time');
}

function showRange(name) {
  range = name;
  press('range-', Object.keys(spans), name);
  Object.keys(spans).forEach((period, i) =>
    el('periods').children[i].children[0].setAttribute('aria-pressed', String(period === name)));
  // A period starts at the point its result is counted from.
  const since = name === 'all' ? 0 : shown.changes?.[name]?.since ?? Infinity;
  points = shown.own ? shown.own[name].points : shown.points.filter(([time]) => time >= since);
  nameChart(shown.own && name !== 'all' && points.length ? since : undefined);
  draw();
}

function draw() {
  el("plot").hidden = !points.length;
  if (!points.length) {
    text("read", "");
    text("chartNote", "No readable profit history for this period.");
    return;
  }
  const values = points.map(([, value]) => Number(value));
  let low = Math.min(...values),
    high = Math.max(...values);
  const limits = usd(low) + " to " + usd(high);
  if (style === "bars") {
    low = Math.min(low, 0);
    high = Math.max(high, 0);
  }
  // Whole dollars would repeat a label when the values are close together.
  const label = (value) =>
    show(value, high - low < 1000 ? dollars : wholeDollars);
  const flat = label(low) === label(high);
  text("high", flat ? "" : label(high));
  text("middle", label((low + high) / 2));
  text("low", flat ? "" : label(low));
  if (flat) {
    low -= 1;
    high += 1;
  }
  const start = points[0][0],
    last = points.at(-1)[0],
    span = last - start;
  const height = (value) => 214 - (208 * (value - low)) / (high - low);
  spots = points.map(([time, value]) => [
    span ? (480 * (time - start)) / span : 240,
    height(value),
  ]);
  // One moment has no width, so draw it as a level line.
  const path = span
    ? spots
    : [
        [0, spots.at(-1)[1]],
        [480, spots.at(-1)[1]],
      ];
  const corners =
    style === "steps"
      ? path.flatMap(([x, y], i) =>
          i
            ? [
                [x, path[i - 1][1]],
                [x, y],
              ]
            : [[x, y]],
        )
      : path;
  const line =
    style === "bars" ? "" : corners.map((spot) => spot.join(",")).join(" ");
  el("line").setAttribute("points", line);
  el("area").setAttribute(
    "points",
    style === "line" ? "0,214 " + line + " 480,214" : "",
  );
  drawBars(values, height(0));
  text("from", when(start, 10));
  text("to", span ? when(last, 10) : "");
  const {skipped} = shown.own?.[range] || shown;
  text('chartNote', (shown.own && range !== 'all' ? 'Counted from zero at the start of this period. ' : '') + sites[site].measure + ' ' + when(start, 10) + ' to ' + when(last, 10) + ', latest ' + usd(values[values.length-1]) +
    ', range ' + limits + '.' + (skipped ? ' ' + count.format(skipped) + ' unreadable points left out' +
      (range === 'all' || shown.own ? '.' : ' of the whole history.') : ''));
  el("chart").setAttribute("aria-valuemax", points.length - 1);
  seek(points.length - 1);
}

function drawBars(values, zero) {
  const gaps = spots
    .slice(1)
    .map(([x], i) => x - spots[i][0])
    .filter((gap) => gap > 0);
  const width = Math.max(1, Math.min(12, 0.8 * Math.min(...gaps)));
  // A result too small to see still gets a mark.
  const ends = {
    pos: (y) => [zero, Math.min(y, zero - 1)],
    neg: (y) => [zero, Math.max(y, zero + 1)],
    "": () => [zero - 1, zero + 1],
  };
  for (const [id, sign] of [
    ["gains", "pos"],
    ["losses", "neg"],
    ["zeros", ""],
  ]) {
    const bars = spots
      .filter((spot, i) => tone(usd(values[i])) === sign)
      .map(([x, y]) => "M" + x + " " + ends[sign](y).join("V"));
    el(id).setAttribute("d", style === "bars" ? bars.join("") : "");
    el(id).setAttribute("stroke-width", width);
  }
}

function seek(to) {
  at = Math.max(0, Math.min(points.length - 1, to));
  const [x, y] = spots[at],
    [time, value] = points[at];
  el("mark").setAttribute("d", "M" + x + " 0V220");
  el("dot").setAttribute("d", "M" + x + " " + y + "h.01");
  text("read", when(time, 16) + " · " + show(value, dollars));
  el("chart").setAttribute("aria-valuenow", at);
  el("chart").setAttribute("aria-valuetext", el("read").textContent);
}

for (const name of Object.keys(spans))
  el("range-" + name).onclick = () => showRange(name);
for (const name of ["line", "steps", "bars"]) {
  el("as-" + name).onclick = () => {
    const kept = at;
    style = name;
    press("as-", ["line", "steps", "bars"], name);
    draw();
    if (points.length) seek(kept);
  };
}
el("chart").onkeydown = (event) => {
  // Alt and an arrow is the browser's own Back.
  if (event.altKey || event.ctrlKey || event.metaKey) return;
  const to = {
    ArrowLeft: at - 1,
    ArrowDown: at - 1,
    ArrowRight: at + 1,
    ArrowUp: at + 1,
    PageDown: at - 10,
    PageUp: at + 10,
    Home: 0,
    End: points.length - 1,
  }[event.key];
  if (to === undefined) return;
  event.preventDefault();
  seek(to);
};
el("chart").onpointerdown = (event) => {
  const box = el("chart").getBoundingClientRect();
  const away = (i) =>
    Math.abs(spots[i][0] - (480 * (event.clientX - box.left)) / box.width);
  seek(spots.reduce((best, spot, i) => (away(i) < away(best) ? i : best), 0));
};
el("chart").onpointermove = (event) => {
  if (event.pointerType === "mouse" || event.buttons)
    el("chart").onpointerdown(event);
};

// The curve and PumpSwap write SOL in two ways.
const sol = ["1".repeat(32), "So" + "1".repeat(40) + "2"];
// Exact decimal text, grouped without passing through a rounded number.
function exact(amount) {
  const found = /^(\d+)(\.\d+)?$/.exec(
    typeof amount === "string" ? amount : "",
  );
  return found
    ? found[1].replace(/\B(?=(\d{3})+$)/g, ",") + (found[2] || "")
    : unavailable;
}
function coin(mint) {
  if (sol.includes(mint)) return node("span", "SOL");
  if (!mint) return node("span", "Unknown coin");
  const button = node("button", short(mint), "copy");
  button.type = "button";
  button.title = mint;
  button.setAttribute("aria-label", "Copy coin address " + mint);
  button.onclick = async () => {
    const current = list;
    let done = "Copied " + mint;
    try {
      await navigator.clipboard.writeText(mint);
    } catch {
      done = "This browser blocked copying. The address is " + mint;
    }
    if (current === list) text("copied", done);
  };
  return button;
}
const amountOf = (amount, mint, note) =>
  exact(amount) === unavailable
    ? unavailable
    : [exact(amount) + " ", coin(mint), ...(note ? [node("small", note)] : [])];
// A fee in the traded coin is already in the amount. Any other fee comes on top of the price.
const inCoin = (row) => Boolean(row.fee_mint) && row.fee_mint === row.coin_mint;
const word = (value) =>
  value ? value[0].toUpperCase() + value.slice(1) : unavailable;
const yes = (value) =>
  typeof value === "boolean" ? (value ? "Yes" : "No") : unavailable;
function funding(value) {
  const written = usd(value);
  return tone(written)
    ? (value > 0 ? "Paid " : "Received ") + usd(Math.abs(value))
    : written;
}

const base = "default";
// Each kind: its name, headings and cells, then `local` for rows that came with the overview,
// `exchanges` for a choice of exchange, `ask` for the server's name and `press` for rows read only on a press.
const kinds = {
  open: [
    "Open positions",
    ["Market", "Outcome", "Size", "Avg", "Now", "Value", "uPnL", "Fees"],
    (r) => [
      market(r),
      r.outcome || unavailable,
      show(r.size, shares),
      show(r.average, priced),
      show(r.price, priced),
      usd(r.value),
      gain(r.pnl),
      usd(r.fees),
    ],
  ],
  closed: [
    "Closed positions",
    ["Market", "Outcome", "Bought", "Avg", "Realized"],
    (r) => [
      market(r),
      r.outcome || unavailable,
      usd(r.bought),
      show(r.average, priced),
      gain(r.pnl),
    ],
  ],
  // Only a trade has a side.
  activity: [
    "Activity",
    ["When", "Type", "Side", "Market", "USDC", "Size"],
    (r) => [
      when(r.timestamp),
      r.type || unavailable,
      r.side || (r.type === "TRADE" ? unavailable : ""),
      market(r),
      usd(r.cash),
      show(r.size, shares),
    ],
  ],
  trades: [
    "Trades",
    ["When", "Side", "Market", "Outcome", "Px", "Size"],
    (r) => [
      when(r.timestamp),
      r.side || unavailable,
      market(r),
      r.outcome || unavailable,
      show(r.price, priced),
      show(r.size, shares),
    ],
  ],
  positions: [
    "Positions",
    [
      "Coin",
      "Side",
      "Size",
      "Entry",
      "Value",
      "uPnL",
      "Leverage",
      "Liquidation",
      "Funding",
    ],
    (r) => [
      r.coin || unavailable,
      word(r.side),
      show(r.size, fine),
      show(r.entry, fine),
      usd(r.value),
      gain(r.unrealized),
      r.leverage != null ? count.format(r.leverage) + "x" : unavailable,
      show(r.liquidation, fine),
      funding(r.funding),
    ],
    { local: "positions", exchanges: true },
  ],
  // Only an order that waits for a price has a trigger.
  orders: [
    "Orders",
    ["When", "Coin", "Side", "Type", "Price", "Size", "Trigger", "Reduce only"],
    (r) => [
      when(r.time),
      r.coin || unavailable,
      word(r.side),
      r.type || unavailable,
      show(r.price, fine),
      show(r.size, fine),
      r.trigger === null && !/stop|take/i.test(r.type)
        ? ""
        : show(r.trigger, fine),
      yes(r.reduce_only),
    ],
    { exchanges: true },
  ],
  fills: [
    "Fills",
    [
      "When",
      "Coin",
      "Direction",
      "Price",
      "Size",
      "Closed PnL, before fees",
      "Fee",
    ],
    (r) => [
      when(r.time),
      r.coin || unavailable,
      r.direction || word(r.side),
      show(r.price, fine),
      show(r.size, fine),
      gain(r.closed_pnl),
      r.fee != null
        ? show(r.fee, fine) + " " + (r.fee_token || "of an unknown coin")
        : unavailable,
    ],
  ],
  coins: [
    "Coins held",
    ["Coin", "Amount"],
    (r) => [coin(r.mint), exact(r.amount)],
    { local: "tokens" },
  ],
  swaps: [
    "Trades",
    ["When", "Side", "Coin", "Amount", "For", "Fee", "Where"],
    (r) => [
      when(r.time),
      word(r.side),
      [
        coin(r.coin_mint),
        ...(r.pump_coin === true ? [node("small", "Pump.fun coin")] : []),
      ],
      exact(r.coin_amount),
      amountOf(r.quote_amount, r.quote_mint, inCoin(r) ? "" : "Before the fee"),
      amountOf(
        r.fee,
        r.fee_mint,
        inCoin(r)
          ? "Already in the amount"
          : r.side === "buy"
            ? "Paid on top"
            : "Taken off what was received",
      ),
      { curve: "Bonding curve", amm: "PumpSwap" }[r.program] || unavailable,
    ],
    { ask: "trades", press: "Read trades" },
  ],
};

let turn = 0;
let ready = false;
let kind = "open";
let list = null;
let exchange = base;
let others = null; // The names of the other exchanges, once they are known.

// Titles and words may wrap. Numbers must not.
const cellClass = (head) =>
  head === "Market"
    ? "name"
    : [
          "Outcome",
          "Type",
          "Side",
          "Coin",
          "Direction",
          "Where",
          "Reduce only",
        ].includes(head)
      ? "words"
      : ["Amount", "For"].includes(head)
        ? "mono whole"
        : "mono";

// The roles keep it a table where a phone stacks its rows.
function part(tag, role) {
  const n = document.createElement(tag);
  n.setAttribute("role", role);
  return n;
}

function startTable(heads) {
  const table = part("table", "table");
  const head = part("thead", "rowgroup"),
    body = part("tbody", "rowgroup");
  const header = part("tr", "row");
  table.setAttribute("aria-label", kinds[kind][0]);
  for (const label of heads) {
    const th = part("th", "columnheader");
    th.textContent = label;
    th.className = cellClass(label);
    th.setAttribute("scope", "col");
    header.append(th);
  }
  head.append(header);
  table.append(head, body);
  el("rows").replaceChildren(table);
  return body;
}

function addRows(page) {
  const [, heads, cells] = kinds[kind];
  for (const row of page.rows) {
    // A position can move between pages. Repeated trades are real and stay.
    if (row.token_id && list.tokens.has(row.token_id)) continue;
    list.tokens.add(row.token_id);
    list.body ||= startTable(heads);
    const tr = part("tr", "row");
    cells(row).forEach((value, i) => {
      const td = part("td", "cell");
      td.className = cellClass(heads[i]);
      td.setAttribute("data-label", heads[i]);
      td.append(...[value].flat());
      tr.append(td);
    });
    list.body.append(tr);
    ++list.count;
  }
  list.excluded += page.excluded || 0;
  if (!list.count)
    el("rows").replaceChildren(
      node("p", page.next ? "No rows on this page." : "None", "muted"),
    );
  text(
    "rowsNote",
    count.format(list.count) +
      (list.count === 1 ? " row" : " rows") +
      (page.next ? " so far." : ".") +
      (list.excluded
        ? " " + count.format(list.excluded) + " for another wallet left out."
        : "") +
      detail(page) + (list.again ? (list.pages.length > 1 ? " First read " : " Read ") + when(list.time) + "." : ""),
  );
}

function showFees(fills, more = false) {
  if (!fills) {
    text("spent", "Not read yet");
    text(
      "spentNote",
      "Open Fills under Wallet records to add up the fees of the fills it loads.",
    );
    return;
  }
  const sums = new Map();
  for (const { fee, fee_token } of fills)
    sums.set(
      fee_token,
      addMoney(sums.has(fee_token) ? sums.get(fee_token) : "0", amount(fee)),
    );
  // One unreadable fee leaves the whole figure unknown.
  const known = [...sums].every(([token, sum]) => token && sum != null);
  // Rebates can be larger than the fees. A sum that rounds to zero is neither.
  const totals = known ? [...sums].map(([token, sum]) => {
    const amount = show(String(sum).replace(/^-/,''), fine);
    return {written: amount + ' ' + token, received: sum < 0 && /[1-9]/.test(amount)};
  }) : [];
  text('spent', !fills.length ? 'None' : known ? totals.map(({written, received}) => (received ? 'Received ' : '') + written).join(' + ') : unavailable);
  const times = fills.map(row => row.time).filter(Number.isFinite);
  text('spentNote', totals.filter(found => found.received).map(({written}) =>
    'Received ' + written + ' more in rebates than was paid in fees. ').join('') + 'Only from the ' + some(fills.length, 'fill') + ' loaded' +
    (times.length ? ', ' + when(Math.min(...times), 10) + ' to ' + when(Math.max(...times), 10) : '') + '.' +
    (more ? ' Load more fills to add theirs.' : ''));
}

const slow =
  "This is slow on purpose: up to three transactions at a time, one every two seconds, because the public node refuses faster reads.";
const missing =
  "Trades made through some trading services are recorded under the service's own account, so they may be missing here.";
// What a list covers, and what it leaves out.
function detail(page) {
  if (kinds[kind][3]?.exchanges) {
    return exchange === base
      ? " Default exchange only. Other exchanges are not read."
      : " Exchange " + exchange + " only.";
  }
  if (kind === "fills") {
    list.fills.push(...page.rows);
    showFees(list.fills, Boolean(page.next));
    return page.capped
      ? " Hyperliquid returns only the newest 2,000 fills here. Older ones are not read."
      : "";
  }
  if (kind === "coins")
    return saved.total > list.count
      ? " The wallet holds " +
          count.format(saved.total) +
          " coins. Only these are listed."
      : "";
  if (kind !== "swaps") return "";
  for (const name of ["read", "unread", "failed"]) list[name] += page[name];
  return (
    " " +
    some(list.read, "transaction") +
    " read, " +
    count.format(list.unread) +
    " unread, " +
    count.format(list.failed) +
    " failed. " +
    missing +
    (page.next ? " " + slow : "")
  );
}

const waiting = press => press ? 'Reading. ' + slow : 'Loading…';
async function loadRows() {
  const current = list, wanted = exchange, {local, exchanges, ask = kind, press} = kinds[kind][3] || {};
  if (current.loading) return;
  if (local && wanted === base) {
    if (saved[local]) addRows({rows: saved[local], next: null});
    else text('rowsNote', 'These rows did not load. Load the wallet again to retry.');
    return;
  }
  current.loading = true;
  text('rowsNote', waiting(press));
  try {
    const page = await get('overview/rows', {kind: ask, ...(exchanges && wanted !== base ? {exchange: wanted} : {}), ...(current.next ? {cursor: current.next} : {})});
    if (exchanges && page.exchange !== wanted) throw new Error('This reply is for another exchange.');
    current.time ??= Math.floor(Date.now() / 1000);
    // Rows that arrive under another tab wait for theirs.
    if (current === list) addRows(page);
    current.next = page.next;
    current.pages.push(page);
    if (current !== list) return;
  } catch (error) {
    const refused = error.reason === 'cursor_refused';
    if (refused) {
      current.next = null;
      current.over = true;
      forget(current);
    }
    if (current !== list) return;
    text('rowsNote', (refused || error.stop || error.message === busyMessage) ? error.message : (error.reason === 'busy' ? error.message : 'These rows did not load.') +
      ' ' + (current.next || press ? 'Choose ' + el('more').textContent : 'Choose the tab') + ' to try again.');
  } finally {
    current.loading = false;
  }
  showMore(press);
}
function showMore(press) {
  const started = list.pages.length > 0 || list.over;
  text('more', !press ? 'Load more' : started ? 'Read more' : press);
  const over = !list.next && (started || !press);
  // A hidden button would drop the keyboard focus.
  if (over && document.activeElement === el('more')) el('rows').focus();
  el('more').hidden = over;
}

// The lists read for this wallet, so that opening a tab again needs no request.
const kept = new Map();
function forget(found) {
  if (kept.get(found.key) === found) kept.delete(found.key);
}

function openList() {
  const [title, , , {exchanges, press} = {}] = kinds[kind];
  const key = exchanges ? kind + ' ' + exchange : kind;
  list = kept.get(key) || {key, seen: new Set(), pages: [], time: null, next: null, loading: false, over: false};
  kept.set(key, list);
  Object.assign(list, {again: list.pages.length > 0, tokens: new Set(), body: null, count: 0, excluded: 0, fills: [], read: 0, unread: 0, failed: 0});
  el('rows').replaceChildren();
  el('rows').setAttribute('aria-label', title);
  showPicker();
  text('copied', '');
  try {
    list.pages.forEach(addRows);
  } catch {
    // Kept rows that cannot be shown are read again.
    forget(list);
    return openList();
  }
  showMore(press);
  if (list.loading) return text('rowsNote', waiting(press));
  if (list.again) return;
  if (!press) return loadRows();
  text('rowsNote', 'No trades are read until you choose Read trades. ' + missing + ' ' + slow);

}
el("exchange").onchange = () => {
  exchange = el("exchange").value;
  if (ready) return openList();
};
// Without a list there is nothing to choose from.
function showPicker() {
  const needed = Boolean(kinds[kind][3]?.exchanges);
  el("picker").hidden = !needed || !others;
  el("exchangeNote").hidden = !needed || !el("exchangeNote").textContent;
}
function showExchanges(names) {
  others = names;
  // A chosen exchange stays in the list for as long as its rows are shown.
  el("exchange").replaceChildren(
    ...[...new Set([base, ...(names || []), exchange])].map((name) => {
      const option = node("option", name === base ? "Default exchange" : name);
      option.value = name;
      return option;
    }),
  );
  el("exchange").value = exchange;
}

for (const name of Object.keys(kinds)) {
  el(name).onclick = () => {
    kind = name;
    press("", Object.keys(kinds), name);
    if (ready) return openList();
  };
}
el("more").onclick = () => loadRows();

const some = (n, one) => count.format(n) + " " + one + (n === 1 ? "" : "s");
const leftOut = (found) =>
  found.excluded
    ? " " + count.format(found.excluded) + " for another wallet left out."
    : "";
const dropped = "did not load.";
// Each part gets its reply, null after a failure, or nothing while it loads.
function rebate(id, label, amount, found) {
  const from = !found
    ? ". " +
      (found === null ? "The payments " + dropped : "Loading the payments…")
    : found.complete
      ? " from " + some(found.count, "payment") + "."
      : ". Counted: the newest " +
        some(found.count, "payment") +
        "." +
        leftOut(found);
  text(id, label + " " + usd(amount) + from);
}
const extras = {
  open(found) {
    if (!found) {
      const state =
        found === null
          ? "The open positions " + dropped
          : "Loading the open positions…";
      text("feesOpen", state);
      text("ready", state);
      return;
    }
    const {
      fees,
      implied,
      redeemable: { count: n, worthless, value },
    } = found;
    const read = found.complete
      ? ""
      : " Counted: the " +
        count.format(found.count) +
        " largest open positions." +
        leftOut(found);
    text(
      "feesOpen",
      "Open positions: " +
        usd(fees) +
        " entry fees on " +
        some(found.count, "position") +
        ", implied " +
        usd(implied) +
        " (total cost less entry cost)." +
        read,
    );
    text(
      "ready",
      (n === null
        ? "Open positions ready to redeem: " + unavailable
        : some(n, "open position") +
          " ready to redeem, worth " +
          usd(value) +
          (worthless
            ? " (" + count.format(worthless) + " of them worth $0)"
            : "")) +
        "." +
        read,
    );
  },
  redeems(found) {
    text("redeems", found === undefined ? "" : usd(found?.total));
    text(
      "redeemsNote",
      !found
        ? found === null
          ? "The redeems " + dropped
          : "Loading…"
        : found.complete
          ? some(found.count, "redeem event") + "."
          : "Sum of the newest " +
            some(found.count, "redeem event") +
            " only." +
            leftOut(found),
    );
  },
  rewards(found) {
    text(
      "rewardsCount",
      !found
        ? found === null
          ? "The reward events " + dropped
          : "Loading the reward events…"
        : found.complete
          ? some(found.count, "reward event") + "."
          : "Counted: the newest " +
            some(found.count, "reward event") +
            "." +
            leftOut(found),
    );
  },
  maker(found) {
    rebate("maker", "Maker", totals?.maker_rebate, found);
  },
  taker(found) {
    rebate("taker", "Taker", totals?.taker_rebate, found);
  },
};

// Each site's lists that load after the overview, with the request for each.
const lists = {
  polymarket: Object.entries(extras).map(([part, show]) => [
    show,
    "overview/extras",
    { part },
  ]),
  hyperliquid: [
    [
      (found) => {
        if (found !== undefined) showExchanges(found?.exchanges ?? null);
        text(
          "exchangeNote",
          found?.exchanges
            ? ""
            : found === undefined
              ? "Loading the other exchanges…"
              : "The other exchanges could not be listed. Choose Refresh to try again.",
        );
        showPicker();
      },
      "overview/rows",
      { kind: "positions" },
    ],
  ],
  pumpfun: [],
};

let reading = 0;
async function loadExtras() {
  const current = turn;
  if (reading === current) return;
  reading = current;
  for (const [show] of lists[site]) show();
  text("extrasNote", "Loading…");
  let failed = Number(Boolean(saved.incomplete));
  // One after another, so a slow part cannot hold back the ones before it.
  for (const [index, [show, path, params]] of lists[site].entries()) {
    try {
      const found = await get(path, params);
      if (current !== turn) return;
      show(found);
      if (!found || found.exchanges === null) ++failed;
    } catch (error) {
      if (current !== turn) return;
      if (error.stop || error.message === busyMessage) {
        for (const [unread] of lists[site].slice(index)) unread(null);
        reading = 0;
        text("extrasNote", error.message);
        return;
      }
      ++failed;
      show(null);
    }
  }
  reading = 0;
  text(
    "extrasNote",
    !sample && site === "polymarket" && Date.now() < busyUntil
      ? busyMessage
      : failed
        ? "Some of this did not load. Choose Refresh to try again."
        : sites[site].read +
          " read " +
          when(Math.floor(Date.now() / 1000)) +
          ".",
  );
}
async function refresh() {
  const current = turn,
    period = range;
  if (reading === current) return;
  reading = current;
  text("extrasNote", "Loading…");
  try {
    const data = await get("overview");
    if (current !== turn) return;
    paint(data, current);
    kept.clear();
    showState(data);
  } catch (error) {
    if (current !== turn) return;
    reading = 0;
    text("extrasNote", error.stop || error.message === busyMessage
      ? error.message : "Nothing was refreshed. Choose Refresh to try again.");
    return;
  }
  if (!el("controls").hidden) showRange(period);
  // The totals are new, so the counts beside them start again at once.
  reading = 0;
  return loadExtras();
}
el("refresh").onclick = () => {
  if (ready) return refresh();
};

const nothing = "No wallet is loaded.";
let sample = false;
function valid(value) {
  if (site !== "pumpfun") return evm.test(value);
  try {
    return solana.test(value) && decode58(value).length === 32;
  } catch {
    return false;
  }
}
function mistake(address) {
  if (site !== "pumpfun" && solana.test(address))
    return "This looks like a Solana address. Choose Pump.fun in the menu to read it.";
  if (site === "pumpfun" && evm.test(address))
    return "This looks like a Polymarket or Hyperliquid address. Choose one of them in the menu to read it.";
  return sites[site].wrong;
}

function showState(data) {
  // The demo already says what it is in its own line.
  text(
    "status",
    [
      sample ? "" : sites[site].source,
      Object.keys(data.errors).length ? "Some parts did not load." : "",
    ]
      .filter(Boolean)
      .join(". "),
  );
}

// Forget every figure, row and cursor of the wallet before.
function clear() {
  kept.clear();
  ready = false;
  list = null;
  el("avatar").replaceChildren();
  for (const key of [
    "bio",
    "tier",
    "joined",
    "markets",
    "views",
    "count",
    "pnlRank",
    "volumeRank",
    "fees",
    "rebates",
    "rewards",
    "ready",
    "redeems",
    "feesNote",
    "rebatesNote",
    "rewardsNote",
  ])
    el(key)?.replaceChildren();
  saved = {};
  exchange = base;
  totals = null;
  el("board").hidden = el("parts").hidden = true;
  el("empty").hidden = false;
  el("rows").replaceChildren();
  el("periods").replaceChildren();
  el("balances").replaceChildren();
  showChart(null);
  showExchanges(null);
  showFees(null);
  for (const [show] of lists[site]) show();
  for (const id of [
    "name",
    "shown",
    "pnl",
    "pnlNote",
    "portfolio",
    "portfolioNote",
    "account",
    "accountNote",
    "balancesNote",
    "rowsNote",
    "copied",
    "extrasNote",
  ])
    text(id, "");
}

async function load(address, demoMode = false) {
  controller?.abort();
  controller = new AbortController();
  const signal = controller.signal;
  availableAt = Math.min(availableAt, Date.now() + 350);
  sample = demoMode;
  el("sample").hidden = !sample;
  if (site !== "pumpfun") address = address.toLowerCase();
  hyper = hyperReader((type, dex) => hyperRead(type, address, dex, signal));
  const current = ++turn;
  wallet = address;
  clear();
  text("emptyNote", "Loading this wallet…");
  text("status", "Reading public data…");
  if (!sample && !valid(address)) {
    text("emptyNote", nothing);
    text("status", mistake(address));
    return;
  }

  let data;
  try {
    data = await get("overview");
    if (current !== turn) return;
    paint(data, current);
  } catch (error) {
    if (current !== turn) return;
    text("emptyNote", nothing);
    text(
      "status",
      error instanceof TypeError
        ? "This site could not be read directly in your browser."
        : error.message,
    );
    return;
  }

  for (const [show] of lists[site]) show();
  el("empty").hidden = true;
  see("overview");
  el("board").hidden = el("parts").hidden = false;
  showState(data);
  ready = true;
  await openList();
  if (current === turn) return loadExtras();
}

el("search").onsubmit = (event) => {
  event.preventDefault();
  return load(el("address").value.trim());
};
function showSite() {
  const own = sites[site];
  text(
    "disclosure",
    {
      polymarket:
        "Public addresses go to data-api.polymarket.com and polymarket.com. Pictures load from polymarket-upload.s3.us-east-2.amazonaws.com.",
      hyperliquid: "Public addresses go to api.hyperliquid.xyz.",
      pumpfun:
        "Public addresses go to api.mainnet-beta.solana.com. The node blocked our browser test. If live data is unavailable, use the demo.",
    }[site],
  );
  el("site").value = site;
  document.title = "Polywitness · " + own.title;
  el("address").setAttribute("placeholder", own.hint);
  el("board").setAttribute("data-site", site);
  el("paymentsCard").setAttribute("aria-label", own.cards || "");
  for (const [id, value] of Object.entries({
    emptyTitle: own.title,
    emptyNote: own.intro,
    resultTitle: own.result,
    portfolioTitle: own.first,
    periodsNote: own.periods || "",
    paymentsTitle: own.payments || "",
    about: own.about,
    owner: own.owner,
  }))
    text(id, value);
  for (const { parts, kinds } of Object.values(sites)) {
    for (const id of [...parts, ...kinds])
      el(id).hidden = ![...own.parts, ...own.kinds].includes(id);
  }
  kind = own.kinds[0];
  press("", Object.keys(kinds), kind);
}
el("site").onchange = () => {
  // A reply that is still on its way belongs to the site before.
  ++turn;
  controller?.abort();
  hyper = null;
  clear();
  site = el("site").value;
  wallet = "";
  el("address").value = "";
  text("status", "");

  showSite();
  if (sample) return load("", true);
};

function resetDemo() {
  el("address").value = "";
  return load("", true);
}
el("reset").onclick = resetDemo;
window.addEventListener("pagehide", resetDemo);
showSite();
resetDemo();
