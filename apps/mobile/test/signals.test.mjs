import {test} from 'node:test';
import assert from 'node:assert/strict';
import {key} from '../src/library.ts';
import {
  emptySignals, validateSignals, encodeSignals, restoreSignals,
  createGroup, renameGroup, removeGroup, toggleMember,
  addRule, setRuleEnabled, removeRule, syncSignals, checkNow, inspectRules, markRead, dismissAlert,
} from '../src/insights/signals.mjs';

const wallet = {
  site:'polymarket', address:'Sample A', name:'Cedar', demo:true, asOf:10, metric:'PnL',
  unit:'USD', value:4, series:{week:[1,4]}, stats:[], activity:[], notes:[],
};
const second = {...wallet, site:'hyperliquid'};
const live = {...wallet, demo:false};
const sol = {...wallet, site:'pumpfun', unit:'SOL', series:{}};
const condition = {period:'week', metric:'gain', threshold:5};
const direct = {...condition, walletKey:key(wallet)};
const rule = (w = wallet) => addRule(emptySignals(), direct, [w]);
const change = (asOf, delta, base = wallet) => ({...base, asOf, value:delta, series:{week:[0,delta]}});
const group = (saved = [wallet]) => saved.reduce((s,w) => toggleMember(s, 1, key(w), saved),
  createGroup(emptySignals(), '  Watch  '));

test('a missing reading differs from a checked loss or gain, even after a valid baseline', () => {
  const saved = [wallet, second, sol];
  const initial = addRule(group(saved), {...condition,groupId:1}, saved);
  const id = initial.rules[0].id;
  const inspect = rows => inspectRules(initial,rows).coverage.get(id);
  assert.deepEqual(inspect(saved),{checked:2,missing:[],conflicts:[]});
  const partial = [{...wallet,failedParts:['pnl']},change(11,8,second),sol];
  const copy = JSON.stringify(initial);
  const result = inspectRules(initial,partial);
  assert.deepEqual(result.coverage.get(id),{checked:1,missing:[key(wallet)],conflicts:[]});
  assert.deepEqual(result.matches.map(m=>m.walletKey),[key(second)]);
  assert.equal(JSON.stringify(initial),copy);
  const paused = setRuleEnabled(initial,id,false,saved);
  assert.equal(inspectRules(paused,saved).coverage.size,0);
  const empty = syncSignals(initial,[sol]);
  assert.deepEqual(inspectRules(empty,[sol]).coverage.get(id),{checked:0,missing:[],conflicts:[]});
});

test('same-time revisions, including changes below threshold, cannot look like checked readings', () => {
  const day=86400000;
  const times=Array.from({length:8},(_,i)=>(i+1)*day);
  const initial={...live,asOf:8*day,series:{week:[0,1,1,2,2,2,2,3]},seriesTimes:{week:times}};
  const saved=addRule(emptySignals(),{...condition,walletKey:key(live)},[initial]);
  const id=saved.rules[0].id;
  const updated={...initial,asOf:initial.asOf+15000};
  for(const delta of [2,8]) {
    const revised={...updated,series:{week:[0,1,1,2,2,2,2,delta]}};
    const {coverage,matches}=inspectRules(saved,[revised]);
    assert.deepEqual(coverage.get(id),{checked:0,missing:[],conflicts:[key(live)]});
    assert.deepEqual(matches,[]);
    assert.deepEqual(syncSignals(saved,[revised]),saved);
  }
  const gap={...updated,seriesTimes:{week:times.filter((_,i)=>i!==3)},series:{week:[0,1,1,2,2,2,3]}};
  assert.deepEqual(inspectRules(saved,[gap]).coverage.get(id),{checked:0,missing:[key(live)],conflicts:[]});
  assert.deepEqual(inspectRules(saved,[updated]).coverage.get(id),{checked:1,missing:[],conflicts:[]});
});

