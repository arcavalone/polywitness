import assert from 'node:assert/strict';
import {registerHooks} from 'node:module';
import test from 'node:test';
import {parseReply} from '../src/data/common.ts';
import {
  categories, leaderboardUrl, normalizeLeaderboard, sampleLeaderboard,
  filterLeaderboard, rankWatchlist,
} from '../src/insights/discovery.mjs';

// Match the data reader tests' resolution of Metro imports.
registerHooks({
  resolve(specifier, context, resolve) {
    return resolve(specifier.startsWith('./') && !specifier.endsWith('.ts') ? specifier + '.ts' : specifier, context);
  },
});
globalThis.fetch = () => { throw Error('Offline only'); };
const {sample,validate} = await import('../src/data.ts');
const query = {period:'week',category:'overall',sort:'pnl',limit:5};
const address = i => '0x' + i.toString(16).padStart(40,'0');
const a = address(1010), b = address(1011), c = address(1012);
const trader = {rank:1,user_id:a,user_name:'Otter',pnl:42,volume:40.5};
const reply = (data,pagination) => ({
  data,pagination:{limit:5,offset:0,has_more:false,next_cursor:null,...pagination},
});

test('F9 combo rankings stay usable without inventing volume',()=>{
  const board=normalizeLeaderboard(reply([trader,{...trader,user_id:b,rank:2,pnl:30,volume:undefined}]),
    {...query,category:'combos'});
  assert.equal(board.rows.length,2);
  assert.ok(board.rows.every(row=>!Object.hasOwn(row,'volume')));
  assert.equal(filterLeaderboard(board,{minPnl:40}).rows.length,1);
  assert.equal(filterLeaderboard(board,{minVolume:10}).rows.length,0);
  assert.equal(filterLeaderboard(board,{maxVolume:100}).rows.length,0);
});

test('strict first-page URL has no search, wallet, profile or other input', () => {
  assert.equal(leaderboardUrl({...query,sort:'volume',category:'sports',limit:25,wallet:a,search:'x'}),
    'https://data-api.polymarket.com/v2/leaderboard?time_period=week&category=sports&sort_by=VOLUME&limit=25');
  for (const period of ['day','week','month','all']) {
    for (const category of categories) {
      assert.ok(leaderboardUrl({...query,period,category}).endsWith(
        'time_period='+period+'&category='+category+'&sort_by=PNL&limit=5'));
    }
  }
  for (const bad of [{period:'year'},{sort:'VOLUME'},{category:'overall&user=x'},
    {category:'combos',sort:'volume'},...[0,26,1.1,NaN,'5',null].map(limit => ({limit}))]) {
    assert.throws(() => leaderboardUrl({...query,...bad}));
    assert.throws(() => normalizeLeaderboard(reply([]),{...query,...bad}));
  }
});

test('native number strings, competition rank, units and display-only names survive local filters', () => {
  const raw = reply([
    {...trader,user_id:a.toUpperCase().replace('0X','0x'),profile_image:'ignored',verified:true},
    {...trader,user_id:b,user_name:' \u202eOtter ',volume:21},
    {...trader,user_id:c,user_name:a,rank:3,volume:100,pnl:-4.25},
  ],{has_more:true,next_cursor:'local'});
  const board = normalizeLeaderboard(parseReply(JSON.stringify(raw)),query);
  assert.deepEqual(board.rows[0],{address:a,rank:1,name:'Otter',volume:40.5,pnl:42});
  assert.deepEqual(board.rows.map(r => r.rank),[1,1,3]);
  assert.equal(board.rows[1].name,'Otter');
  assert.ok(board.hasMore && board.partial && !board.demo);
  assert.equal(board.excluded,0);
  for (const filter of [{search:a},{wallet:a},{minVolume:40.5,search:'oTT'}])
    assert.deepEqual(filterLeaderboard(board,filter).rows,[board.rows[0]]);
  const filtered = filterLeaderboard(board,{minVolume:100});
  assert.equal(filtered.rows[0].rank,3);
  assert.equal(filtered.rows[0].pnl,-4.25);
  assert.equal(filtered.filtered,2);
  assert.equal(board.rows.length,3);
  assert.throws(() => filterLeaderboard(board,{minVolume:-1}));
  assert.throws(() => filterLeaderboard(board,{minVolume:NaN}));
  assert.throws(() => filterLeaderboard(board,{search:'x'.repeat(121)}));
});

