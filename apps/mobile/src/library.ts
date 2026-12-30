import type { Wallet, Period } from './types';
import {emptyStudy,validateStudy,type Study} from './study.ts';
import {cents} from './insights/periods.mjs';
import {capture, identity, validEvidence, type Baseline} from './insights/evidence.ts';
import {emptySignals, syncSignals, validateSignals, type Signals} from './insights/signals.mjs';

export type Theme = 'system' | 'light' | 'dark';
export type Library = { saved: Wallet[]; recent: Wallet[]; theme: Theme; locked: boolean;
  signals: Signals; previous: Baseline[];study:Study };
export const blank: Library = { saved: [], recent: [], theme: 'system', locked: false, signals:emptySignals(), previous:[],study:emptyStudy };

export const key = identity;

// Session only. Keep the last two lookups intact for side-by-side research
// without expanding the saved data or retaining a previous refresh.
export function retainPair(pair:Wallet[],w:Wallet):Wallet[]{
  if(w.demo||w.site!=='polymarket')return pair;
  return [w,...pair.filter(item=>key(item)!==key(w))].slice(0,2);
}
export function forComparison(pair:Wallet[],w:Wallet):Wallet{
  return pair.find(item=>key(item)===key(w)&&item.asOf===w.asOf&&item.activity.length>=w.activity.length)??w;
}

export function snapshot(w: Wallet): Wallet {
  const {cursor, ...base} = w;
  const trimmed = cursor !== undefined || w.activity.length > 25;
  return {
    ...base, activity: w.activity.slice(0, 25),
    notes: trimmed ? [...new Set([...w.notes, 'Saved preview only. Refresh for more activity.'])] : w.notes,
  };
}

export function selectedSnapshot(lib: Library, current: Wallet) {
  const found=[...lib.saved,...lib.recent].find(w=>key(w)===key(current));
  return found && found.asOf>=current.asOf ? found : current;
}

export function remember(lib: Library, wallet: Wallet, shownSample?: Wallet): Library {
  const snap = snapshot(wallet);
  const same = (w: Wallet) => key(w) === key(wallet);
  const saved=lib.saved.map(w => same(w) ? snap : w);
  const recent=[snap, ...lib.recent.filter(w => !same(w))].slice(0, 8);
  const known=[...lib.saved,...lib.recent];
  // A sample can be advanced from Home before the first save.
  if (shownSample?.demo && wallet.demo && same(shownSample) && shownSample.asOf<wallet.asOf)
    known.push(shownSample);
  const previous=capture(lib.previous,known,snap,[...saved,...recent]);
  return {...lib,saved,recent,previous,signals:syncSignals(lib.signals,saved)};
}

export function toggle(lib: Library, wallet: Wallet): Library {
  const rest = lib.saved.filter(w => key(w) !== key(wallet));
  if (rest.length !== lib.saved.length) return {...lib, saved:rest,signals:syncSignals(lib.signals,rest),
    study:lib.study.target===key(wallet)?{...lib.study,target:null,checked:null}:lib.study,
    previous:lib.previous.filter(prev=>[...rest,...lib.recent].some(w=>key(w)===key(prev)))};
  if (rest.length >= 30) throw Error('Remove a saved wallet before adding another.');
  const saved=[snapshot(selectedSnapshot(lib,wallet)), ...rest];
  return {...lib,saved,signals:syncSignals(lib.signals,saved)};
}