test('group names are trimmed, bounded, unique and independent of stable IDs', () => {
  const state = group();
  assert.deepEqual(state.groups, [{id:1, name:'Watch', members:[key(wallet)]}]);
  for (const bad of ['  ', 'a\nb', 'a'.repeat(41), ' watch ', 'WATCH', null])
    assert.throws(() => createGroup(state, bad));
  const next = renameGroup(createGroup(state, 'Another'), 1, ' New ');
  assert.equal(next.groups[0].name, 'New');
  assert.equal(state.groups[0].name, 'Watch');
  assert.throws(() => renameGroup(next, 1, 'another'));
  assert.throws(() => renameGroup(next, 7, 'Unknown'));
  assert.deepEqual(removeGroup(next, 1).groups, [{id:2, name:'Another', members:[]}]);
  let full = state;
  for (let i = 1; i < 20; i++) full = createGroup(full, String(i));
  assert.throws(() => createGroup(full, 'overflow'));
});

test('key matches the saved library across venues, case and mode, without sharing a baseline', () => {
  const lower = {...sol, address:sol.address.toLowerCase()};
  const saved = [wallet, second, sol, lower];
  const state = group(saved);
  assert.deepEqual(state.groups[0].members, saved.map(key));
  assert.throws(() => toggleMember(state, 1, key(live), [...saved, live]), /separate/);
  assert.throws(() => toggleMember(state, 1, key(live), saved), /Save/);
  assert.throws(() => validateSignals(state, [...saved, {...wallet, address:'SAMPLE A'}]));
  assert.throws(() => addRule(state, {...condition, walletKey:key(sol)}, saved));
  assert.throws(() => addRule(group([sol]), {...condition, groupId:1}, [sol]));
  const mixed = addRule(state, {...condition, groupId:1}, saved);
  assert.equal(mixed.rules[0].observations.length, 2);
  const fresh = [wallet, change(11, 5, second), change(12, 9, sol), lower, change(13, 6, live)];
  assert.deepEqual(checkNow(mixed, fresh).map(m => m.walletKey), [key(second)]);
  assert.deepEqual(syncSignals(mixed, fresh).history.map(a => a.walletKey), [key(second)]);
});

test('a check shows existing matches without creating receipts or advancing the baseline', () => {
  const sample = change(10, 5);
  const initial = rule(sample);
  const match = {...direct, ruleId:1, asOf:10, value:5};
  assert.deepEqual(checkNow(initial, [sample]), [match]);
  assert.deepEqual(syncSignals(initial, [sample]), initial);
  assert.deepEqual(syncSignals(initial, [change(12, 6)]).history, []);
  const s = rule();
  assert.deepEqual(checkNow(s, [change(11, 5)]), [{...match, asOf:11}]);
  assert.deepEqual(s, rule());
  const firstValid = syncSignals(rule({...wallet, series:{}}), [sample]);
  assert.deepEqual(firstValid.history, []);
  assert.deepEqual(checkNow(firstValid, [sample]), [match]);
});

test('exact threshold, repeated hits, clear, rearm and dismiss are independent', () => {
  const hit = syncSignals(rule(), [change(11, 5)]);
  assert.deepEqual(hit.history, [{...direct, ruleId:1, value:5, asOf:11, id:2,
    previousAsOf:10, previousValue:3, read:false}]);
  let again;
  assert.doesNotThrow(()=>{again = syncSignals(restoreSignals(encodeSignals(hit)), [change(12, 6)]);});
  assert.deepEqual(again.history, hit.history);
  const below = syncSignals(again, [change(13, 4.99)]);
  const twice = syncSignals(below, [change(14, 8)]);
  assert.deepEqual(twice.history.map(a => [a.previousAsOf,a.previousValue,a.asOf,a.value]),
    [[13,4.99,14,8], [10,3,11,5]]);
  assert.deepEqual(markRead(twice, 2).history.map(a => a.read), [false, true]);
  assert.ok(markRead(twice).history.every(a => a.read));
  assert.ok(twice.history.every(a => !a.read));
  assert.deepEqual(syncSignals(dismissAlert(twice, 3), [change(15, 10)]).history, hit.history);
  assert.throws(() => dismissAlert(twice, 9));
});

