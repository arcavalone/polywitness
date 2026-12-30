import test from 'node:test';
import assert from 'node:assert/strict';
import {registerHooks} from 'node:module';

registerHooks({resolve(specifier,ctx,resolve){
  return resolve(specifier.endsWith('data/common')?specifier+'.ts':specifier,ctx);
}});
globalThis.window={location:new URL('http://127.0.0.1:18718/insights')};
globalThis.document={};
const {covered,recorded,localRoute,localTransport,otherWallet,otherPage,getMode,catalogue}=await import('../src/insights/desktop.ts');

let received;
function serve(obj, status=200){
  globalThis.fetch=async(path,init)=>{
    received={path,init};
    const text=JSON.stringify(obj);
    const r=new Response(text,{status,headers:{'content-length':String(text.length)}});
    Object.defineProperty(r,'url',{value:new URL(path,window.location.href).href});
    return r;
  };
}
const api='https://data-api.polymarket.com/v2/';
const id='0x'+'b'.repeat(40);
const signal=new AbortController().signal;
test('desktop market reads accept only the fixed public URL',async()=>{
  const {marketUrl}=await import('../src/insights/markets.mjs');
  assert.deepEqual(localRoute(marketUrl),{path:'/api/insights/markets'});
  assert.throws(()=>localRoute(marketUrl+'&limit=10'));
});
test('F1 a saved long trade price does not discard the whole replay sample',async()=>{
  const {loadedOrders}=await import('../src/insights/batch.ts');
  const activity=['0.4985714285714286','0.50'].map((price,i)=>({id:String(i),ms:1500+i,
    replay:{asset:'1',side:'buy',shares:i?'10':'7',price}}));
  assert.deepEqual(loadedOrders({site:'polymarket',demo:false,asOf:2000,activity}).map(r=>r.price),
    ['0.498571428571','0.5']);
});

test('legacy boundary prices exclude only their trades and report the omissions',async()=>{
  const {loadedOrders}=await import('../src/insights/batch.ts');
  let skipped=0;
  const read=(prices,shares='7')=>loadedOrders({site:'polymarket',demo:false,asOf:2000,
    activity:prices.map((price,i)=>({id:String(i),ms:1500+i,replay:{asset:'1',side:'buy',shares,price}}))},()=>skipped++);
  const rows=read(['0.9999999999999999','0.00000000000001','0.5','0.0000000000005','0.9999999999994']);
  assert.deepEqual(rows.map(r=>r.price),['0.5','0.000000000001','0.999999999999']);
  assert.equal(skipped,2);
  assert.deepEqual(read(['1e-18','0.9999999999995']),[]);
  assert.equal(skipped,4);
  assert.ok(rows.every(r=>r.shares==='7'));
  for(const bad of ['1.0000000000001','bad','-0.0000000000001'])assert.throws(()=>read([bad]),/Unsupported/);
  assert.throws(()=>read(['0.9999999999999999'],'1.0000000000001'),/Unsupported/);
});

