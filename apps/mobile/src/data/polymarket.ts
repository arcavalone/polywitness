import type { Wallet } from '../types';
import { amount, date, list, part, read, row, timestamp, usd, words } from './common';
import {tradePrice} from '../insights/dna.mjs';

const api = 'https://data-api.polymarket.com/v2/';
export async function polymarket(w: Wallet, signal?: AbortSignal) {
  function verifyIdentity(data:Record<string,unknown>){
    if(data.proxy_wallet!==undefined&&words(data.proxy_wallet).toLowerCase()!==w.address.toLowerCase())
      throw Error('Summary belongs to another wallet.');
  }
  async function get(path:string){
    const data=row(row(await read(api+path.replace('?', '?user='+w.address+'&'),signal)).data);
    verifyIdentity(data);
    return data;
  }
  const stats = await part(w, 'Position PnL', signal, async () => {
    const p = row((await get('user-stats?')).all_time_pnl);
    verifyIdentity(p);
    if(p.timestamp!==undefined){
      const when=timestamp(p.timestamp)*1000;
      const now=Date.now();
      if(!Number.isSafeInteger(when)||when<1e12||when>now+10000)throw Error('Invalid PnL time.');
      if(when<=now)w.venueAsOf=when;
      else w.notes.push('The venue clock is slightly ahead. This PnL reading has no verified cutoff.');
    }
    const value = amount(p.position_pnl);
    const fee = amount(p.fees_paid);
    const facts = {realized:p.realized_pnl, unrealized:p.unrealized_pnl, paid:p.fees_paid,
      refund:p.fees_refunded, maker:p.maker_rebate, taker:p.taker_rebate, reward:p.reward_income};
    w.evidence = Object.fromEntries(Object.entries(facts).filter(([,v])=>amount(v)!==null)
      .map(([k,v])=>[k,String(v)]));
    if(value!==null) w.exact=String(p.position_pnl);
    w.stats.push(
      {label:'Realized', value:usd(p.realized_pnl)},
      {label:'Unrealized', value:usd(p.unrealized_pnl)},
      {label:'Fees paid', value:usd(fee === null ? null : -fee)},
      {label:'Fees refunded', value:usd(p.fees_refunded)},
      {label:'Maker rebate', value:usd(p.maker_rebate)},
      {label:'Taker rebate', value:usd(p.taker_rebate)},
      {label:'Rewards', value:usd(p.reward_income)},
    );
    if (value === null) throw Error();
    w.value = value;
  });
  const history = await part(w, 'PnL history', signal, async () => {
    const points = list((await get('user-pnl?interval=all&fidelity=1d')).points, 10000).map(item => {
      const r = row(item);
      const value = amount(r.position_pnl);
      if (value === null) throw Error();
      return {ms: timestamp(r.timestamp) * 1000, value};
    }).sort((a,b) => a.ms - b.ms);
    if (!points.length) throw Error();
    w.series.all = points.map(p => p.value);
    w.seriesTimes = {all:points.map(p=>p.ms)};
    const now = Date.now();
    for (const [k, days] of [['day',1], ['week',7], ['month',30]] as const) {
      // Match phone summary() and desktop changes() at period boundaries.
      const cutoff = now - days * 86400000;
      let i = points.length - 1;
      while (i >= 0 && points[i].ms > cutoff) i--;
      if (i >= 0) w.seriesTimes[k] = w.seriesTimes.all!.slice(i);
      w.series[k] = i < 0 ? [0, ...w.series.all] : w.series.all.slice(i);
    }
    w.notes.push('Daily samples show cumulative position PnL. Shorter histories use a zero baseline.');
  });
  const activity = await part(w, 'Activity', signal, () => polyPage(w, signal));
  if (!stats && !history && !activity && !w.stats.some(s => s.value !== '—')) throw Error('Polymarket data unavailable.');
}

const past = new WeakMap<Wallet, Set<string>>();
export async function polyPage(w: Wallet, signal?: AbortSignal, previous?: Wallet) {
  const url = api + 'activity?start=1&limit=50&sort_by=TIMESTAMP&sort_direction=DESC' +
    '&exclude_deposits_withdrawals=false&user=' + w.address +
    (w.cursor ? '&cursor=' + encodeURIComponent(w.cursor) : '');
  const result = row(await read(url, signal));
  const data = list(result.data, 50);
  const {has_more, next_cursor} = row(result.pagination);
  const seen = new Set(previous ? past.get(previous) : []);
  if (w.cursor) seen.add(w.cursor);
  if (typeof has_more !== 'boolean' || (has_more
    ? !data.length || typeof next_cursor !== 'string' || !next_cursor || next_cursor.length > 2048 || seen.has(next_cursor)
    : next_cursor !== null)) throw Error('Invalid page. Refresh this wallet.');
  const start = w.activity.length;
  for (const item of data) {
    try {
      const r = row(item);
      if (words(r.proxy_wallet).toLowerCase() !== w.address || !words(r.type)) continue;
      const ms = timestamp(r.timestamp) * 1000;
      const asset = words(r.token_id);
      const side = words(r.side).toLowerCase();
      const shares = String(r.size);
      const price = tradePrice(r.price);
      const condition=words(r.condition_id);
      const trade = words(r.type).toUpperCase()==='TRADE' && r.is_combo!==true && /^[1-9]\d{0,77}$/.test(asset)
        && (side==='buy'||side==='sell') && /^\d{1,12}(\.\d{1,12})?$/.test(shares) && Number(shares)>0;
      w.activity.push({
        ms, ...(trade && (side==='buy'||side==='sell') ? {replay:{asset,side,shares,
          ...(/^0x[0-9a-f]{64}$/i.test(condition)?{condition:condition.toLowerCase()}:{}),
          ...(price!==undefined ? {price} : {})}} : {}),
        id: String(w.activity.length),
        title: words(r.title) || words(r.type),
        detail: [words(r.type), words(r.side), words(r.outcome)].filter(Boolean).join(' · '),
        amount: usd(r.usdc_size),
        time: date(ms),
      });
    } catch { /* Report excluded records below. */ }
  }
  if (w.activity.length - start !== data.length) w.notes.push('Some unverified activity was excluded.');
  w.cursor = has_more ? String(next_cursor) : undefined;
  past.set(w, seen);
}