test('displayed cents and chronological peak drops apply to the selected period only', () => {
  const w = {...wallet, series:{all:[0.1,0.3], month:[2,-3], week:[-25,4,-1,18]}};
  let s = emptySignals();
  for (const [metric, period, threshold] of [
    ['gain','all',0.2], ['loss','month',5], ['drop','week',5],
    ['loss','all',0.01], ['gain','month',0.01], ['drop','week',5.01],
  ]) s = addRule(s, {metric,period,threshold,walletKey:key(w)}, [w]);
  assert.deepEqual(checkNow(s, [w]).map(m => [m.metric, m.value]),
    [['gain',0.2],['loss',5],['drop',5]]);
});

test('partial, stale, conflicting and unsupported samples cannot trigger or rearm', () => {
  const below = rule(), over = syncSignals(below, [change(11, 7)]);
  for (const [s, delta] of [[below, 8], [over, 1]]) {
    const fresh = change(13, delta);
    for (const invalid of [
      {asOf:9}, {asOf:10}, {asOf:NaN}, {value:null}, {value:Infinity}, {failedParts:['Activity']},
      {unit:'SOL'}, {metric:'Different'}, {series:{}}, {series:{week:[1]}},
      {series:{week:[NaN,3]}}, {series:{week:[-Number.MAX_VALUE,Number.MAX_VALUE]}},
      {series:{week:Array(10001).fill(0)}},
    ]) {
      const saved = [{...fresh, ...invalid}];
      assert.deepEqual(syncSignals(s, saved), s);
      assert.deepEqual(checkNow(s, saved), []);
    }
  }
  assert.deepEqual(syncSignals(over, [change(11, 0)]), over);
  assert.deepEqual(syncSignals(over, [change(14, 7)]).history, over.history);
});

test('pause ignores crossings and resuming seeds from the current complete snapshot', () => {
  const paused = setRuleEnabled(rule(), 1, false, [wallet]);
  const fresh = [change(11, 7)];
  assert.doesNotThrow(()=>syncSignals(paused, fresh));
  assert.deepEqual(syncSignals(paused, fresh), paused);
  assert.deepEqual(checkNow(paused, fresh), []);
  const resumed = setRuleEnabled(paused, 1, true, fresh);
  assert.deepEqual(syncSignals(resumed, [change(12, 8)]).history, []);
  assert.equal(checkNow(resumed, fresh).length, 1);
  const stillEnabled = setRuleEnabled(rule(), 1, true, fresh);
  assert.equal(syncSignals(stillEnabled, fresh).history.length, 1);
});

test('public alerts require aligned observed points, even after accepting a partial refresh', () => {
  const input = {...condition, walletKey:key(live)};
  const day = 86400000;
  const dated = (read, delta, dates) => ({...change(read*day, delta, live),
    series:{week:[0,0,0,0,0,0,0,delta]}, seriesTimes:{week:dates?.map(x=>x*day)}});
  const ending = end => Array.from({length:8},(_,i)=>end-7+i);
  const initial = addRule(emptySignals(), input, [live]);
  const first = dated(11, 8, ending(10));
  assert.deepEqual(initial.rules[0].observations, []);
  assert.deepEqual(checkNow(initial, [change(12, 8, live)]), []);
  const baseline = syncSignals(initial, [first]);
  assert.deepEqual(baseline.history, []);
  assert.equal(checkNow(baseline, [first]).length, 1);
  const ready = syncSignals(baseline, [dated(12, 4, ending(11))]);
  for (const [state, delta] of [[baseline, 1], [ready, 9]]) {
    for (const dates of [undefined, [], [5], [1,2,3], [1,9], [0,12], [1,NaN], [12,12], [12,1], [1,21],
      ending(17), ending(21), [0,...ending(19).slice(1)], [NaN,...ending(19).slice(1)],
      [11,...ending(19).slice(1)], [13,...ending(19).slice(1)], ending(19).reverse()]) {
      const saved = [dated(20, delta, dates)];
      assert.deepEqual(syncSignals(state, saved), state);
      assert.deepEqual(checkNow(state, saved), []);
    }
    const partial = [{...dated(20, delta, ending(19)), failedParts:['Partial refresh']}];
    assert.deepEqual(syncSignals(state, partial), state);
    assert.deepEqual(checkNow(state, partial), []);
  }
  const hit = syncSignals(ready, [dated(21, 5, ending(20))]);
  assert.deepEqual(hit.history.map(a => [a.previousAsOf,a.asOf,a.value]), [[12*day,21*day,5]]);
});

