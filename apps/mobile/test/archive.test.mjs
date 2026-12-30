import test from 'node:test';
import assert from 'node:assert/strict';
import {inspectHistory,readHistory,sampleHistory} from '../src/insights/archive.mjs';
import {parsePortable} from '../src/insights/portable.mjs';

test('F6 reject malformed exports before scanning their tokens',t=>{
  const text='{"note":"'+String.raw`\\\"`.repeat(20000);
  const scan=String.prototype.matchAll;
  let started=false;
  t.mock.method(String.prototype,'matchAll',function(...args){
    if(String(this)===text){started=true;return [];}
    return scan.apply(this,args);
  });
  assert.throws(()=>parsePortable(text),/valid JSON/);
  assert.equal(started,false);
  assert.throws(()=>parsePortable('{"word":1,"\\u0077ord":2}'),/Duplicate/);
  assert.throws(()=>parsePortable('{"clock":1.2}'),/integer/);
  assert.throws(()=>parsePortable('['.repeat(17)+'0'+']'.repeat(17)),/nested/);
});

test('a missing observation never becomes a fill',()=>{
  const x=inspectHistory(readHistory(sampleHistory()));
  assert.equal(x.coveredOrders,4);
  assert.equal(x.ordersAt500Ms,4);
  assert.equal(x.requested,5);
  assert.deepEqual(x.gaps,{stale:1});
  assert.equal(x.worstAgeMs,43);
});

test('strict coverage is reported separately at microsecond boundaries',()=>{
  const x=JSON.parse(sampleHistory());
  x.source='Meridian';
  for(const [offset,i] of [[500000,0],[500001,1]]){
    const p=x.points[i];
    p.maxAgeMs=3000;
    p.sourceUs=p.at*1000-offset;
  }
  const a=inspectHistory(readHistory(JSON.stringify(x)));
  assert.equal(a.coveredOrders,4);
  assert.equal(a.ordersAt500Ms,3);
  assert.equal(a.worstAgeMs,501);
  x.source='Local recording';
  x.points=x.points.map(({key,at,state,bids,asks,reason})=>state==='ok'?
    {key,at,state,bids,asks,journal:true}:{key,at,state,reason});
  assert.equal(inspectHistory(readHistory(JSON.stringify(x))).ordersAt500Ms,null);
});

test('malformed, stale, ambiguous and unbound data cannot enter the study',()=>{
  for(const mutate of [
    x=>x.points[0].bids[0][1]='-9',
    x=>x.points[0].receivedUs=2000001,
    x=>x.points[0].sourceUs=1990000,
    x=>x.points[0].sourceUs=1499999,
    x=>x.points[0].asks[0][0]='0.3',
    x=>x.points[0].maxAgeMs=3000,
    x=>x.points[0].key='3',
    x=>x.points.push(x.points[0]),
    x=>x.points[2].asks=[],
    x=>x.orders[1].id=x.orders[0].id,
    x=>x.orders[0].shares=1,
    x=>x.orders[0].key='3',
    x=>x.instruments[0].asset=null,
    x=>Object.assign(x.instruments[1],{market:'transit',outcome:'yes'}),
    x=>x.source='PMXT quotes',
    x=>x.points.push({...x.points[0],at:2001,bids:[]}),
  ]){
    const x=JSON.parse(sampleHistory());mutate(x);
    assert.throws(()=>readHistory(JSON.stringify(x)),Error,String(mutate));
  }
  for(const wire of ['{"a":1,"\\u0061":2}','{"constructor":7}','{"n":2.2}','{"x":1e3}'])
    assert.throws(()=>readHistory(wire));
  assert.throws(()=>readHistory(sampleHistory().replace('"format"', '"format":0,"format"')),/Duplicate/);
  assert.throws(()=>readHistory(' '.repeat(500001)));
});

test('PMXT quotes stay ineligible even with a known direction',()=>{
  const wire={format:'pw-history/1',source:'PMXT top',instruments:[],points:[],orders:[],
    quotes:{market:'0x'+'a'.repeat(64),outcome:'U',prints:3,outside:1,total:2,usable:1,first:1,last:1,examples:[[1,'0.4','0.5']]}};
  const x=inspectHistory(readHistory(JSON.stringify(wire)));
  assert.equal(x.clean,0);
  assert.equal(x.identified,0);
  assert.equal(x.quotes.prints,3);
  assert.throws(()=>readHistory(JSON.stringify({...wire,orders:JSON.parse(sampleHistory()).orders})));
});

test('BTC depth remains detached from outcome IDs',()=>{
  const p=JSON.parse(sampleHistory()).points[0];delete p.feeRate;delete p.minShares;
  const x={format:'pw-history/1',source:'BTC five-minute L2',orders:[],
    instruments:[{key:'book',asset:null,market:'btc',outcome:null}],points:[{...p,key:'book'}]};
  const report=inspectHistory(readHistory(JSON.stringify(x)));
  assert.equal(report.clean,1);
  assert.equal(report.identified,0);
  x.instruments[0].asset='1';
  assert.throws(()=>readHistory(JSON.stringify(x)));
});
