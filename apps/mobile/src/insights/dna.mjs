// Normalized Polymarket fills only. Callers establish wallet attribution.
// Keep 12 places per operand and the full 24 places in each product.
const scale = 10n ** 12n;
const maxRows = 10000;
const commonLimit = 20;

function units(value, price = false, boundary = false) {
  if (typeof value !== 'number' && typeof value !== 'string') return null;
  const text = String(value);
  if (text.length > (price ? 90 : 48)) return null;
  const match = /^(\d{0,12})(?:\.(\d{1,88}))?(?:[eE]([+-]?\d{1,2}))?$/.exec(text);
  if (!match || !(match[1] || match[2])) return null;
  const [, integer, fraction = '', power = '0'] = match;
  const digits = BigInt(integer + fraction);
  const shift = 12 + Number(power) - fraction.length;
  const factor = 10n ** BigInt(Math.abs(shift));
  // Average prices can have more digits than the ledger. Round the original
  // decimal once, half up. A share count must still be representable exactly.
  if (!price && shift < 0 && digits % factor !== 0n) return null;
  const result = shift < 0 ? (digits + (price ? factor / 2n : 0n)) / factor : digits * factor;
  // Only genuine interior averages can lose their reference at a rounding boundary.
  if(boundary && shift<0 && digits>0n && digits<scale*factor && (result===0n||result===scale))
    return 0n;
  if (price && result >= scale) return null;
  return result > 0n && result < scale * scale ? result : null;
}

export function tradePrice(value) {
  return savedPrice(value) ?? undefined;
}

export function savedPrice(value) {
  const raw = units(value, true, true);
  if(raw===0n)return null;
  return raw === null ? undefined : format(raw, 12);
}

function format(units, places) {
  const text = String(units).padStart(places + 1, '0');
  const fraction = text.slice(-places).replace(/0+$/, '');
  return text.slice(0, -places) + (fraction ? '.' + fraction : '');
}

function median(values, places) {
  values.sort((a, b) => a < b ? -1 : a > b ? 1 : 0);
  const middle = Math.floor(values.length / 2);
  if (values.length % 2) return format(values[middle], places);
  // Preserve a half-unit in the last place.
  return format((values[middle-1] + values[middle]) * 5n, places + 1);
}

function time(ms) {
  return Number.isSafeInteger(ms) && ms >= 0 && ms <= 8640000000000000;
}

function checkWindow({startMs, endMs}) {
  if ((startMs !== undefined && !time(startMs)) || (endMs !== undefined && !time(endMs)) || startMs > endMs)
    throw Error('Use an ordered window in whole UTC milliseconds.');
}

function sample(rows) {
  if (!Array.isArray(rows) || rows.length > maxRows) throw Error('Supply at most 10,000 fills per wallet.');
  const fills = [];
  let start = Infinity, end = -Infinity;
  for (const row of rows) {
    if (!time(row?.ms) || typeof row.asset !== 'string' || !/^[1-9]\d{0,77}$/.test(row.asset)) continue;
    const side = typeof row.side === 'string' ? row.side.toLowerCase() : '';
    if (side !== 'buy' && side !== 'sell') continue;
    const shares = units(row.shares), price = units(row.price, true);
    if (!shares || !price || price >= scale) continue;
    const role = typeof row.role === 'string' ? row.role.toLowerCase() : '';
    const condition = typeof row.condition === 'string' && /^0x[0-9a-f]{64}$/i.test(row.condition)
      ? row.condition.toLowerCase() : null;
    const title = typeof row.title === 'string'
      ? row.title.slice(0,120).replace(/[\u0000-\u001f\u007f-\u009f\u202a-\u202e\u2066-\u2069]/g,'').trim() : '';
    fills.push({ms:row.ms, asset:row.asset, side, shares, cost:shares * price, role, condition, title});
    start = Math.min(start, row.ms);
    end = Math.max(end, row.ms);
  }
  return {input:rows.length, fills, start, end};
}

function firstTitle(a, b) {
  return !a || (b && b < a) ? b : a;
}

function mostFrequent(groups) {
  let best = null;
  for (const [id, group] of groups) {
    if (!best || group.count > best.count || (group.count === best.count && id < best.id))
      best = {id, count:group.count};
  }
  return best;
}

function activityReport(included,markets,total){
  const days=new Set(),times=[],ranges=[0,0,0];
  let bought=0n,largest=0n;
  const pct=n=>total?Number((n*10000n+total/2n)/total)/100:null;
  for(const f of included){
    days.add(Math.floor(f.ms/86400000));
    times.push(f.ms);
    if(f.side==='buy')bought+=f.cost;
    if(f.cost>largest)largest=f.cost;
    // Use the exact product for the 20 and 80 cent boundaries.
    ranges[f.cost*5n<f.shares*scale?0:f.cost*5n>f.shares*scale*4n?2:1]++;
  }
  times.sort((a,b)=>a-b);
  const intervals=times.slice(1).map((t,i)=>t-times[i]).sort((a,b)=>a-b);
  const n=intervals.length;
  const middle=n?intervals[Math.floor(n/2)]/2+intervals[Math.floor((n-1)/2)]/2:null;
  const bySize=Array.from(markets.entries()).sort(([a,x],[b,y])=>
    x.cost===y.cost?(a<b?-1:a===b?0:1):x.cost>y.cost?-1:1);
  const leaders=bySize.slice(0,3);
  const known=bySize.reduce((s,[,m])=>s+m.cost,0n);
  return {
    activeDays:days.size,medianGapMs:middle,sameTimeGaps:intervals.filter(n=>!n).length,
    buyUsd:total?format(bought,24):null,sellUsd:total?format(total-bought,24):null,
    largestFillUsd:total?format(largest,24):null,largestFillPct:pct(largest),
    priceCounts:{below20:ranges[0],from20to80:ranges[1],above80:ranges[2]},
    identifiedVolumePct:pct(known),topThreePct:leaders.length?pct(leaders.reduce((s,[,m])=>s+m.cost,0n)):null,
    topByVolume:leaders.map(([condition,m])=>({condition,title:m.title,count:m.count,
      volumeUsd:format(m.cost,24),pct:pct(m.cost)})),
  };
}