test('missing boundary or repeated last timestamp cannot create or rearm an alert', () => {
  const day=86400000, input={...condition,walletKey:key(live)};
  function point(dayNumber,delta,gap=false,offset=1) {
    const times=Array.from({length:8},(_,i)=>(dayNumber-7+i)*day);
    if(gap)times[0]-=day;
    return {...live,asOf:dayNumber*day+offset,seriesTimes:{week:times},
      series:{week:[-delta,0,0,0,0,0,0,0]}};
  }
  const initial = addRule(emptySignals(),input,[point(10,200,true)]);
  assert.equal(initial.rules[0].observations.length,0);
  const armed=syncSignals(initial,[point(10,0)]);
  const hit=syncSignals(armed,[point(11,200)]);
  assert.equal(hit.history.length,1);
  for(const [state,end,delta] of [[armed,10,200],[hit,11,0]]) {
    for(const w of [point(end,delta,false,2),point(end+1,delta,true),
      {...point(end+1,delta),seriesTimes:{week:[(end-6)*day,(end+1)*day]},series:{week:[0,delta]}}]) {
      assert.deepEqual(syncSignals(state,[w]),state);
      assert.deepEqual(checkNow(state,[w]),[]);
    }
  }
  assert.equal(syncSignals(hit,[point(12,200)]).history.length,1);
});

test('a partial day cannot hide a missing UTC boundary and falsely rearm a drop',()=>{
  const day=86400000;
  for(const period of ['week','month','all']){
    const days=period==='month'?30:7;
    const midnights=Array.from({length:days+1},(_,i)=>Date.UTC(2026,4,1)+i*day);
    const at=(minute,peak=200,gap=false)=>{
      const now=midnights.at(-1)+minute*60000;
      const times=[...midnights.slice(0,-1),...(gap?[]:[midnights.at(-1)]),now];
      return {...live,asOf:now,seriesTimes:{[period]:times},
        series:{[period]:times.map(t=>t===midnights.at(-1)?peak:0)}};
    };
    const spec={metric:'drop',period,threshold:100,walletKey:key(live)};
    let state=addRule(emptySignals(),spec,[at(1,0)]);
    state=syncSignals(state,[at(15)]);
    assert.equal(state.history.length,1);
    assert.deepEqual(syncSignals(state,[at(20,0,true)]),state);
    assert.equal(syncSignals(syncSignals(state,[at(20,0,true)]),[at(25)]).history.length,1);
    assert.equal(addRule(emptySignals(),spec,[at(20,0,true)]).rules[0].observations.length,0);
  }
});

test('a displayed half cent counts toward gain, loss and drop rules',()=>{
  for(const [delta,threshold] of [[1.005,1.01],[9.995,10],[10.075,10.08]]) {
    for(const metric of ['gain','loss','drop']) {
      const state=addRule(emptySignals(),{...direct,metric,threshold},[change(10,0)]);
      const next=syncSignals(state,[change(11,metric==='gain'?delta:-delta)]);
      assert.equal(next.history.length,1);
      assert.equal(next.history[0].value,threshold);
    }
  }
});

