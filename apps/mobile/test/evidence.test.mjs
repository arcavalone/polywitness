import test from 'node:test';
import assert from 'node:assert/strict';
import {baseline, capture, checkReading, explain, identity, validEvidence} from '../src/insights/evidence.ts';

const old={demo:true,address:'sample-a',metric:'PnL',unit:'USD',asOf:1000,
 site:'polymarket',value:1.230001,exact:'1.230001',evidence:{realized:'1',unrealized:'0.230001',paid:'-1'}};
const next={...old,value:1.230002,exact:'1.230002',asOf:2000,
 evidence:{realized:'0.930000',unrealized:'0.300002',paid:'-5'},
 activity:[{ms:1000},{ms:1001},{ms:2000},{ms:2001},{}]};
test('equal endpoint errors do not disappear behind a balanced change',()=>{
  const shift=w=>({...w,evidence:{...w.evidence,realized:String(Number(w.evidence.realized)+1)}});
  assert.equal(explain(shift(old),shift(next)).remainder,0);
  assert.equal(explain(shift(old),shift(next)).mismatched,true);
  assert.equal(checkReading(shift(old)).gap,'-1.000000');
  assert.equal(checkReading(shift(next)).status,'mismatch');
  assert.equal(checkReading(next).status,'consistent');
  assert.equal(checkReading({...next,failedParts:['positions']}).status,'partial');
  assert.equal(checkReading({...next,evidence:{paid:'0.000001'}}).feeDebit,'-0.000001');
  assert.equal(checkReading({...next,evidence:{paid:'1'}}).gap,null);
});
test('the venue clock defines the attribution interval and an older update cannot re-date trades',()=>{
  const start=1780000000000;
  const before={...old,demo:false,asOf:start+3000,venueAsOf:start};
  const after={...next,demo:false,asOf:start+6000,venueAsOf:start+2000,
    activity:[0,1000,2000,4000].map(n=>({ms:start+n}))};
  const change=explain(before,after);
  assert.equal(change.clock,'venue');
  assert.deepEqual(change.events.map(e=>e.ms-start),[2000,1000]);
  assert.equal(baseline(before).venueAsOf,start);
  for(const venueAsOf of [start-1000,start]){
    const held=explain(before,{...after,venueAsOf});
    assert.equal(held.clock,'unordered');
    assert.equal(held.events.length,0);
  }
  assert.equal(explain({...before,venueAsOf:undefined},after).clock,'device');
  assert.equal(explain(before,{...after,venueAsOf:start+6001}),null);
});
test('explain only matching wallets and use (previous, latest] activities',()=>{
  const evidence=explain(old,next);
  assert.equal(evidence.delta,0.000001);
  assert.equal(evidence.remainder,0);
  assert.deepEqual(evidence.events.map(e=>e.ms),[2000,1001]);
  assert.equal(evidence.rows.find(x=>x.k==='paid').delta,4);
  for(const bad of [{demo:false},{site:'hyperliquid'},{address:'b'},{metric:'Another'},{unit:'SOL'},{asOf:999}])
    assert.equal(explain(old,{...next,...bad}),null);
});
test('missing facts are unknown, mismatches remain visible, fees never count twice',()=>{
  assert.equal(explain(old,{...next,evidence:{}}).remainder,null);
  assert.equal(explain(old,{...next,evidence:{...next.evidence,realized:'0'}}).remainder,0.93);
  assert.equal(validEvidence({...old,exact:'2'}),false);
  assert.equal(validEvidence({...old,evidence:{paid:'unknown'}}),false);
  assert.equal(validEvidence({...old,evidence:{paid:'0.5e-2'}}),true);
  const sol={...old,address:'Case',site:'pumpfun',unit:'SOL',value:1,exact:'1',evidence:{}};
  assert.equal(explain(sol,{...sol,asOf:2000,activity:[],value:1.000000001,exact:'1.000000001'}).delta,1e-9);
  assert.notEqual(identity(sol),identity({...sol,address:'case'}));
});
test('pagination does not roll the baseline and evictions drop old evidence',()=>{
  const prior=capture([], [old],next,[next]);
  assert.deepEqual(prior,[{...baseline(old),comparedAt:next.asOf}]);
  assert.deepEqual(capture(prior,[next],next,[next]),prior);
  assert.deepEqual(capture(prior,[],next,[]),[]);
});
test('successive refreshes update the end but keep the starting point for one hour',()=>{
  const day=86400000, original={...old,asOf:day};
  const a={...next,asOf:8*day}, b={...next,asOf:8*day+10_000};
  const c={...a,asOf:a.asOf+3599999}, d={...a,asOf:a.asOf+3600000};
  let history=capture([],[original],a,[a]);
  for(const [prev,fresh] of [[a,b],[b,c]]) {
    history=capture(history,[prev],fresh,[fresh]);
    assert.equal(history[0].asOf,original.asOf);
    assert.equal(history[0].comparedAt,a.asOf);
  }
  assert.equal(capture(history,[c],d,[d])[0].asOf,c.asOf);
});
