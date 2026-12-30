import {test} from 'node:test';
import {selectedSnapshot,retainPair,forComparison} from '../src/library.ts';
import {sampleBaseline} from '../src/insights/evidence.ts';
import assert from 'node:assert/strict';
import {blank, restore, encode, toggle, key, remember, desktopOrigin, movement, meetsThreshold, retainSnapshot} from '../src/library.ts';
const w={site:'polymarket',address:'Sample A',name:'Cedar',demo:true,asOf:1,metric:'PnL',unit:'USD',value:2,series:{week:[2,4,1,2]},stats:[],activity:[],notes:[]};
test('two loaded histories survive comparison without enlarging saved previews',()=>{
  const live=i=>({...w,demo:false,address:'0x'+String(i).repeat(40),activity:Array(80).fill({})});
  const a=live(1),b=live(2),c=live(3);
  const saved=remember(blank,a).recent[0];
  const pair=retainPair(retainPair([],a),b);
  assert.equal(saved.activity.length,25);
  assert.equal(forComparison(pair,saved),a);
  assert.equal(forComparison(pair,b),b);
  assert.equal(forComparison(pair,{...saved,asOf:2}).activity.length,25);
  assert.equal(forComparison(retainPair(pair,c),saved),saved);
  assert.equal(forComparison(retainPair(pair,{...a,asOf:3}),saved),saved);
  assert.equal(forComparison([],saved),saved);
});
test('advance without a save retains the baseline and a stale bookmark cannot break storage',()=>{
  const newer={...w,asOf:2,value:44};
  const first=remember(blank,newer,w);
  assert.equal(restore(encode(first)).previous[0].asOf,1);
  const saved=remember(toggle(blank,w),newer,w);
  const unmarked=restore(encode(toggle(saved,newer)));
  assert.deepEqual(selectedSnapshot(unmarked,w),newer);
  const again=restore(encode(toggle(unmarked,w)));
  assert.deepEqual(again.saved,[newer]);
  assert.equal(again.previous[0].asOf,1);
  assert.equal(sampleBaseline({...w,asOf:Date.UTC(2026,4,11,12)}),undefined);
  assert.equal(remember(blank,{...newer,demo:false},w).previous.length,0);
  assert.equal(meetsThreshold([0,1.005],'move',1.01),true);
});
test('peak must precede trough and a recovery does not erase risk',()=>{
  assert.deepEqual(movement([-20,5,-8,40]),{drop:13,delta:60});
  assert.deepEqual(movement([4,4]),{drop:0,delta:0});
  for(const x of [undefined,[],[4],[3,NaN]]) assert.equal(movement(x),null);
});
test('library round trip and invalid storage',()=>{
  assert.equal(restore(null),blank);
  const state=toggle(blank,w);
  assert.deepEqual(restore(encode(state)).saved,[w]);
  for (const bad of [{version:3},{saved:[w,w]},{saved:[{...w,series:{all:[null]}}]},{locked:0},{recent:[null]},{theme:'red'}])
    assert.throws(()=>restore(JSON.stringify({...state,version:1,...bad})));
});
test('bounded recents, wallet identity and refresh',()=>{
  let state=toggle(blank,w);
  for(let i=0;i<10;i++) state=remember(state,{...w,address:String(i)});
  assert.equal(state.recent.length,8);
  const latest=remember(state,{...w,value:8,cursor:'next'});
  assert.equal(latest.saved[0].value,8);
  assert.equal(latest.saved[0].cursor,undefined);
  assert.equal(toggle(latest,w).saved.length,0);
  assert.notEqual(key(w),key({...w,demo:false}));
  assert.notEqual(key({...w,site:'pumpfun'}),key({...w,site:'pumpfun',address:'sample a'}));
});
test('desktop opens only exact private origins',()=>{
  const origin=['https:','','machine.net.ts.net:8443'].join('/');
  assert.equal(desktopOrigin(origin),origin+'/');
  for(const v of [origin+'/more',origin+'?q=x',origin.replace('8443','80'),origin.replace('machine','user@machine'),origin.replace('https','http')])
    assert.equal(desktopOrigin(v),null);
});
test('movement filters compare displayed cents and preserve unknown history',()=>{
  assert.equal(meetsThreshold([0.1,0.3],'move',0.2),true);
  assert.equal(meetsThreshold([3,1,4],'drop',2),true);
  assert.equal(meetsThreshold([3,1,4],'move',2),false);
  assert.equal(meetsThreshold(undefined,'drop',1),false);
  assert.equal(meetsThreshold(undefined,'drop',0),true);
});
test('incomplete refresh retains the entire prior snapshot and time',()=>{
  const old={...w,stats:[{label:'Fees',value:'$4'}]};
  const lib=remember(toggle(blank,old),old);
  for(const partial of [{value:null},{series:{}},{stats:[{label:'Fees',value:'—'}]},{failedParts:['Activity'],notes:['Activity unavailable.']}]){
    const retained=retainSnapshot(lib,{...old,asOf:100,...partial});
    assert.deepEqual(retained,old);
  }
  assert.equal(retainSnapshot(lib,{...old,asOf:100,value:15}),undefined);
  assert.equal(retainSnapshot(lib,{...w,address:'Sample B',value:null}),undefined);
});
test('excluded rows do not freeze new figures and accepting a gap resets the baseline',()=>{
  const lib=toggle(blank,w);
  const fresh={...w,asOf:100,value:400,notes:['Some unverified activity was excluded.']};
  assert.equal(retainSnapshot(lib,fresh),undefined);
  const gap={...fresh,failedParts:['Activity'],notes:['Activity unavailable.']};
  for (let i=0;i<3;i++) assert.deepEqual(retainSnapshot(lib,gap),w);
  const accepted=restore(encode(remember(lib,gap)));
  assert.equal(accepted.saved[0].value,400);
  assert.equal(retainSnapshot(accepted,{...gap,value:500}),undefined);
  assert.deepEqual(retainSnapshot(accepted,{...gap,value:null}),gap);
});
test('old libraries keep their observations and have no fabricated dated history',()=>{
  const legacy={saved:[w],recent:[],locked:true,theme:'dark',version:1};
  const loaded=restore(JSON.stringify(legacy));
  assert.equal(loaded.locked,true);
  assert.deepEqual(loaded.saved,[w]);
  assert.deepEqual(loaded.previous,[]);
  assert.deepEqual(loaded.signals.rules,[]);
  assert.equal(loaded.saved[0].seriesTimes,undefined);
  const changed=remember(loaded,{...w,asOf:2,value:33});
  const next=restore(encode(changed));
  assert.equal(next.previous[0].value,w.value);
  assert.equal(next.previous[0].asOf,1);
  assert.equal(next.saved[0].value,33);
  const raw=JSON.parse(encode(next));
  for(const mutation of [{previous:[{...raw.previous[0],address:'broken'}]},
    {signals:{...raw.signals,rules:[{}]}},{previous:[{...raw.previous[0],asOf:2}]}])
      assert.throws(()=>restore(JSON.stringify({...raw,...mutation})));
});
