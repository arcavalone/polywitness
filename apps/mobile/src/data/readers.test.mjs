// Node 22.23+. Resolve Metro's extensionless imports without compiling the app.
import test from 'node:test';
import assert from 'node:assert/strict';
import {registerHooks} from 'node:module';
import {readFileSync} from 'node:fs';
import {runInNewContext} from 'node:vm';

registerHooks({
  resolve(specifier, context, resolve) {
    return resolve(specifier.startsWith('./') && !specifier.endsWith('.ts') ? specifier + '.ts' : specifier, context);
  },
});
const {sample, lookup, validate, more, setNativeFetch} = await import('../data.ts');
const {parseReply} = await import('./common.ts');
const {trades} = await import('./events.ts');

const address = '0x' + 'a'.repeat(40);
const sol = '1'.repeat(32);
const ok = value => new Response(JSON.stringify(value));
globalThis.fetch = () => { throw Error('No live reads allowed'); };

test('samples stay offline, invalid keys rejected and cancellation honored', async () => {
  let count = 0;
  setNativeFetch(() => { count++; throw Error(); });
  for (const site of ['polymarket','hyperliquid','pumpfun']) {
    const demo = sample(site);
    assert.equal(demo.demo,true);
    assert.notEqual(demo.value,sample(site,true).value);
    assert.equal(await more(demo),demo);
    await assert.rejects(lookup(site,demo.address));
  }
  assert.ok(validate('pumpfun',sol));
  assert.ok(!validate('pumpfun','1'.repeat(33)));
  assert.ok(!validate('pumpfun','0'.repeat(44)));
  await assert.rejects(lookup('polymarket',address,AbortSignal.abort()),{name:'AbortError'});
  assert.equal(count,0);
});

test('wire precision without JSON reviver context', () => {
  const max = ((1n << 64n) - 1n).toString();
  assert.deepEqual(parseReply(String.raw`{"q":${max},"title":"10 \"2\"","x":-2.4300e-10}`),
    {q:max,title:'10 "2"',x:'-2.4300e-10'});
  assert.throws(() => parseReply('{"bad":01}'));
});

test('Polymarket records source time and excludes wrong identities and future summaries',async()=>{
  const t=Math.floor(Date.now()/1000)-10;
  const read=async (stats)=>{
    setNativeFetch(async url=>{
      if(url.includes('user-stats'))return ok({data:stats});
      if(url.includes('user-pnl'))return ok({data:{points:[{timestamp:t,position_pnl:10}]}});
      return ok({data:[],pagination:{has_more:false,next_cursor:null}});
    });
    return lookup('polymarket',address);
  };
  const stat={position_pnl:'10.05',timestamp:t};
  const item=await read({proxy_wallet:address,all_time_pnl:stat});
  assert.equal(item.venueAsOf,t*1000);
  assert.ok(item.venueAsOf<item.asOf);
  for(const bad of [{proxy_wallet:'wrong',all_time_pnl:stat},
    {all_time_pnl:{...stat,proxy_wallet:'wrong'}},{all_time_pnl:{...stat,timestamp:t+9999}}]){
    const next=await read(bad);
    assert.equal(next.venueAsOf,undefined);
    assert.equal(next.value,null);
    assert.ok(next.failedParts.includes('Position PnL'));
  }
});
test('F5 small venue lead retains PnL without assigning a future cutoff',async t=>{
  const clock=Date.now(),now=Math.floor(clock/1000);
  t.mock.method(Date,'now',()=>clock);
  for(const offset of [5,10,11,0,-1]){
    setNativeFetch(async url=>{
      if(url.includes('user-stats'))return ok({data:{all_time_pnl:{timestamp:now+offset,position_pnl:17.5}}});
      if(url.includes('user-pnl'))return ok({data:{points:[{timestamp:now,position_pnl:10}]}});
      return ok({data:[],pagination:{has_more:false,next_cursor:null}});
    });
    const result=await lookup('polymarket',address);
    assert.equal(result.value,offset>10?null:17.5);
    assert.equal(result.venueAsOf,offset>0?undefined:(now+offset)*1000);
    if(offset>0&&offset<=10)assert.ok(result.notes.some(note=>note.includes('clock')));
  }
});

