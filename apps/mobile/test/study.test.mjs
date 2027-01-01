import test from 'node:test';
import assert from 'node:assert/strict';
import {compareSizes,demoRecording} from '../src/insights/fills.mjs';
import {saveNote,monitorTarget,emptyStudy,canReplace,validateStudy} from '../src/study.ts';
import {blank,encode,restore,toggle} from '../src/library.ts';

const buy={asset:'1',side:'buy',t:1000,shares:'10',feeBps:'100'};
test('matching a price requires the entire requested size after assumed fees',()=>{
  const result=(params,price)=>compareSizes(demoRecording,{...buy,...params},price)[0].match;
  assert.equal(result({},'0.51106'),'at_or_better');
  assert.equal(result({},'0.511059999999'),'worse');
  assert.equal(result({limit:'.5'},'.9'),'insufficient');
  assert.equal(result({limit:'.1'},'.9'),'insufficient');
  assert.equal(result({},null),'no_reference');
  assert.equal(result({side:'sell',shares:'1'},'.4752'),'at_or_better');
  assert.equal(result({side:'sell',shares:'1'},'.48'),'worse');
  assert.throws(()=>result({delayMs:30000},'.5'),/coverage/);
});
test('the monitor does not replace a newer dated observation with stale or undated PnL',()=>{
  const w={site:'polymarket',address:'A',demo:false,asOf:2000,venueAsOf:1900,value:1,unit:'USD',metric:'PnL'};
  for(const venueAsOf of [1899,1900,undefined])assert.equal(canReplace(w,{...w,asOf:3000,venueAsOf}),false);
  assert.equal(canReplace(w,{...w,asOf:3000,venueAsOf:2100}),true);
});
test('scenarios reuse visible depth independently and charge only executed shares',()=>{
  const [a,b]=compareSizes(demoRecording,buy,'0.50');
  assert.equal(a.adverseUsd,'0.1106');
  assert.equal(b.shares,'20');
  assert.equal(b.filled,'20');
  const [p,q]=compareSizes(demoRecording,{...buy,limit:'0.50'},'.5');
  assert.equal(p.filled,'4');
  assert.deepEqual([q.filled,q.adverseUsd,q.reason],['4','0.02','limit']);
  assert.equal(compareSizes(demoRecording,{...buy,limit:'.1'},'.5')[0].adverseUsd,null);
  assert.equal(compareSizes(demoRecording,buy)[0].adverseUsd,null);
  assert.throws(()=>compareSizes(demoRecording,{...buy,delayMs:1000}),/gap/);
});
test('seller execution direction, gaps, insufficient depth and rounding',()=>{
  const sell={...buy,side:'sell',shares:'1'};
  assert.equal(compareSizes(demoRecording,sell,'.48')[0].adverseUsd,'0.0048');
  assert.equal(compareSizes(demoRecording,sell,'.47')[0].adverseUsd,'-0.0052');
  const [,d]=compareSizes(demoRecording,{...buy,delayMs:500});
  assert.deepEqual([d.status,d.filled,d.reason],['partial','12','depth']);
  assert.throws(()=>compareSizes(demoRecording,{...buy,shares:'9e17'}));
});
const w={site:'polymarket',address:'Sample A',demo:true,asOf:10,metric:'PnL',unit:'USD',value:2,name:'Cedar',activity:[],stats:[],notes:[],series:{}};
test('notes survive edits, restarts and unpinning while preserving captured evidence',()=>{
  const saved=toggle(blank,w);
  const old=JSON.parse(encode(saved));delete old.study;
  assert.deepEqual(restore(JSON.stringify(old)).study,emptyStudy);
  const study=saveNote(monitorTarget(emptyStudy,w,15),w,'Why?',20);
  assert.throws(()=>saveNote(study,{...w,demo:false},'changed',21,1));
  const revised=saveNote(study,{...w,value:3,asOf:12},'Check fees',21,1);
  const updated=restore(encode({...saved,study:revised}));
  assert.equal(updated.study.notes[0].value,2);
  assert.equal(updated.study.notes[0].observed,10);
  assert.equal(updated.study.notes[0].text,'Check fees');
  assert.equal(updated.study.target,'demo:polymarket:sample a');
  const removed=toggle(updated,w);
  assert.equal(removed.study.target,null);
  assert.equal(restore(encode(removed)).study.notes.length,1);
});
test('invalid monitors, oversized text and ambiguous notes fail closed',()=>{
  for(const bad of ['','a'.repeat(1501),'\u202eabc'])assert.throws(()=>saveNote(emptyStudy,w,bad,20));
  const note=saveNote(emptyStudy,w,'a',20);
  assert.throws(()=>validateStudy({...note,notes:note.notes.concat(note.notes)},[]));
  assert.throws(()=>validateStudy(monitorTarget(note,w,5),[]));
  assert.throws(()=>monitorTarget(note,w,0));
  assert.throws(()=>monitorTarget(note,{...w,site:'pumpfun'},5));
});
test('only fresh complete readings for the same identity and metric replace evidence',()=>{
  const fresh={...w,asOf:12};
  assert.ok(canReplace(w,fresh));
  for(const bad of [{demo:false},{address:'Sample B'},{value:null},{asOf:10},{asOf:5},{failedParts:['fees']},{metric:'volume'},{unit:'BTC'}])
    assert.equal(canReplace(w,{...fresh,...bad}),false);
});