test('rejects malformed envelopes, by-user standings and pagination mismatches', () => {
  for (const bad of [null,[],{data:trader},{data:[]},reply(Array(6).fill(trader)),
    reply([],{has_more:true,next_cursor:'more'}),reply([],{next_cursor:'stale'}),
    ...[{limit:'5.0'},{limit:25},{offset:1},{has_more:'false'},{has_more:true},
      {has_more:true,next_cursor:'x'.repeat(2049)}].map(p => reply([trader],p))])
    assert.throws(() => normalizeLeaderboard(bad,query));
  assert.deepEqual(normalizeLeaderboard(reply([]),query),
    {rows:[],query,demo:false,received:0,excluded:0,filtered:0,partial:false,hasMore:false});
});

test('bad rows are counted separately and never promote later traders', () => {
  for (const bad of [{user_id:'Sample A'},{user_id:a},{rank:0},{rank:1.1},{rank:'1e0'},
    {rank:3},{pnl:42},{pnl:'1e999'},{pnl:'-2e-999'},{pnl:''},{pnl:Infinity},{pnl:true},
    {volume:null},{volume:-1},{volume:'0x12'},{pnl:43}]) {
    const board = normalizeLeaderboard(reply([trader,{...trader,user_id:b,rank:2,pnl:0,...bad},
      {...trader,rank:3,user_id:c,user_name:null,pnl:-1}]),query);
    assert.equal(board.excluded,1);
    assert.ok(board.partial && !board.hasMore);
    assert.deepEqual(board.rows.map(w => w.rank),[1,3]);
    const filtered = filterLeaderboard(board,{wallet:c});
    assert.deepEqual([filtered.received,filtered.excluded,filtered.filtered,filtered.rows.length],[3,1,1,1]);
  }
  const vol = normalizeLeaderboard(reply([trader,{...trader,user_id:b,volume:'4.05e1',pnl:-20}]),
    {...query,sort:'volume'});
  assert.deepEqual(vol.rows.map(w => w.rank),[1,1]);
  const noSkip = normalizeLeaderboard(reply([trader,{...trader,user_id:b},
    {...trader,user_id:c,pnl:30,rank:2}]),query);
  assert.equal(noSkip.excluded,1);
});

test('rank by gain sensitivity without changing the cohort or calling a positive interval a win',()=>{
  const a=sample('polymarket'),b=sample('polymarket',true);
  a.series.week=[0,10,-2,15];b.series.week=[0,2,4,6];
  const q={site:'polymarket',period:'week',demo:true,sort:'withoutBest'};
  const ranks=rankWatchlist([a,b],q).rows;
  assert.deepEqual(ranks.map(r=>[r.rank,r.withoutBest,r.up,r.down,r.recoveredAt]),[[1,4,3,0,null],[2,-2,2,1,3]]);
  assert.equal(rankWatchlist([a,b],{...q,minUp:75}).rows.length,1);
  assert.equal(rankWatchlist([a,b],{...q,withoutBest:true}).rows.length,1);
  assert.throws(()=>rankWatchlist([a,b],{...q,minUp:110}));
  const page=sampleLeaderboard(query);
  assert.equal(filterLeaderboard(page,{minPnl:0,maxVolume:1000}).rows.length,1);
  assert.throws(()=>filterLeaderboard(page,{minVolume:10,maxVolume:5}));
});