test('F1 venue prices retain long averages with decimal half-up rounding',async()=>{
  const row={type:'TRADE',token_id:'1',proxy_wallet:address,timestamp:1700000000,side:'BUY',size:7};
  const prices=[0.4985714285714286,'0.5000000000005','0.5000000000004999999','5e-12','0.9999999999999','1e-13','bad',0.5];
  assert.equal(Number(prices[1]),Number(prices[2])); // Distinct decimals collapse in binary64.
  setNativeFetch(async url=>{
    if(url.includes('user-stats'))return ok({data:{all_time_pnl:{position_pnl:10}}});
    if(url.includes('user-pnl'))return ok({data:{points:[{timestamp:1700000000,position_pnl:10}]}});
    return ok({data:prices.map(price=>({...row,price})),pagination:{has_more:false,next_cursor:null}});
  });
  const w=await lookup('polymarket',address);
  assert.deepEqual(w.activity.map(e=>e.replay.price),
    ['0.498571428571','0.500000000001','0.5','0.000000000005',undefined,undefined,undefined,'0.5']);
});

test('Polymarket isolates unverified activity, missing PnL, repeated cursor', async () => {
  const ts = Math.floor(Date.now()/1000);
  const valid = {proxy_wallet:address,type:'BUY',timestamp:ts,usdc_size:null};
  const calls = [];
  setNativeFetch(async (url,options) => {
    calls.push([url,options.credentials,options.redirect]);
    if (url.includes('user-stats')) return ok({data:{all_time_pnl:{position_pnl:null,realized_pnl:0}}});
    if (url.includes('user-pnl')) return ok({data:{points:[{timestamp:ts,position_pnl:'1.5'},{timestamp:ts-5,position_pnl:-1}]}});
    return ok({data:[valid,{...valid,proxy_wallet:'0x'+'b'.repeat(40)}],
      pagination:{has_more:true,next_cursor:'a&b'}});
  });
  const w = await lookup('polymarket',address);
  assert.equal(w.value,null);
  assert.equal(w.stats[0].value,'$0.00');
  assert.deepEqual(w.series.day,[0,-1,1.5]);
  assert.equal(w.stats.find(s => s.label === 'Fees paid').value,'—');
  assert.equal(w.activity.length,1);
  assert.equal(w.activity[0].amount,'—');
  assert.ok(w.notes.some(s => s.includes('excluded')));
  await assert.rejects(more(w),/Invalid page/);
  assert.equal(w.activity.length,1);
  assert.ok(calls.at(-1)[0].endsWith('cursor=a%26b'));
  assert.ok(calls.every(([url,c,r]) => url.startsWith('https://data-api.polymarket.com/v2/') && c==='omit' && r==='error'));
});

test('Polymarket cost, rebates and period changes match the phone reader', async () => {
  const phone = readFileSync(new URL('../../../phone/data.js',import.meta.url),'utf8');
  const summary = runInNewContext(phone + '\nsummary');
  const now = Math.floor(Date.now()/1000);
  const stats = {all_time_pnl:{position_pnl:150, fees_paid:-65.5, fees_refunded:2.5,
    maker_rebate:3.75, taker_rebate:0, reward_income:1.25}};
  for (const length of [15,35]) {
    const points = Array.from({length},(_,i) => ({
      timestamp:now - 60 - i * 86400, position_pnl:150 - 10 * i,
    }));
    const expected = summary({stats,series:{points}},now);
    setNativeFetch(async url => {
      if (url.includes('user-stats')) return ok({data:stats});
      if (url.includes('user-pnl')) return ok({data:{points}});
      return ok({data:[],pagination:{has_more:false,next_cursor:null}});
    });
    const w = await lookup('polymarket',address);
    const fields = {'Fees paid':'fees_paid','Fees refunded':'fees_refunded',
      'Maker rebate':'maker_rebate','Taker rebate':'taker_rebate','Rewards':'reward_income'};
    for (const [label,key] of Object.entries(fields)) {
      assert.equal(w.stats.find(s => s.label === label).value,'$' + Number(expected.stats[key]).toFixed(2));
      assert.ok(sample('polymarket').stats.some(s => s.label === label));
    }
    for (const k of ['day','week','month']) {
      const values = w.series[k];
      assert.equal(values.at(-1)-values[0],Number(expected.series.changes[k].pnl));
    }
    assert.equal(w.series.day.length,2);
    assert.equal(w.series.week.length,8);
    assert.equal(w.series.all.length,length);
  }
});

