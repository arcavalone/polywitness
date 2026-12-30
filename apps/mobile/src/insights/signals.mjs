// No timers or I/O. Call syncSignals with the complete saved list at commit time.
import {cents, covered} from './periods.mjs';
const GROUPS = 20, RULES = 40, WALLETS = 30, HISTORY = 100;
const maxChars = 3_000_000;
const time = n => Number.isSafeInteger(n) && n > 0 && n <= 8640000000000000;
const text = (s, limit) => typeof s === 'string' && s.length > 0 && s.length <= limit &&
  s.trim() === s && !/[\u0000-\u001f\u007f-\u009f\u2028-\u202e\u2066-\u2069]/.test(s);
const list = (a, limit) => Array.isArray(a) && a.length <= limit && Object.keys(a).length === a.length;
const fields = (obj, names) => obj && typeof obj === 'object' && !Array.isArray(obj) &&
  Object.getPrototypeOf(obj) === Object.prototype &&
  Object.keys(obj).length === names.length && names.every(k => Object.hasOwn(obj, k));
const money = n => Number.isFinite(n) && n >= 0 && Number.isSafeInteger(Math.round(n * 100)) && cents(n) === n;
const demo = key => key.startsWith('demo:');
const pnl = key => !key.includes(':pumpfun:');

function requireValid(ok, message = 'Invalid wallet groups or alerts.') {
  if (!ok) throw Error(message);
}

// Match library.key exactly, including case-sensitive Solana addresses.
function walletKey(w) {
  requireValid(typeof w?.demo === 'boolean' && ['polymarket','hyperliquid','pumpfun'].includes(w.site) &&
    text(w.address, 128) && !w.address.includes(':'));
  const address = w.site === 'pumpfun' ? w.address : w.address.toLowerCase();
  return [w.demo ? 'demo' : 'public', w.site, address].join(':');
}

function validKey(key) {
  if (typeof key !== 'string' || key.length > 160) return false;
  const [mode, site, address] = key.split(':');
  return walletKey({demo: mode === 'demo', site, address}) === key;
}

function wallets(saved) {
  requireValid(list(saved, WALLETS));
  const index = new Map(saved.map(w => [walletKey(w), w]));
  requireValid(index.size === saved.length);
  return index;
}

function byId(rows, id) {
  const item = rows.find(row => row.id === id);
  requireValid(item, 'This item is no longer available.');
  return item;
}

function targets(rule, groups) {
  return rule.walletKey !== undefined ? [rule.walletKey] : byId(groups, rule.groupId).members.filter(pnl);
}

function checkCondition(rule) {
  requireValid(['gain','loss','drop'].includes(rule.metric) && ['week','month','all'].includes(rule.period),
    'Choose a metric and period.');
  requireValid(money(rule.threshold) && rule.threshold > 0 && rule.threshold <= 1e12,
    'Enter a positive USD threshold up to 1 trillion with at most two decimals.');
}

const sameCondition = (a, b) => a.metric === b.metric && a.period === b.period && a.threshold === b.threshold;
const sameRule = (a, b) => sameCondition(a, b) && a.walletKey === b.walletKey && a.groupId === b.groupId;

export function emptySignals() {
  return {version:1, nextId:1, groups:[], rules:[], history:[]};
}

