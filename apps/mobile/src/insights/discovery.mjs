// Public contract: https://data-api.polymarket.com/v2/openapi.json
// The board is an offset-zero page. Wallet lookups have a different shape.
// All discovery filters below operate locally on this page.
export const categories = Object.freeze(['overall','sports','politics','crypto','esports','combos']);
const periods = ['day','week','month','all'];
const samples = ['Sample A','Sample B'];
const isRecord = x => x !== null && typeof x === 'object' && !Array.isArray(x);
const isWallet = x => typeof x === 'string' && /^0x[a-f0-9A-F]{40}$/.test(x);
const finite = n => Number.isFinite(n) && Math.abs(n) <= 1e15;

function settings({period,category,sort,limit}) {
  if (!periods.includes(period) || !categories.includes(category) ||
      !['volume','pnl'].includes(sort) || (sort === 'volume' && category === 'combos') ||
      !Number.isInteger(limit) || limit < 1 || limit > 25) throw Error('Invalid leaderboard selection.');
  return {period,category,sort,limit};
}

export function leaderboardUrl(query) {
  const {period,category,sort,limit} = settings(query);
  return 'https://data-api.polymarket.com/v2/leaderboard?time_period=' + period +
    '&category=' + category + '&sort_by=' + sort.toUpperCase() + '&limit=' + limit;
}

// The mobile JSON reader preserves number tokens as strings.
function integer(x) {
  if (typeof x === 'string' && /^(0|[1-9]\d{0,9})$/.test(x)) x = Number(x);
  return Number.isSafeInteger(x) ? x : null;
}

function decimal(x) {
  if (typeof x === 'string' && x.length <= 90 && /^-?\d+(?:\.\d+)?(?:e[+-]?\d+)?$/i.test(x)) {
    if (Number(x) === 0 && /[1-9]/.test(x.split(/e/i)[0])) return null;
    x = Number(x);
  }
  return finite(x) ? x : null;
}

function label(name, address) {
  // Display only. Drop control characters and directional overrides.
  const text = typeof name === 'string' && name.length <= 80 ?
    name.replace(/[\u0000-\u001f\u007f-\u009f\u061c\u200b-\u200f\u2028-\u202e\u2060-\u206f\ufeff\u{e0000}-\u{e007f}]/gu,'').trim() : '';
  return text && !isWallet(text.toLowerCase()) ? text : address.slice(0,6) + '…' + address.slice(-4);
}

function page(query,demo,rows,received,hasMore) {
  const excluded = received - rows.length;
  return {query,demo,rows,received,excluded,filtered:0,hasMore,partial:hasMore || excluded > 0};
}

export function normalizeLeaderboard(reply, selection) {
  const query = settings(selection);
  const {limit,sort} = query;
  const data = reply?.data, pagination = reply?.pagination;
  if (!isRecord(reply) || !Array.isArray(data) || data.length > limit || !isRecord(pagination) ||
      integer(pagination.limit) !== limit || integer(pagination.offset) !== 0 ||
      typeof pagination.has_more !== 'boolean') throw Error('Invalid leaderboard page.');
  const {has_more:hasMore,next_cursor:cursor} = pagination;
  if (hasMore ? !data.length || typeof cursor !== 'string' || cursor.length > 2048 || !cursor.trim()
              : cursor != null) throw Error('Invalid leaderboard pagination.');

  const rows = [], seen = new Set();
  let priorIndex = -1;
  for (const [index,item] of data.entries()) {
    if (!isRecord(item) || !isWallet(item.user_id)) continue;
    const address = item.user_id.toLowerCase();
    const rank = integer(item.rank), pnl = decimal(item.pnl), volume = decimal(item.volume);
    if (seen.has(address) || rank === null || rank < 1 || rank > index + 1 || pnl === null ||
        (query.category!=='combos' && (volume === null || volume < 0))) continue;
    const trader = {address,name:label(item.user_name,address),rank,pnl,
      ...(query.category==='combos'?{}:{volume})};
    const previous = rows.at(-1);
    if (previous) {
      const tied = previous[sort] === trader[sort];
      if (previous[sort] < trader[sort] || (tied ? rank !== previous.rank : rank <= priorIndex+1)) continue;
    }
    rows.push(trader);
    priorIndex = index;
    seen.add(address);
  }
  return page(query,false,rows,data.length,hasMore);
}