test('Hyperliquid extracts each period and paginates a single fill read locally', async () => {
  let calls = 0;
  setNativeFetch(async (url,{body}) => {
    calls++;
    return JSON.parse(body).type === 'portfolio'
      ? ok(['day','week','month','allTime'].map((k,i) => [k,{pnlHistory:[[5,0],[6,i]],accountValueHistory:[[5,77]]}]))
      : ok(Array.from({length:51},(_,i) => ({coin:'ETH',time:i+1,closedPnl:i,
          px:i === 50 ? '0.456700' : i === 49 ? 0.4567 : null})));
  });
  const w = await lookup('hyperliquid',address);
  assert.deepEqual(w.series.month,[0,2]);
  assert.equal(w.value,3);
  assert.equal(w.activity.length,50);
  assert.ok(w.activity[0].detail.includes('$0.456700 ·'));
  assert.ok(w.activity[1].detail.includes('$0.4567 ·'));
  assert.ok(w.activity[2].detail.includes('@ — ·'));
  const next = await more(w);
  assert.equal(next.activity.length,51);
  assert.equal(next.cursor,undefined);
  assert.equal(calls,2);
});

test('Solana scans only on request and preserves full lamport precision', async () => {
  const methods = [];
  setNativeFetch(async (url,{body}) => {
    const method = JSON.parse(body).method;
    methods.push(method);
    return method === 'getBalance'
      ? new Response('{"jsonrpc":"2.0","id":1,"result":{"value":9007199254740993}}')
      : ok({jsonrpc:'2.0',id:1,result:[]});
  });
  const w = await lookup('pumpfun',sol);
  assert.deepEqual(methods,['getBalance']);
  assert.equal(w.stats[0].value,'9007199.254740993');
  assert.deepEqual(w.series,{});
  assert.equal((await more(w)).cursor,undefined);
  assert.deepEqual(methods,['getBalance','getSignaturesForAddress']);
});

test('synthetic curve event matches phone trade and excludes a different owner', () => {
  const phone = name => readFileSync(new URL('../../../phone/' + name + '.js',import.meta.url),'utf8');
  const fixture = runInNewContext(['data','venues','pump'].map(phone).join('\n') + '\n({pumpTrades,encode58,spec})',{performance});
  const raw = Buffer.alloc(105);
  raw.write('e445a52e51cb9a1dbddb7fd34ee661ee',0,'hex');
  raw.writeBigUInt64LE(12345n,56);
  raw[64] = 1;
  raw.writeBigUInt64LE(1780000000n,97);
  const programId = fixture.spec.curve;
  const tx = {transaction:{message:{instructions:[{programId}]}},meta:{err:null,
    preTokenBalances:[],postTokenBalances:[{mint:sol,uiTokenAmount:{decimals:'9'}}],
    innerInstructions:[{index:'0',instructions:[{programId,stackHeight:'2',data:fixture.encode58(raw)}]}]}};
  const [trade] = trades(tx,sol);
  const [old] = fixture.pumpTrades(tx,sol);
  assert.equal(trade.quantity,old.coin_amount);
  assert.equal(trade.ms,old.time*1000);
  assert.equal(trade.side.toLowerCase(),old.side);
  assert.equal(trades(tx,fixture.spec.amm).length,0);
});

test('service refusal pauses remaining calls', async () => {
  let calls = 0;
  setNativeFetch(async () => { calls++; return new Response('',{status:403}); });
  await assert.rejects(lookup('polymarket',address));
  assert.equal(calls,1);
});