export function validateSignals(state, saved) {
  requireValid(fields(state, ['version','nextId','groups','rules','history']));
  const {version, nextId, groups, rules, history} = state;
  requireValid(version === 1 && Number.isSafeInteger(nextId) && nextId > 0 &&
    list(groups, GROUPS) && list(rules, RULES) && list(history, HISTORY));

  const index = saved === undefined ? null : wallets(saved);
  const ids = new Set(), names = new Set();
  function addId(id) {
    requireValid(Number.isSafeInteger(id) && id > 0 && id < nextId && !ids.has(id));
    ids.add(id);
  }
  function checkKey(key) {
    requireValid(validKey(key) && (!index || index.has(key)));
  }

  for (const group of groups) {
    requireValid(fields(group, ['id','name','members']));
    const {id, name, members} = group;
    addId(id);
    requireValid(text(name, 40) && !names.has(name.toLowerCase()));
    names.add(name.toLowerCase());
    requireValid(list(members, WALLETS) && new Set(members).size === members.length);
    for (const key of members) {
      checkKey(key);
      requireValid(demo(key) === demo(members[0]));
    }
  }

  const seen = [];
  for (const rule of rules) {
    const direct = rule?.walletKey !== undefined;
    requireValid(fields(rule, ['id','enabled','demo','observations','metric','period','threshold',
      direct ? 'walletKey' : 'groupId']));
    addId(rule.id);
    checkCondition(rule);
    requireValid(typeof rule.enabled === 'boolean' && typeof rule.demo === 'boolean' &&
      !seen.some(r => sameRule(r, rule)));
    if (direct) {
      checkKey(rule.walletKey);
      requireValid(pnl(rule.walletKey) && demo(rule.walletKey) === rule.demo);
    } else {
      const group = byId(groups, rule.groupId);
      requireValid(group.id < rule.id && group.members.every(k => demo(k) === rule.demo) &&
        !seen.some(r => r.groupId === rule.groupId && r.demo !== rule.demo));
    }
    seen.push(rule);
    const keys = new Set(targets(rule, groups));
    requireValid(list(rule.observations, rule.enabled ? keys.size : 0));
    for (const obs of rule.observations) {
      requireValid(fields(obs, ['walletKey','asOf','lastPoint','value','source']) && keys.delete(obs.walletKey) &&
        time(obs.asOf) && time(obs.lastPoint) && obs.lastPoint <= obs.asOf &&
        money(obs.value) && text(obs.source, 128));
    }
  }

  let lastId = nextId;
  for (const alert of history) {
    requireValid(fields(alert, ['id','ruleId','walletKey','metric','period','threshold','asOf','value',
      'previousAsOf','previousValue','read']));
    addId(alert.id);
    const rule = byId(rules, alert.ruleId);
    requireValid(rule.id < alert.id && alert.id < lastId && sameCondition(alert, rule) &&
      targets(rule, groups).includes(alert.walletKey) && typeof alert.read === 'boolean' &&
      time(alert.asOf) && time(alert.previousAsOf) && alert.previousAsOf < alert.asOf &&
      money(alert.value) && money(alert.previousValue) &&
      alert.value >= alert.threshold && alert.previousValue < alert.threshold);
    lastId = alert.id;
  }
  return state;
}

export function restoreSignals(raw, saved) {
  if (raw === null) return emptySignals();
  requireValid(typeof raw === 'string' && raw.length <= maxChars);
  return validateSignals(JSON.parse(raw), saved);
}

export function encodeSignals(state, saved) {
  const raw = JSON.stringify(validateSignals(state, saved));
  requireValid(raw.length <= maxChars);
  return raw;
}

function groupName(groups, input, except) {
  const name = typeof input === 'string' && input.trim();
  requireValid(text(name, 40), 'Use 1 to 40 characters for the group name.');
  requireValid(!groups.some(g => g.id !== except && g.name.toLowerCase() === name.toLowerCase()),
    'A group already has that name.');
  return name;
}

export function createGroup(state, input) {
  requireValid(state.groups.length < GROUPS, 'Remove a group before adding another.');
  const group = {id:state.nextId, name:groupName(state.groups, input), members:[]};
  return validateSignals({...state, nextId:state.nextId + 1, groups:[...state.groups, group]});
}

export function renameGroup(state, id, input) {
  byId(state.groups, id);
  const name = groupName(state.groups, input, id);
  return {...state, groups:state.groups.map(g => g.id === id ? {...g, name} : g)};
}