test('a repeated trade across pages or contradictory token mapping cannot increase exposure',async()=>{
  const {loadedOrders,walletHistory}=await import('../src/insights/batch.ts');
  const row={id:'0',ms:1500,replay:{asset:'1',side:'buy',shares:'5',price:'0.55',condition:'0x'+'1'.repeat(64)}};
  const wallet={site:'polymarket',demo:false,asOf:10000,activity:[row,
    {...row,id:'1',replay:{...row.replay,shares:'5.000',price:'0.5500'}}]};
  assert.throws(()=>loadedOrders(wallet),/Indistinguishable/);
  await assert.rejects(walletHistory(wallet,false,0,signal),/Indistinguishable/);
  wallet.activity[1].ms++;
  assert.equal(loadedOrders(wallet).length,2);
  wallet.activity[1].replay.condition='0x'+'a'.repeat(64);
  assert.throws(()=>loadedOrders(wallet),/conflicting/);
});
test('a portfolio built from loaded trades uses only valid, covered journal points',async()=>{
  const {walletHistory}=await import('../src/insights/batch.ts');
  const {runPortfolio}=await import('../src/insights/portfolio.mjs');
  const w={site:'polymarket',demo:false,asOf:10000,activity:[{id:'a',ms:1500,
    replay:{asset:'1',shares:'5',price:'0.55',side:'buy'}}]};
  const reads=[];
  globalThis.fetch=async path=>{
    reads.push(path);
    const t=Number(new URL(path,window.location.href).searchParams.get('t'));
    serve(path.includes('health')?{source:'recording',first_ms:1000,last_ms:2000}:
      path.includes('markets')?{assets:{1:{title:'Sample'}}}:
        {state:'ok',asset:'1',t,bids:[],asks:[[0.55,6]]});
    const handler=globalThis.fetch;
    globalThis.fetch=load;
    return handler(path);
  };
  const load=globalThis.fetch;
  const data=await walletHistory(w,false,100,signal);
  assert.equal(reads.length,4);
  const result=runPortfolio(data,{cash:'100',marketCap:'10',orderCap:'10',sizing:'percent',
    size:'100',fees:'bps',bps:'0'});
  assert.equal(result.endingCash,'97.25');
  const cancelled=AbortSignal.abort();
  await assert.rejects(()=>walletHistory(w,false,100,cancelled));
  await assert.rejects(()=>walletHistory({...w,demo:true},false,100,signal));
});
test('named recordings verify both instants and require one unambiguous match',async()=>{
  const {recordings,outcomes,matchRecording}=await import('../src/insights/desktop.ts');
  serve({demo:false,tape:false,library:true});
  assert.equal((await getMode(signal)).library,true);
  serve({demo:true,tape:false,library:true});
  assert.equal((await getMode(signal)).library,undefined);
  const range={first:10,last:40};
  serve({recordings:[{alias:'rain',status:'ok',count:1,...range}]});
  assert.equal((await recordings(signal))[0].info.first,10);
  await assert.rejects(outcomes('../rain',signal));
  serve({...range,assets:[{id:'7',label:'Rain'}]});
  const c=await outcomes('rain',signal);
  const echo={asset:'7',t:10,arrival:20,status:'unique',matches:['rain'],unavailable:[]};
  serve(echo);
  assert.equal(await matchRecording('7',10,10,signal),'rain');
  for(const bad of [{arrival:11},{matches:['a','b']},{unavailable:['b']},{status:'none'},{status:'ambiguous'}]){
    serve({...echo,...bad});
    await assert.rejects(matchRecording('7',10,10,signal));
  }
  serve({asset:'7',t:20,state:'ok',bids:[[0.3,3]],asks:[[0.4,2]]});
  assert.equal((await recorded(c,'7',10,10,signal,'rain')).t,20);
  assert.equal(received.path,'/api/insights/library/book?alias=rain&asset=7&t=10&delay=10');
  await assert.rejects(recorded(c,'7',10,11,signal,'rain'),/No reliable book/);
  serve({},409);
  await assert.rejects(recorded(c,'7',10,10,signal,'rain'),/No reliable book/);
});
test('map only fixed reads, opaque cursor, wallet in header and no cross-origin redirect',async()=>{
  serve({data:[]});
  const answer=await localTransport(api+'activity?user='+id+'&cursor=a%2Fb');
  assert.deepEqual(await answer.json(),{data:[]});
  assert.equal(received.path,'/api/insights/activity?cursor=a%2Fb');
  assert.equal(received.init.headers['X-Wallet'],id);
  assert.equal(received.init.headers['X-Polywitness'],'insights');
  assert.equal(received.init.redirect,'error');
  assert.equal(received.init.credentials,'omit');
  assert.throws(()=>localRoute(api+'unlisted'));
  assert.throws(()=>localRoute('/activity'));
  assert.throws(()=>localRoute(api+'user-stats?user=invalid'));
  assert.throws(()=>localRoute(api.replace('data-api.','')+'leaderboard'));
  await assert.rejects(localTransport(api+'leaderboard',{method:'POST'}));
});
test('desktop replay validates both timestamps, outcome and state',async()=>{
  serve({demo:false,tape:true});
  assert.deepEqual(await getMode(signal),{demo:false,tape:true});
  const c={assets:[{id:'1',label:'Example'}],first:10,last:50};
  assert.equal(covered(c,'1',20,30),50);
  assert.throws(()=>covered(c,'2',20,1));
  assert.throws(()=>covered(c,'1',0,30));
  assert.throws(()=>covered(c,'1',20,31));
  const frame={asset:'1',state:'ok',t:50,bids:[[0.35,1]],asks:[[0.4,10]],reasons:[],meta:{site:'sample'}};
  serve(frame);
  const b=await recorded(c,'1',20,30,signal);
  assert.equal(received.path,'/api/tape/book_at?asset=1&t=50&levels=10000');
  assert.equal(b.asks[0][0],'0.4');
  for(const reason of ['recorder_busy','recorder_deadline']) {
    serve({state:'unavailable',reason,t:50});
    await assert.rejects(recorded(c,'1',20,30,signal),/busy/);
  }
  for(const bad of [{asset:'2'},{asset:undefined},{state:'gap'},{t:49},{reason:'gap'},{reasons:['dirty']}]) {
    serve({...frame,...bad});
    await assert.rejects(recorded(c,'1',20,30,signal));
  }
  serve({source:'live'});
  await assert.rejects(catalogue(signal));
});
test('desktop adapters reject mismatched wallets and convert seconds to milliseconds',async()=>{
  const points=[[10,4],[20,9]];
  const reply={address:id,periods:{all:{pnl:9,volume:20}},series:{week:{points},all:{points}},value:80};
  serve(reply);
  const wallet=await otherWallet('hyperliquid',id,signal);
  assert.deepEqual(wallet.seriesTimes.week,[10000,20000]);
  assert.equal(wallet.value,9);
  assert.deepEqual(wallet.failedParts,['day','month']);
  serve({...reply,address:'another'});
  await assert.rejects(otherWallet('hyperliquid',id,signal));
});

test('a partial scan and a capped page preserve their limitations',async()=>{
  const w={address:id,activity:[],notes:[],site:'pumpfun'};
  serve({rows:[],read:0,unread:3,failed:0,next:null});
  const scan=await otherPage(w,signal);
  assert.match(scan.notes.join(' '),/Unreadable 3/);
  serve({rows:[],read:4,unread:0,failed:1,next:null});
  const next=await otherPage(scan,signal);
  assert.equal(next.notes.filter(n=>n.startsWith('Latest scan')).length,1);
  assert.match(next.notes.join(' '),/checked 5.*failed 1/);
  assert.match(next.notes.join(' '),/could not be read/);
  serve({rows:[],read:-1,unread:0,failed:0,next:null});
  await assert.rejects(otherPage(w,signal),/how many/);
  serve({rows:[],capped:true,next:null});
  const cap=await otherPage({...w,site:'hyperliquid'},signal);
  assert.match(cap.notes.join(' '),/2,000 fills/);
});