export function desktopOrigin(input: string): string | null {
  // Only a machine and its tailnet, on the dedicated port. Do not forward pasted paths or tokens.
  const raw = input.trim();
  if (!/^https:\/\/[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.ts\.net:8443\/?$/i.test(raw)) return null;
  return raw.toLowerCase().replace(/\/$/, '') + '/';
}

export function movement(values?: number[]) {
  if (!values || values.length < 2 || !values.every(Number.isFinite)) return null;
  let peak = values[0], drop = 0;
  for (const v of values) {
    peak = Math.max(peak, v);
    drop = Math.max(drop, peak - v);
  }
  const delta = values[values.length - 1] - values[0];
  return Number.isFinite(drop) && Number.isFinite(delta) ? {drop,delta} : null;
}

function validWallet(w: Wallet) {
  const list = (a:unknown, n:number) => Array.isArray(a) && a.length <= n;
  const strings = (...items: unknown[]) => items.every(x => typeof x === 'string' && x.length <= 4096);
  return !!w && ['polymarket','hyperliquid','pumpfun'].includes(w.site) &&
    typeof w.demo === 'boolean' && strings(w.address,w.name,w.metric,w.unit) &&
    w.unit === (w.site === 'pumpfun' ? 'SOL' : 'USD') &&
    Number.isSafeInteger(w.asOf) && w.asOf > 0 && w.asOf <= 8640000000000000 &&
    (w.value === null || Number.isFinite(w.value)) && w.cursor === undefined &&
    !!w.series && typeof w.series === 'object' && !Array.isArray(w.series) &&
    Object.entries(w.series).every(([k,a]) => ['day','week','month','all'].includes(k) &&
      list(a,10000) && a.every(Number.isFinite)) &&
    validEvidence(w) &&
    (w.seriesTimes===undefined || (!!w.seriesTimes && typeof w.seriesTimes==='object' &&
      !Array.isArray(w.seriesTimes) && Object.entries(w.seriesTimes).every(([k,a])=>
        ['day','week','month','all'].includes(k) && list(a,10000) && a.length===w.series[k as Period]?.length &&
        a.every(t=>Number.isSafeInteger(t) && t>0 && t<=8640000000000000)))) &&
    (w.failedParts === undefined || (list(w.failedParts,16) && strings(...w.failedParts))) &&
    list(w.notes,64) && strings(...w.notes) &&
    list(w.stats,64) && w.stats.every(x=>x && strings(x.label,x.value)) &&
    list(w.activity,25) && w.activity.every(x=>x && strings(x.id,x.title,x.detail,x.amount,x.time) &&
      (x.ms===undefined || (Number.isSafeInteger(x.ms) && x.ms>0 && x.ms<=8640000000000000)) &&
      (x.replay===undefined || (x.replay && w.site==='polymarket' && !!x.ms &&
        (x.replay.condition===undefined || (typeof x.replay.condition==='string' && /^0x[0-9a-f]{64}$/i.test(x.replay.condition))) &&
        strings(x.replay.asset,x.replay.shares) && /^[1-9]\d{0,77}$/.test(x.replay.asset) &&
        ['buy','sell'].includes(x.replay.side) && /^\d{1,12}(\.\d{1,12})?$/.test(x.replay.shares) &&
        Number(x.replay.shares)>0 && (x.replay.price===undefined || strings(x.replay.price)))));
}
export function restore(raw: string | null): Library {
  if (raw === null) return blank;
  if (raw.length > 16000000) throw Error('Library too large');
  const state = JSON.parse(raw);
  const valid = (a:Wallet[],limit:number) => Array.isArray(a) && a.length <= limit &&
    a.every(validWallet) && new Set(a.map(key)).size === a.length;
  if (![1,2].includes(state?.version) || typeof state.locked !== 'boolean' ||
    !['light','dark','system'].includes(state.theme) ||
    !valid(state.saved,30) || !valid(state.recent,8)) throw Error('Invalid library');
  const {saved,recent,theme,locked}=state;
  if(state.version===1)return {...blank,saved,recent,theme,locked};
  const signals=validateSignals(state.signals,saved);
  const previous=state.previous;
  if(!Array.isArray(previous) || previous.length>38 || !previous.every((old:Baseline)=>{
    if(!old||!validWallet({...old,name:old.address,series:{},stats:[],notes:[],activity:[]}))return false;
    const now=[...saved,...recent].find(w=>key(w)===key(old));
    return now && now.asOf>old.asOf && now.metric===old.metric &&
      (old.comparedAt===undefined || (Number.isSafeInteger(old.comparedAt) &&
        old.comparedAt>old.asOf && old.comparedAt<=now.asOf));
  }) || new Set(previous.map(key)).size!==previous.length)throw Error('Invalid prior observations');
  const study=state.study===undefined?emptyStudy:validateStudy(state.study,saved);
  return {saved,recent,theme,locked,signals,previous,study};
}
export function encode(lib:Library) {
  const raw = JSON.stringify({...lib,version:2});
  restore(raw);
  return raw;
}

export function meetsThreshold(values: number[] | undefined, metric: 'move'|'drop', limit: number) {
  const m = movement(values);
  if (!m) return limit === 0;
  // Compare at the same cent resolution displayed on the watchlist.
  const n = metric === 'move' ? Math.abs(m.delta) : m.drop;
  return cents(n) >= cents(limit);
}

export function retainSnapshot(lib: Library, fresh: Wallet): Wallet | undefined {
  const old = [...lib.saved,...lib.recent].find(item=>key(item)===key(fresh));
  if (!old) return;
  const lostSeries = (Object.keys(old.series) as (keyof Wallet['series'])[])
    .some(k=>old.series[k]?.length && !fresh.series[k]?.length);
  const lostStat = old.stats.some(s=>s.value !== '—' &&
    !fresh.stats.some(next=>next.label===s.label && next.value !== '—'));
  const lostPart = fresh.failedParts?.some(part=>!old.failedParts?.includes(part));
  if (lostSeries || lostStat || (old.value !== null && fresh.value === null) || lostPart) return old;
}