// Prune receipts together with their targets so a removed wallet leaves no trace.
function prune(state, groups, rules) {
  const active = new Map(rules.map(r => [r.id, new Set(targets(r, groups))]));
  const history = state.history.filter(a => active.get(a.ruleId)?.has(a.walletKey));
  const retained = rules.map(r => ({...r, observations:r.observations.filter(o => active.get(r.id).has(o.walletKey))}));
  return {...state, groups, rules:retained, history};
}

export function removeGroup(state, id) {
  byId(state.groups, id);
  return prune(state, state.groups.filter(g => g.id !== id), state.rules.filter(r => r.groupId !== id));
}

export function removeRule(state, id) {
  byId(state.rules, id);
  return prune(state, state.groups, state.rules.filter(r => r.id !== id));
}

// Compute each period once per wallet per operation. Directional metrics are
// positive magnitudes. A recovery leaves the period's largest drop intact.
function reader(index) {
  const cache = new Map();
  return (rule, key) => {
    const w = index.get(key);
    if (!w || !pnl(key) || w.unit !== 'USD' || !text(w.metric, 128) || !time(w.asOf) ||
        !Number.isFinite(w.value) || (w.failedParts !== undefined && !list(w.failedParts, 0))) return;
    const cacheKey = key + ':' + rule.period;
    if (!cache.has(cacheKey)) cache.set(cacheKey, movement(w, rule.period));
    const values = cache.get(cacheKey);
    if (!values) return;
    const value = values[rule.metric];
    if (money(value)) return {walletKey:key, asOf:w.asOf, lastPoint:values.lastPoint, value, source:w.metric};
  };
}

function movement(w, period) {
  const points = w.series?.[period];
  if (!Array.isArray(points) || points.length < 2 || points.length > 10000) return;
  // A public series without aligned dates can include an artificial initial
  // zero. Never treat that as an observed change or use it to reset a rule.
  let lastPoint = w.asOf;
  if (!w.demo) {
    if (!covered(w, period, points.length)) return;
    lastPoint = w.seriesTimes[period].at(-1);
  }
  let peak = points[0], drop = 0;
  for (const point of points) {
    if (!Number.isFinite(point)) return;
    peak = Math.max(peak, point);
    drop = Math.max(drop, peak - point);
  }
  const delta = points[points.length - 1] - points[0];
  if (!Number.isFinite(delta) || !Number.isFinite(drop)) return;
  return {lastPoint, gain:cents(Math.max(0, delta)), loss:cents(Math.max(0, -delta)), drop:cents(drop)};
}

function seed(rule, keys, read) {
  const observations = keys.map(key => read(rule, key)).filter(Boolean);
  return {...rule, observations:[...rule.observations, ...observations]};
}

export function toggleMember(state, id, key, saved) {
  const group = byId(state.groups, id);
  const index = wallets(saved);
  requireValid(index.has(key), 'Save this wallet first.');
  const adding = !group.members.includes(key);
  // An empty group may still have rules, which must stay in their original mode.
  requireValid(group.members.every(k => demo(k) === demo(key)) &&
    state.rules.every(r => r.groupId !== id || r.demo === demo(key)),
    'Keep samples and public wallets in separate groups.');
  const members = adding ? [...group.members, key] : group.members.filter(k => k !== key);
  const groups = state.groups.map(g => g.id === id ? {...g, members} : g);
  if (!adding) return prune(state, groups, state.rules);
  const read = reader(index);
  const rules = state.rules.map(r => r.enabled && r.groupId === id ? seed(r, [key], read) : r);
  return validateSignals({...state, groups, rules}, saved);
}

export function addRule(state, input, saved) {
  requireValid(state.rules.length < RULES, 'Remove an alert rule before adding another.');
  const direct = input?.walletKey !== undefined;
  requireValid(fields(input, ['metric','period','threshold', direct ? 'walletKey' : 'groupId']),
    'Choose one wallet or group.');
  checkCondition(input);
  requireValid(!state.rules.some(r => sameRule(r, input)), 'That alert rule already exists.');
  const index = wallets(saved);
  const keys = targets(input, state.groups);
  requireValid(keys.length > 0 && keys.every(k => index.get(k)?.unit === 'USD' && pnl(k)),
    'Choose a saved Polymarket or Hyperliquid wallet, or a group containing one.');
  const rule = seed({...input, id:state.nextId, enabled:true, demo:demo(keys[0]), observations:[]},
    keys, reader(index));
  return validateSignals({...state, nextId:state.nextId + 1, rules:[...state.rules, rule]}, saved);
}

