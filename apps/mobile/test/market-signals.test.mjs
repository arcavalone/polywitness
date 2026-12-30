import test from 'node:test';
import assert from 'node:assert/strict';
import {sampleMarkets,normalizeMarkets,orderMarkets} from '../src/insights/markets.mjs';
import {screenMarkets} from '../src/insights/marketSignals.mjs';

const {at,rows}=sampleMarkets();
const day=86400000;
const item={question:'Rain tomorrow?',active:true,closed:false,conditionId:'0x'+'b'.repeat(64),
  outcomes:['Yes','No'],outcomePrices:[.43,.57],oneHourPriceChange:.03,oneDayPriceChange:0,
  bestAsk:.43,bestBid:.40,volume24hr:20,volume1wk:70,
  startDate:new Date(at-7*day).toISOString(),endDate:new Date(at+day).toISOString()};
const testRow=(overrides,target)=>screenMarkets(normalizeMarkets([{...item,...overrides}],at).rows,at,target).rows[0].signals;

test('the screen separates supported checks, missing evidence and known negatives',()=>{
  const snapshot=structuredClone(rows);
  const all=screenMarkets(rows,at);
  assert.deepEqual(all.checks.map(r=>[r.key,r.matched,r.known]),[
    ['hour',2,3],['daily',2,3],['turn',1,3],['pace',1,3],['wide',3,4],['ending',1,4],['overlap',2,3],
  ]);
  assert.deepEqual(rows,snapshot);
  assert.deepEqual(all.rows.map(r=>r.signals.turn),[false,true,false,null]);
  assert.deepEqual(all.rows.map(r=>r.signals.overlap),[true,true,false,null]);
  const set=orderMarkets({rows},{minVolume:50000});
  assert.equal(screenMarkets(set,at).checks.find(r=>r.key==='turn').known,2);
  assert.ok(screenMarkets([],at).checks.every(c=>c.known===0&&c.matched===0));
});

test('overlap counts families, not correlated moves or a user price level',()=>{
  const quiet={bestBid:.42,endDate:new Date(at+2*day).toISOString(),volume1wk:210};
  const r=testRow({...quiet,oneDayPriceChange:-.05},{direction:'above',cents:43});
  assert.equal(r.price,true);
  assert.equal(r.turn,true);
  assert.equal(r.daily,true);
  assert.equal(r.hour,true);
  assert.equal(r.overlap,false);
  assert.equal(testRow({...quiet,volume1wk:null}).overlap,null);
  assert.equal(testRow({...quiet,oneHourPriceChange:null}).overlap,false);
  assert.equal(testRow({oneHourPriceChange:null,oneDayPriceChange:null}).overlap,true);
});

test('exact boundaries use inclusive prices, real calendar windows and unrounded comparisons',()=>{
  assert.deepEqual(testRow({},{direction:'below',cents:43}),{
    hour:true,daily:false,turn:true,pace:true,wide:true,ending:true,overlap:true,price:true,
  });
  assert.equal(testRow({oneDayPriceChange:.06}).turn,false);
  assert.equal(testRow({bestBid:.4000001}).wide,false);
  assert.equal(testRow({oneDayPriceChange:.000001}).turn,false);
  assert.equal(testRow({volume24hr:19.999999}).pace,false);
  assert.equal(testRow({endDate:new Date(at).toISOString()}).ending,false);
  assert.equal(testRow({endDate:new Date(at+day+1).toISOString()}).ending,false);
  assert.equal(testRow({endDate:'yesterday'}).ending,null);
  assert.equal(testRow({},{direction:'below',cents:42}).price,false);
  assert.equal(testRow({},{direction:'above',cents:44}).price,false);
});

test('impossible movement and missing or incompatible volume cannot create signals',()=>{
  for(const o of [{volume24hr:null},{volume1wk:0},{volume1wk:'19.99'},{startDate:'invalid'},
    {startDate:new Date(at-7*day+1).toISOString()},{volume1wk:true},{volume1wk:-5}])
    assert.equal(testRow(o).pace,null);
  assert.equal(testRow({oneHourPriceChange:.60}).hour,null);
  assert.equal(testRow({oneHourPriceChange:-.58}).turn,null);
  assert.equal(testRow({oneDayPriceChange:-1}).daily,null);
  assert.equal(testRow({bestAsk:.40}).wide,null);
  const s=testRow({outcomePrices:[.4,.4]},{direction:'above',cents:20});
  assert.deepEqual([s.turn,s.daily,s.price,s.hour],[null,null,null,null]);
});

test('price levels and observation times reject ambiguous input',()=>{
  for(const cents of ['1',1.5,100,0,NaN,true])assert.throws(()=>screenMarkets(rows,at,{cents,direction:'above'}));
  for(const direction of [null,'',true,'up'])assert.throws(()=>screenMarkets(rows,at,{cents:20,direction}));
  assert.throws(()=>screenMarkets(rows,at,null));
  assert.throws(()=>screenMarkets(rows,0));
  assert.throws(()=>normalizeMarkets([item],8640000000000001));
  assert.throws(()=>screenMarkets(Array(51).fill(rows[0]),at));
});

test('volume pace includes every exact 2x boundary, including fractional dollars',()=>{
  const [r]=normalizeMarkets([item],at).rows;
  for(let i=1;i<=10000;i++){
    const volume=2*i/100,week=7*i/100;
    const checks=screenMarkets([{...r,volume,week},{...r,volume:(2*i-1)/100,week}],at).rows;
    assert.equal(checks[0].signals.pace,true,'exact '+volume+' / '+week);
    assert.equal(checks[1].signals.pace,false,'under '+volume+' / '+week);
  }
  assert.equal(testRow({volume24hr:2e-9,volume1wk:7e-9}).pace,true);
});

test('sub-cent moves below the threshold are never promoted by display rounding',()=>{
  assert.equal(testRow({bestBid:'0.4000000000001'}).wide,false);
  assert.equal(testRow({oneDayPriceChange:'0.0000000000001'}).turn,false);
  assert.equal(testRow({oneDayPriceChange:-.0000001}).turn,true);
  assert.equal(testRow({oneHourPriceChange:-.03,oneDayPriceChange:0}).turn,true);
});
