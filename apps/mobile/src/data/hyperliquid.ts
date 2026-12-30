import type { Wallet } from '../types';
import { amount, date, list, part, read, row, timestamp, usd, words } from './common';

function history(data: unknown) {
  return list(data, 2000).map(pair => {
    const [time, value] = list(pair, 2);
    const n = amount(value);
    if (n === null) throw Error();
    return {time:timestamp(time), value:n};
  }).sort((a,b) => a.time - b.time);
}

// Keep the same local weight budget as the phone reader across successive lookups.
let credit = 200;
let last = Date.now();
async function info(user: string, type: 'portfolio'|'userFills', signal?: AbortSignal) {
  const now = Date.now();
  credit = Math.min(200, credit + (now - last) / 100);
  last = now;
  if (credit < 20) throw Error('Please wait before refreshing.');
  credit -= 20;
  const response = await read('https://api.hyperliquid.xyz/info', signal, {type,user});
  if (type === 'userFills' && Array.isArray(response)) credit -= Math.ceil(response.length / 20);
  return response;
}

const fills = new WeakMap<Wallet, Wallet['activity']>();
export function fillPage(w: Wallet, previous: Wallet) {
  const data = fills.get(previous);
  if (!data) throw Error('Refresh to reload recent fills.');
  w.activity = data.slice(0, w.activity.length + 50);
  w.cursor = w.activity.length < data.length ? String(w.activity.length) : undefined;
  if (w.cursor) fills.set(w, data);
}

export async function hyperliquid(w: Wallet, signal?: AbortSignal) {
  const portfolio = await part(w, 'Portfolio', signal, async () => {
    const parts = new Map(list(await info(w.address,'portfolio',signal), 32).map(pair => {
      const [k,v] = list(pair, 2);
      return [k,row(v)] as const;
    }));
    for (const k of ['day','week','month','all'] as const) {
      const p = parts.get(k === 'all' ? 'allTime' : k);
      try {
        const series = history(p?.pnlHistory);
        if (!series.length) throw Error();
        w.series[k] = series.map(p => p.value);
        (w.seriesTimes ??= {})[k] = series.map(p => p.time);
      } catch { w.notes.push('Missing PnL history (' + k + ').'); }
    }
    w.value = w.series.all?.at(-1) ?? null;
    let account: number | undefined;
    try { account = history(parts.get('day')?.accountValueHistory).at(-1)?.value; }
    catch { w.notes.push('Account value unavailable.'); }
    if (account !== undefined) w.evidence = {balance: String(account)};
    w.stats.push(
      {label:'Account incl. vaults', value:usd(account)},
      {label:'All-time volume', value:usd(parts.get('allTime')?.vlm)},
    );
    if (!Object.keys(w.series).length && w.stats.every(s => s.value === '—')) throw Error();
    w.notes.push('Charts show PnL for each selected period.');
  });
  const activity = await part(w, 'Recent fills', signal, async () => {
    const data = list(await info(w.address,'userFills',signal), 2000);
    const items = data.flatMap((item,i) => {
      try {
        const r = row(item);
        const ms = timestamp(r.time);
        const coin = words(r.coin);
        if (!coin) return [];
        const price = amount(r.px) === null ? '—' : '$' + String(r.px);
        return [{ms, record:{
          id:String(i), title:[words(r.dir), coin].filter(Boolean).join(' '),
          detail:(amount(r.sz) ?? '—') + ' @ ' + price + ' · Closed PnL',
          amount:usd(r.closedPnl), time:date(ms), ms,
        }}];
      } catch { return []; }
    });
    if (items.length !== data.length) w.notes.push('Some invalid fills were excluded.');
    if (data.length === 2000) w.notes.push('Limited to the most recent 2,000 fills.');
    fills.set(w, items.sort((a,b) => b.ms - a.ms).map(i => i.record));
    fillPage(w,w);
  });
  if (!portfolio && !activity) throw Error('Hyperliquid data unavailable.');
}