test('rank the displayed cents and distinguish out-of-step saved examples',()=>{
  const a=sample('polymarket'),b=sample('polymarket',true);
  a.series.week=[0,1.005];b.series.week=[0,1.002];
  const q={site:'polymarket',period:'week',demo:true,sort:'change'};
  const rank=rankWatchlist([a,b],q);
  assert.deepEqual(rank.rows.map(r=>[r.rank,r.change]),[[1,1.01],[2,1]]);
  a.asOf+=86400000;
  assert.match(rankWatchlist([a,b],q).reason,/Open Birch/);
});
test('samples link only to Cedar and Birch, with distinct sort order and realized all-time figures', () => {
  const cedar = sample('polymarket'), birch = sample('polymarket',true);
  for (const period of ['day','week','month','all']) {
    const board = sampleLeaderboard({...query,period});
    assert.ok(board.demo && !board.partial);
    for (const [i,w] of [cedar,birch].entries()) {
      const row = board.rows[i], points = w.series[period];
      assert.equal(row.name,w.name);
      assert.equal(row.address,w.address);
      assert.equal(validate(w.site,row.address),false);
      assert.equal(row.pnl,period === 'all' ? [130,-52][i] : points.at(-1)-points[0]);
    }
  }
  const first = sampleLeaderboard({...query,sort:'volume',limit:1});
  assert.ok(first.partial && first.hasMore);
  assert.equal(first.rows[0].name,'Birch');
  assert.equal(filterLeaderboard(first,{wallet:'Sample B'}).rows.length,1);
  assert.throws(() => sampleLeaderboard({...query,category:'sports'}));
});

const watch = {site:'polymarket',period:'week',demo:false,sort:'change'};
const hour = 3600000, day = 24*hour;
const times = Array.from({length:8},(_,i) => Date.UTC(2026,5,1+i));
test('midnight grids and aligned partial days work without accepting missing dates',()=>{
  for(const [period,count] of [['day',1],['week',7],['month',30]]) {
    const grid=Array.from({length:count+1},(_,i)=>times[0]+i*day);
    for(const h of [0,1,12,15,23]) {
      for (const partial of h?[false,true]:[false]) {
        const asOf=grid.at(-1)+h*hour;
        const series=partial?[...grid,asOf]:grid;
        const wallet=(address,dates)=>({...snapshot(address,[1,2]),asOf,
          series:{[period]:dates.map((_,i)=>i)},seriesTimes:{[period]:dates}});
        const rank=dates=>rankWatchlist([wallet(a,series),wallet(b,dates)],{...watch,period});
        assert.equal(rank(series).rows.length,2);
        if(partial){
          assert.equal(rank(grid).rows.length,0);
          const missing=[...grid.slice(0,-1),asOf];
          assert.equal(rankWatchlist([wallet(a,missing),wallet(b,missing)],{...watch,period}).rows.length,0);
        }
        if(count>1)assert.equal(rank(series.filter((_,i)=>i!==1)).rows.length,0);
      }
    }
  }
});
function snapshot(address,values,offset=0) {
  return {...sample('polymarket'),demo:false,address,name:'Group',
    asOf:times.at(-1)+offset,value:values.at(-1),series:{week:values},
    seriesTimes:{week:times.map(t => t+offset)}};
}
const gain = snapshot(a,[0,30,-10,7,3,0,0,20]);
const tied = snapshot(b,[10,8,15,13,19,23,29,30.003],hour);
const loss = snapshot(c,[0,0,0,0,0,0,0,-1]);