export function sampleLeaderboard(selection) {
  const query = settings(selection);
  if (query.category !== 'overall') throw Error('Samples cover the overall board only.');
  // Match the sample series for finite windows, and its realized figures for all.
  const values = {
    day: [[23,130],[-14,220]], week: [[115,950],[-49,1980]],
    month: [[164,2800],[-32,4600]], all: [[130,3100],[-52,5200]],
  }[query.period];
  const traders = values.map(([pnl,volume],i) =>
    ({address:samples[i],name:i ? 'Birch' : 'Cedar',pnl,volume}));
  traders.sort((a,b) => b[query.sort] - a[query.sort]);
  const rows = traders.slice(0,query.limit).map((row,i) => ({...row,rank:i+1}));
  return page(query,true,rows,rows.length,rows.length < traders.length);
}

function term(value = '') {
  if (typeof value !== 'string' || value.length > 120) throw Error('Invalid search.');
  return value.trim().toLowerCase();
}

function matches({name,address},search) {
  // A pasted wallet must match the actual account, never a profile label.
  if (isWallet(search)) return address.toLowerCase() === search;
  return address.toLowerCase().includes(search) || name.toLowerCase().includes(search);
}

export function filterLeaderboard(board,{search,minVolume = 0,wallet,minPnl,maxVolume} = {}) {
  if((minPnl!==undefined&&!finite(minPnl))||
    (maxVolume!==undefined&&(!finite(maxVolume)||maxVolume<minVolume)))throw Error('Invalid profit or volume range.');
  if (!finite(minVolume) || minVolume < 0) throw Error('Invalid minimum share volume.');
  const needle = term(search), exact = term(wallet);
  const rows = board.rows.filter(row => (row.volume===undefined
    ? minVolume===0&&maxVolume===undefined
    : row.volume>=minVolume&&(maxVolume===undefined||row.volume<=maxVolume)) &&
    (minPnl===undefined||row.pnl>=minPnl)&&
    (!exact || row.address.toLowerCase() === exact) && matches(row,needle));
  return {...board,rows,filtered:board.received - board.excluded - rows.length};
}

import {cents, covered, hour} from './periods.mjs';

export function performanceReport(wallet,period) {
  const values = wallet.series?.[period];
  const metric = wallet.site === 'hyperliquid' ? 'All-time PnL' : 'All-time position PnL';
  if (wallet.unit !== 'USD' || wallet.metric !== metric || !finite(wallet.value) || wallet.failedParts?.length ||
      !Number.isSafeInteger(wallet.asOf) || wallet.asOf <= 0 || wallet.asOf > 8640000000000000 ||
      !Array.isArray(values) || values.length < 2 || values.length > 10000 ||
      typeof wallet.name !== 'string' || wallet.name.length > 4096) return null;
  if (wallet.demo ? !samples.includes(wallet.address) :
      !isWallet(wallet.address) || !covered(wallet,period,values.length)) return null;
  let peak = values[0], drop = 0,up=0,down=0,high=0,from=0,to=0,best=-Infinity,worst=Infinity;
  for (const [i,n] of values.entries()) {
    if (!finite(n)) return null;
    if(i){
      const step=cents(n-values[i-1]);
      up+=Number(step>0);down+=Number(step<0);
      best=Math.max(best,step);worst=Math.min(worst,step);
    }
    if(n>peak){peak=n;high=i;}
    if(peak-n>drop){drop=peak-n;from=high;to=i;}
  }
  const change=cents(values.at(-1)-values[0]);
  const recoveredAt=drop?values.findIndex((v,i)=>i>to&&v>=values[from]):-1;
  return {wallet,points:values.length,change,drawdown:cents(drop),up,down,flat:values.length-1-up-down,
    best,worst,withoutBest:cents(change-Math.max(best,0)),belowPeak:cents(peak-values.at(-1)),
    from,to,recoveredAt:recoveredAt<0?null:recoveredAt};
}