test('membership changes seed only new members and removals prune all dependent records', () => {
  const saved = [change(11, 7), change(11, 7, second)];
  const start = addRule(group(), {...condition,groupId:1}, [wallet]);
  const two = toggleMember(start, 1, key(second), saved);
  const hit = syncSignals(two, saved);
  assert.deepEqual(hit.history.map(a => a.walletKey), [key(wallet)]);
  const one = toggleMember(hit, 1, key(wallet), saved);
  assert.equal(one.history.length, 0);
  assert.deepEqual(one.rules[0].observations.map(o => o.walletKey), [key(second)]);
  const empty = syncSignals(one, []);
  assert.deepEqual(empty.groups[0].members, []);
  assert.deepEqual(empty.rules[0].observations, []);
  assert.throws(() => toggleMember(empty, 1, key(live), [live]), /separate/);
  const removed = removeGroup(hit, 1);
  assert.deepEqual([removed.rules,removed.history,removed.groups], [[],[],[]]);
  const single = syncSignals(rule(), saved);
  assert.deepEqual(syncSignals(single, []), removeRule(single, 1));
  assert.deepEqual(removeRule(single, 1).history, []);
});

test('reject invalid targets, duplicate rules and invalid USD amounts', () => {
  const s = rule();
  for (const threshold of [0,-1,0.001,1e12 + 1,NaN,Infinity,'2'])
    assert.throws(() => addRule(s, {...direct,threshold}, [wallet]));
  for (const input of [direct, {...direct,period:'day'}, {...direct,metric:'move'},
      {...direct,groupId:1}, {...condition,groupId:5}, condition, {...direct,walletKey:key(second)}])
    assert.throws(() => addRule(s, input, [wallet]));
  let full = emptySignals();
  for (let threshold = 1; threshold <= 40; threshold++)
    full = addRule(full, {...direct,threshold}, [wallet]);
  assert.throws(() => addRule(full, {...direct,threshold:41}, [wallet]));
});

test('history is capped, newest dispatch first, and round trips with saved references', () => {
  let s = rule();
  for (let i = 11; i <= 215; i++) s = syncSignals(s, [change(i, i % 2 ? 5 : 4)]);
  assert.equal(s.history.length, 100);
  assert.equal(s.history[0].asOf, 215);
  assert.equal(s.history.at(-1).asOf, 17);
  assert.deepEqual(restoreSignals(encodeSignals(s, [wallet]), [wallet]), s);
  assert.throws(() => validateSignals(s, [second]));
});

test('reject malformed, conflicting, dangling or oversized persisted state', () => {
  assert.deepEqual(restoreSignals(null), emptySignals());
  for (const raw of ['', 'null', '{', '[]', ' '.repeat(3_000_001)]) assert.throws(() => restoreSignals(raw));
  const s = syncSignals(addRule(group(), {groupId:1,...condition}, [wallet]), [change(11, 6)]);
  for (const corrupt of [
    a => a.version = 2, a => a.nextId = 3, a => a.unknown = true,
    a => a.groups[0].members.push(key(wallet)), a => a.groups[0].members.push(key(live)),
    a => a.groups[0].members[0] = 'wrong', a => a.groups[0].name = ' ',
    a => a.rules[0].groupId = 99, a => a.rules[0].walletKey = key(wallet),
    a => a.rules[0].enabled = 'true', a => a.rules[0].observations[0].walletKey = key(second),
    a => a.rules[0].observations[0].value = null, a => a.rules[0].observations[0].asOf = -1,
    a => a.history[0].read = 1, a => a.history[0].previousAsOf = 11,
    a => a.history[0].previousValue = 5, a => a.history[0].threshold = 4,
    a => a.history[0].walletKey = key(second), a => a.history[0].id = 1,
  ]) {
    const copy = structuredClone(s);
    corrupt(copy);
    assert.throws(() => validateSignals(copy));
    assert.throws(() => restoreSignals(JSON.stringify(copy)));
    assert.throws(() => encodeSignals(copy));
  }
});
