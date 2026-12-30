import test from 'node:test';
import assert from 'node:assert/strict';
import {profileTrades, compareTrades} from '../src/insights/dna.mjs';

const condition = n => '0x' + n.toString(16).padStart(64,'0');
const hour = 3600000;
const trade = (ms, fields = {}) => ({
  ms, asset:'1', price:'.25', shares:'10', side:'buy', condition:condition(10), title:'Question', ...fields,
});

test('volume concentration keeps unmatched markets in the denominator and prices on their boundaries',()=>{
  const a=profileTrades([trade(0,{price:'.2'}),trade(0,{price:'.8',condition:null}),
    trade(hour,{price:'.1',side:'sell'}),trade(25*hour,{price:'.9',condition:condition(2)})]).activity;
  assert.deepEqual([a.buyUsd,a.sellUsd,a.largestFillUsd],['19','1','9']);
  assert.deepEqual(a.priceCounts,{below20:1,from20to80:2,above80:1});
  assert.deepEqual([a.activeDays,a.medianGapMs,a.sameTimeGaps],[2,hour,1]);
  assert.equal(a.topThreePct,60);
  assert.equal(a.identifiedVolumePct,60);
  assert.equal(a.topByVolume[0].pct,45);
  assert.equal(profileTrades([]).activity.topThreePct,null);
  assert.equal(profileTrades([trade(1)]).activity.medianGapMs,null);
});

test('F1 a saved average contributes to DNA without loosening invalid-price or share checks',()=>{
  const p=profileTrades([trade(1,{shares:'7',price:'0.4985714285714286'}),trade(2,{price:'0.5'}),
    trade(3,{price:'1e-13'}),trade(4,{shares:'1.0000000000001'})]);
  assert.equal(p.notionalUsd,'8.489999999997');
  assert.deepEqual([p.input,p.count,p.excluded],[4,2,2]);
});

test('observed counts, signed directions, gross sizes, role attribution and UTC ties', () => {
  const rows = [
    trade(hour, {role:'MAKER', tx:'same'}),
    trade(25*hour, {side:'SELL', shares:30, price:0.5, tx:'same', role:'taker'}),
    trade(0, {asset:'2', price:'.125', shares:'20', role:'unspecified'}),
    trade(24*hour, {asset:'2', price:'.5', shares:'2', condition:null}),
  ];
  const p = profileTrades(rows);
  assert.deepEqual([p.startMs,p.endMs,p.input,p.excluded,p.count],[0,25*hour,4,0,4]);
  assert.deepEqual([p.buys,p.sells,p.bothSides],[3,1,1]);
  assert.deepEqual([p.maker,p.taker,p.unknownRole],[1,1,2]);
  assert.deepEqual([p.meanUsd,p.notionalUsd,p.medianUsd,p.medianShares],['5.25','21','2.5','15']);
  assert.deepEqual([p.peakUtcHour,p.peakHourCount],[0,2]);
  assert.ok(p.notes.some(n => n.includes('tied')));
  assert.ok(p.notes.some(n => n.includes('holding times')));
  assert.deepEqual([p.marketCount,p.unknownMarket,p.outcomeCount],[1,1,2]);
  assert.deepEqual(p.topMarket,{condition:condition(10),title:'Question',count:3});
  assert.deepEqual(p.topOutcome,{asset:'1',count:2});
  assert.deepEqual(profileTrades(rows.toReversed()),p);
  assert.deepEqual(JSON.parse(JSON.stringify(p)),p);
});

test('decimal products and half units are preserved without float accumulation', () => {
  const p = profileTrades([trade(0,{shares:'.000000000001',price:'1e-12'}),
    trade(1,{shares:'2e-12',price:'1e-12'})]);
  assert.equal(p.medianShares,'0.0000000000015');
  assert.equal(p.notionalUsd,'0.'+'0'.repeat(23)+'3');
  assert.equal(p.medianUsd,'0.'+'0'.repeat(23)+'15');
  assert.equal(profileTrades([trade(1,{shares:'1e-12',price:'.5'})]).meanUsd,'0.000000000001');
  assert.equal(profileTrades([trade(0,{shares:'999999999999.999999999999',price:'.2'})]).notionalUsd,
    '199999999999.9999999999998');
});