export function setRuleEnabled(state, id, enabled, saved) {
  const old = byId(state.rules, id);
  requireValid(typeof enabled === 'boolean');
  if (old.enabled === enabled) return state;
  const reset = {...old, enabled, observations:[]};
  const rule = enabled ? seed(reset, targets(reset, state.groups), reader(wallets(saved))) : reset;
  return validateSignals({...state, rules:state.rules.map(r => r.id === id ? rule : r)}, saved);
}

function match(rule, {walletKey, value, asOf}) {
  const {id, metric, period, threshold} = rule;
  return {ruleId:id, walletKey, metric, period, threshold, value, asOf};
}

export function checkNow(state, saved) {
  return inspectRules(state, saved).matches;
}

// A missing observation is different from a checked amount below the threshold.
// Report both from the same read pass without changing the stored baseline.
export function inspectRules(state, saved) {
  const read = reader(wallets(saved));
  const matches = [];
  const coverage = new Map();
  for (const rule of state.rules) {
    if (!rule.enabled) continue;
    const status = {checked:0, missing:[], conflicts:[]};
    coverage.set(rule.id, status);
    for (const key of targets(rule, state.groups)) {
      const now = read(rule, key);
      if (!now) {
        status.missing.push(key);
        continue;
      }
      const prev = rule.observations.find(o => o.walletKey === key);
      if (prev && (now.asOf < prev.asOf || now.lastPoint < prev.lastPoint || now.source !== prev.source ||
          (now.lastPoint === prev.lastPoint && now.value !== prev.value) ||
          (now.asOf === prev.asOf && (now.value !== prev.value || now.lastPoint !== prev.lastPoint)))) {
        status.conflicts.push(key);
        continue;
      }
      status.checked++;
      if (now.value >= rule.threshold) matches.push(match(rule, now));
    }
  }
  return {matches, coverage};
}

export function syncSignals(state, saved) {
  const index = wallets(saved);
  const groups = state.groups.map(g => ({...g, members:g.members.filter(k => index.has(k))}));
  const kept = prune(state, groups, state.rules.filter(r => r.groupId !== undefined || index.has(r.walletKey)));
  const read = reader(index);
  let nextId = kept.nextId;
  const hits = [];
  const rules = kept.rules.map(rule => {
    if (!rule.enabled) return rule;
    const observations = [];
    for (const key of targets(rule, groups)) {
      const prev = rule.observations.find(o => o.walletKey === key);
      const now = read(rule, key);
      if (!now || (prev && (now.asOf <= prev.asOf || now.lastPoint <= prev.lastPoint || now.source !== prev.source))) {
        if (prev) observations.push(prev);
        continue;
      }
      // Only a newer, valid below-to-at/above transition fires. A valid
      // observation strictly below the threshold implicitly arms the next hit.
      if (prev && prev.value < rule.threshold && now.value >= rule.threshold) {
        hits.push({...match(rule, now), id:nextId++, read:false,
          previousAsOf:prev.asOf, previousValue:prev.value});
      }
      observations.push(now);
    }
    return {...rule, observations};
  });
  const history = [...hits.reverse(), ...kept.history].slice(0, HISTORY);
  return validateSignals({...kept, nextId, rules, history}, saved);
}

export function markRead(state, id) {
  if (id !== undefined) byId(state.history, id);
  return {...state, history:state.history.map(a => id === undefined || a.id === id ? {...a, read:true} : a)};
}

export function dismissAlert(state, id) {
  byId(state.history, id);
  return {...state, history:state.history.filter(a => a.id !== id)};
}
