import test from 'node:test';
import assert from 'node:assert/strict';
import {sampleMarkets,orderMarkets,normalizeMarkets,marketActivity} from '../src/insights/markets.mjs';
const now=Date.UTC(2026,4,11);
const a={question:' City train?',conditionId:'0x'+'a'.repeat(64),outcomes:'["Up","Down"]',
  outcomePrices:'["0.44","0.56"]',bestBid:'0.43',bestAsk:'0.45',active:true,closed:false,
  oneDayPriceChange:'-0.12',endDate:'2026-05-13T15:30:00Z',volume24hr:'10'};

test('market source gaps and scheduled end dates remain distinct',()=>{
  const b=normalizeMarkets([a,{...a,conditionId:'0x'+'b'.repeat(64),endDate:'2026-02-30T00:00:00Z',
    oneDayPriceChange:'1',bestBid:'.7',outcomePrices:'[0.44,0.99]'},
    {...a,conditionId:'0x'+'c'.repeat(64),active:false},null],now);
  assert.equal(b.excluded,2);
  const [x,y]=b.rows;
  assert.deepEqual([x.title,x.outcome,x.price,x.move,x.spread],['City train?','Up',.44,-.12,.02]);
  assert.deepEqual([y.end,y.price,y.move,y.spread],[null,null,null,null]);
  assert.deepEqual(orderMarkets(b,{view:'end'}),[x]);
  assert.equal(normalizeMarkets([a,a],now).rows.length,0);
  assert.equal(normalizeMarkets([a,{...a,active:false}],now).rows.length,0);
  assert.equal(normalizeMarkets([{...a,active:false},a],now).rows.length,0);
  assert.throws(()=>normalizeMarkets(Array(51).fill(a),now));
});

test('watchlist matches by condition, source and both observation times',()=>{
  const board=normalizeMarkets([a],now);
  const replay={condition:a.conditionId.toUpperCase(),side:'buy',shares:'20',price:'0.31'};
  const fill={title:a.question,ms:now-1,replay,detail:'Yes'};
  const w={name:'A',site:'polymarket',demo:false,asOf:now,activity:[
    {...fill,ms:now-2,replay:{...replay,side:'sell'}},fill,
    {...fill,ms:now+1},{...fill,ms:0},{...fill,replay:undefined},
    {...fill,replay:{...replay,condition:'0x'+'c'.repeat(64)}},
    {...fill,replay:{...replay,side:'split'}},
  ]};
  const links=marketActivity(board,[w,{...w,site:'hyperliquid'},{...w,demo:true},{...w,asOf:now-4}],false);
  const rows=links.get(a.conditionId);
  assert.deepEqual(rows.map(x=>[x.at,x.side,x.size]),[[now-1,'buy',6.2],[now-2,'sell',6.2]]);
  assert.ok(rows.every(x=>x.wallet===w));
  const later={...w,asOf:now+2,activity:[{...fill,ms:now+1}]};
  assert.deepEqual(marketActivity(board,[later],false).get(a.conditionId),[]);
});

test('negative moves, saved filters and missing changes',()=>{
  const b=sampleMarkets();
  const ranks=orderMarkets(b);
  assert.deepEqual(ranks.map(x=>x.move),[.14,-.09,.04,null]);
  assert.equal(orderMarkets(b,{view:'end'})[1].move,null);
  assert.equal(orderMarkets(b,{minVolume:50000}).length,2);
  assert.equal(orderMarkets(b,{favorites:[ranks[1].id],search:'harbor'})[0].move,-.09);
  assert.equal(orderMarkets(b,{favorites:[]}).length,0);
});