test('bad fills and out-of-window rows reported separately, missing metadata never inferred', () => {
  const bad = [null, trade(-1),trade(1.1),trade(2,{asset:42}),trade(1,{side:'redeem'}),
    ...[undefined,null,-1,0,1,2,'1e-13',true,'0x1','NaN'].map(price => trade(2,{price})),
    ...[0,'-1',Infinity,'2e99','1e-13'].map(shares => trade(2,{shares}))];
  const p = profileTrades([...bad,trade(1),trade(2,{condition:'not-id'}),trade(3),trade(4)],
    {startMs:2,endMs:3});
  assert.equal(p.excluded,bad.length + 2);
  assert.deepEqual([p.count,p.unknownMarket,p.unknownRole,p.marketCount],[2,1,2,1]);
  assert.ok(p.notes.some(n => n.startsWith(bad.length + ' rows')));
  assert.ok(p.notes.some(n => n.startsWith('2 valid')));
  assert.equal(profileTrades([trade(1)],{startMs:2}).count,0);
  assert.equal(profileTrades([trade(1)],{endMs:0}).count,0);
});

test('empty and invalid inputs cannot suggest observed money, times or activity', () => {
  const empty = profileTrades([]);
  for (const key of ['peakUtcHour','startMs','endMs','meanUsd','medianUsd','medianShares',
    'notionalUsd','topMarket','topOutcome']) assert.equal(empty[key],null);
  assert.throws(() => profileTrades(null));
  assert.throws(() => profileTrades(Array(10001)));
  for (const window of [{startMs:-1},{endMs:5.2},{startMs:3,endMs:2},{startMs:'0'}]) {
    assert.throws(() => profileTrades([],window));
    assert.throws(() => compareTrades([],[],window));
  }
});

test('overlap clips both inputs inclusively and matches by normalized ID only', () => {
  const left = [trade(0),trade(10,{condition:condition(10).toUpperCase()}),trade(20,{condition:condition(2)}),trade(25)];
  const right = [trade(10,{title:'A'}),trade(20,{condition:condition(3)}),trade(30)];
  const c = compareTrades(left,right,{endMs:20});
  assert.deepEqual([c.startMs,c.endMs,c.left.startMs,c.right.endMs],[10,20,10,20]);
  assert.deepEqual([c.left.count,c.right.count,c.left.excluded,c.right.excluded],[2,2,2,1]);
  assert.deepEqual(c.commonMarkets,[{condition:condition(10),title:'A',leftCount:1,rightCount:1}]);
  assert.equal(compareTrades(left,right,{startMs:20,endMs:20}).commonMarketCount,0);
  assert.equal(compareTrades([],right),null);
  assert.equal(compareTrades([trade(0)],right),null);
  assert.equal(compareTrades([trade(0),trade(40)],right),null);
  assert.equal(compareTrades(left,right,{startMs:26}),null);
});

test('shared markets are bounded and ordered deterministically', () => {
  const rows = Array.from({length:24},(_,i) => trade(0,{condition:condition(i+1),asset:String(i+1)}));
  const left = rows.concat(rows.at(-1));
  const c = compareTrades(left,rows);
  assert.equal(c.commonMarketCount,24);
  assert.equal(c.commonMarkets.length,20);
  assert.ok(c.notes.some(n => n.includes('20 of 24')));
  assert.deepEqual(c.commonMarkets.map(m => m.condition),[condition(24),...rows.slice(0,19).map(r => r.condition)]);
  assert.deepEqual(compareTrades(left.toReversed(),rows.toReversed()),c);
});