test('rank on displayed USD, chronological drawdown and competition ties before filtering', () => {
  const saved = [loss,tied,gain];
  const board = rankWatchlist(saved,watch);
  assert.deepEqual(board.rows.map(r => [r.wallet.address,r.rank,r.change,r.drawdown,r.points]),
    [[a,1,20,40,8],[b,1,20,2,8],[c,3,-1,1,8]]);
  assert.equal(board.excluded,0);
  assert.equal(board.reason,'');
  assert.deepEqual(saved,[loss,tied,gain]);
  const safe = rankWatchlist(saved,{...watch,sort:'drawdown',maxDrawdown:2,minChange:20});
  assert.equal(safe.filtered,2);
  assert.equal(safe.rows[0].rank,2);
  assert.equal(safe.rows[0].wallet,tied);
  assert.equal(rankWatchlist(saved,{...watch,search:c}).rows[0].rank,3);
  assert.deepEqual(rankWatchlist(saved.reverse(),watch),board);
  assert.throws(() => rankWatchlist(saved,{...watch,maxDrawdown:-1}));
  assert.throws(() => rankWatchlist(saved,{...watch,sort:'name'}));
  assert.throws(() => rankWatchlist(Array(31).fill(gain),watch));
});

test('site and source isolate cohorts, unsupported SOL balances and singletons get no rank', () => {
  for (const site of ['polymarket','hyperliquid']) {
    const saved = [gain,tied,sample('polymarket'),sample('polymarket',true),
      sample('hyperliquid'),sample('hyperliquid',true)];
    const board = rankWatchlist(saved,{...watch,site,demo:true});
    assert.equal(board.received,2);
    assert.deepEqual(board.rows.map(r => [r.wallet.name,r.change]),[['Cedar',115],['Birch',-49]]);
    assert.ok(board.rows.every(r => r.wallet.site === site && r.wallet.demo));
    assert.equal(rankWatchlist(saved,watch).received,2);
  }
  assert.equal(rankWatchlist([gain],watch).rows.length,0);
  const balance = rankWatchlist([sample('pumpfun'),sample('pumpfun',true)],{...watch,site:'pumpfun',demo:true});
  assert.equal(balance.rows.length,0);
  assert.match(balance.reason,/SOL/);
});

test('malformed, partial, duplicate, undated, stale and incompatible histories are left out', () => {
  for (const invalid of [{failedParts:['Activity']},{value:null},{seriesTimes:undefined},
    {address:'Sample A'},{unit:'SOL'},{metric:'Account value'},{series:{week:[1]}},{series:{week:times.map(() => NaN)}},
    {asOf:times.at(-1)+hour+1},{asOf:times.at(-1)-1},{asOf:times.at(-1)+2*day},
    {seriesTimes:{week:[0,...times.slice(1)]}},
    {seriesTimes:{week:times.slice(1)}},
    {seriesTimes:{week:[times[1],...times.slice(1)]}},
    {seriesTimes:{week:[times[0],times[1]-2*hour,...times.slice(2)]}},
    {seriesTimes:{week:times.map(t => t-2*hour)}},
    {seriesTimes:{week:times.map((t,i) => t+(7-i)*hour*2)}}]) {
    const board = rankWatchlist([gain,tied,{...loss,...invalid}],watch);
    assert.equal(board.rows.length,2);
    assert.equal(board.excluded,1);
    assert.ok(board.reason);
    assert.equal(rankWatchlist([gain,{...loss,...invalid}],watch).rows.length,0);
  }
  assert.equal(rankWatchlist([gain,tied,loss,loss],watch).excluded,2);
});

test('grid matching is pairwise, all-time compares only aligned windows', () => {
  const saved = [snapshot(c,loss.series.week,-hour),gain,tied];
  const board = rankWatchlist(saved,watch);
  assert.deepEqual(board.rows.map(r => r.wallet.address),[a,b]);
  const all = saved.map(w => ({...w,series:{all:w.series.week},seriesTimes:{all:w.seriesTimes.week}}));
  assert.equal(rankWatchlist(all,{...watch,period:'all'}).rows.length,2);
  const short = {...all[2],series:{all:all[2].series.all.slice(1)},
    seriesTimes:{all:all[2].seriesTimes.all.slice(1)}};
  assert.equal(rankWatchlist([all[1],short],{...watch,period:'all'}).rows.length,0);
});