function comparable(a,b,period) {
  if (a.points !== b.points || Math.abs(a.wallet.asOf-b.wallet.asOf) > hour) return false;
  if (a.wallet.demo) return true;
  const first = a.wallet.seriesTimes[period], second = b.wallet.seriesTimes[period];
  const span = Math.min(first.at(-1)-first[0],second.at(-1)-second[0]);
  const tolerance = Math.min(hour,span * 0.05);
  return first.every((t,i) => Math.abs(t-second[i]) <= tolerance);
}

// At most 30 saved wallets. Evaluate pairwise alignment once. Prefer broad
// coverage, then recent snapshots, without selecting by measured performance.
function cohort(candidates,period) {
  candidates.sort((a,b) => b.wallet.asOf-a.wallet.asOf ||
    (a.wallet.address < b.wallet.address ? -1 : 1));
  const peers = candidates.map(() => new Set());
  for (let i=0; i<candidates.length; i++) {
    for (let j=0; j<i; j++) {
      if (comparable(candidates[i],candidates[j],period)) {
        peers[i].add(j);
        peers[j].add(i);
      }
    }
  }
  let best = [];
  for (let i=0; i<candidates.length; i++) {
    const group = [i];
    for (const j of peers[i]) if (group.every(k => peers[j].has(k))) group.push(j);
    if (group.length > best.length) best = group;
  }
  return best.map(index => candidates[index]);
}

export function rankWatchlist(wallets,{site,demo,period,sort,search,minChange,maxDrawdown,minUp,withoutBest}) {
  if (!Array.isArray(wallets) || wallets.length > 30 || !periods.includes(period) ||
      !['polymarket','hyperliquid','pumpfun'].includes(site) || typeof demo !== 'boolean' ||
        !['change','drawdown','withoutBest'].includes(sort) ||
        (minUp!==undefined&&(!finite(minUp)||minUp<0||minUp>100)) ||
        (withoutBest!==undefined&&typeof withoutBest!=='boolean') ||
      (minChange !== undefined && !finite(minChange)) ||
      (maxDrawdown !== undefined && (!finite(maxDrawdown) || maxDrawdown < 0)))
    throw Error('Invalid watchlist selection.');
  const needle = term(search);
  const selected = wallets.filter(w => w?.site === site && w.demo === demo);
  const received = selected.length;
  const empty = reason => ({rows:[],received,excluded:received,filtered:0,reason});
  if (site === 'pumpfun') return empty('SOL balances have no PnL history to compare.');
  const candidates = selected.map(w => performanceReport(w,period)).filter(Boolean);
  const unique = candidates.filter(({wallet}) => candidates.filter(x =>
    x.wallet.address.toLowerCase() === wallet.address.toLowerCase()).length === 1);
  const group = cohort(unique,period);
  if (demo && site==='polymarket' && unique.length===2 && group.length<2) {
    const older = unique[0].wallet.asOf < unique[1].wallet.asOf ? unique[0].wallet : unique[1].wallet;
    return empty('Sample dates differ. Open '+older.name+' and use What changed? to advance it to the same day.');
  }
  if (group.length < 2) return empty(demo ?
    'Save both samples on this site to compare them.' :
    'Refresh two or more saved wallets with complete, aligned histories for this period.');

  const excluded = received - group.length;
  const direction = sort === 'drawdown' ? 1 : -1;
  group.sort((a,b) => direction * (a[sort]-b[sort]) ||
    (a.wallet.address < b.wallet.address ? -1 : 1));
  let rank = 0;
  const rows = group.map((row,i) => {
    if (!i || row[sort] !== group[i-1][sort]) rank = i+1;
    return {...row,rank};
  }).filter(row => matches(row.wallet,needle) &&
    (minUp===undefined||100*row.up>=minUp*(row.points-1))&&
    (!withoutBest||row.withoutBest>0)&&
    (minChange === undefined || row.change >= cents(minChange)) &&
    (maxDrawdown === undefined || row.drawdown <= cents(maxDrawdown)));
  return {rows,received,excluded,filtered:group.length-rows.length,
    reason:excluded ? 'Excluded duplicate, incomplete or unaligned snapshots.' : ''};
}