function summarize({input, fills}, startMs, endMs) {
  const hours = Array(24).fill(0);
  const markets = new Map(), outcomes = new Map();
  const sizes = [], costs = [];
  let buys = 0, maker = 0, taker = 0, unknownMarket = 0, bothSides = 0, total = 0n;
  const included=[];
  for (const fill of fills) {
    const {ms, asset, side, role, condition, title, shares, cost}=fill;
    if ((startMs !== null && ms < startMs) || (endMs !== null && ms > endMs)) continue;
    hours[new Date(ms).getUTCHours()]++;
    included.push(fill);
    if (side === 'buy') buys++;
    if (role === 'maker') maker++;
    if (role === 'taker') taker++;
    sizes.push(shares);
    costs.push(cost);
    total += cost;
    const outcome = outcomes.get(asset) ?? {count:0, buy:false, sell:false};
    if (!outcome[side] && outcome.count) bothSides++;
    outcome[side] = true;
    outcome.count++;
    outcomes.set(asset, outcome);
    if (!condition) {
      unknownMarket++;
      continue;
    }
    const market = markets.get(condition) ?? {count:0, title:'',cost:0n};
    market.count++;
    market.cost+=cost;
    market.title = firstTitle(market.title, title);
    markets.set(condition, market);
  }
  const count = costs.length;
  const peakHourCount = Math.max(...hours);
  const market = mostFrequent(markets), outcome = mostFrequent(outcomes);
  const divisor = BigInt(count) * scale;
  const notes = [
    'Each supplied fill counts once, even within one transaction. The sample may omit activity.',
    'Gross trade size excludes fees. These fills cannot establish holding times or opening inventory.',
    'Market and outcome counts use condition IDs and asset IDs. Both sides means buys and sells of the same asset.',
  ];
  if (count && total * 2n < divisor) notes.push('Mean trade size rounds to zero at 12 decimal places.');
  if (input > fills.length) notes.push((input - fills.length) + ' rows lacked a valid time, asset, side, size or price.');
  if (fills.length > count) notes.push((fills.length - count) + ' valid fills fell outside the time window.');
  if (unknownMarket) notes.push('Fills without a valid condition ID do not contribute to market counts.');
  if (peakHourCount && hours.filter(n => n === peakHourCount).length > 1)
    notes.push('Multiple UTC hours tied. The earliest hour is shown.');
  const profile = {
    startMs, endMs, input, excluded:input-count, count, buys, sells:count-buys,
    maker, taker, unknownRole:count-maker-taker,
    notionalUsd:count ? format(total,24) : null,
    medianUsd:count ? median(costs,24) : null,
    meanUsd:count ? format((total + divisor/2n) / divisor,12) : null,
    medianShares:count ? median(sizes,12) : null,
    peakUtcHour:count ? hours.indexOf(peakHourCount) : null, peakHourCount, hourlyUtc:hours,
    marketCount:markets.size, unknownMarket,
    topMarket:market ? {condition:market.id, title:markets.get(market.id).title, count:market.count} : null,
    outcomeCount:outcomes.size,
    topOutcome:outcome ? {asset:outcome.id, count:outcome.count} : null,
    bothSides, notes, activity:activityReport(included,markets,total),
  };
  return {profile, markets};
}

export function profileTrades(rows, window = {}) {
  checkWindow(window);
  const data = sample(rows);
  const start = window.startMs ?? (data.fills.length ? data.start : null);
  const end = window.endMs ?? (data.fills.length ? data.end : null);
  if (start !== null && end !== null && start > end)
    return summarize(data, window.startMs ?? null, window.endMs ?? null).profile;
  return summarize(data, start, end).profile;
}

export function compareTrades(leftRows, rightRows, window = {}) {
  checkWindow(window);
  const a = sample(leftRows), b = sample(rightRows);
  const startMs = Math.max(a.start, b.start, window.startMs ?? 0);
  const endMs = Math.min(a.end, b.end, window.endMs ?? Infinity);
  if (startMs > endMs) return null;
  const left = summarize(a, startMs, endMs), right = summarize(b, startMs, endMs);
  if (!left.profile.count || !right.profile.count) return null;
  const common = [];
  for (const [condition, first] of left.markets) {
    const second = right.markets.get(condition);
    if (second) common.push({
      condition, title:firstTitle(first.title, second.title), leftCount:first.count, rightCount:second.count,
    });
  }
  common.sort((a,b) => b.leftCount + b.rightCount - a.leftCount - a.rightCount ||
    (a.condition < b.condition ? -1 : 1));
  const notes = ['Both samples use the overlap of their observed fill dates. Coverage between fills is unknown.'];
  if (common.length > commonLimit)
    notes.push('Showing ' + commonLimit + ' of ' + common.length + ' shared markets by combined fill count.');
  return {
    startMs, endMs, left:left.profile, right:right.profile,
    commonMarketCount:common.length, commonMarkets:common.slice(0,commonLimit), notes,
  };
}
