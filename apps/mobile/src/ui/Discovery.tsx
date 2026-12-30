import React,{useEffect,useRef,useState} from 'react';
import {View} from 'react-native';
import {categories,filterLeaderboard,leaderboardUrl,normalizeLeaderboard,rankWatchlist,sampleLeaderboard,
  type Leaderboard,type LeaderboardQuery} from '../insights/discovery.mjs';
import {read,short} from '../data/common';
import type {MainProps} from './index';
import type {Period,Wallet} from '../types';
import {Choices,Panel,Rule,s,T,Tap,useColors} from './controls';
import {Action,asTime,ink,Labeled,Link,Pair,Problem,Reading,signed,Subhead,useWide} from './layout';
import {ChevronDown,ChevronUp,ListFilter} from 'lucide-react-native';
import {amount} from './history';
import {walletKey} from './wallets';
import {Markets} from './Markets';

type Pool='sample'|'venue'|'saved';
const windows:[Period,string][]=[['day','Day'],['week','Week'],['month','Month'],['all','All time']];
const volume=new Intl.NumberFormat('en-US',{maximumFractionDigits:2});
const starts={period:'week',category:'overall',sort:'pnl',limit:25} as const;
const poolNames:[Pool,string][]=[['sample','Sample'],['venue','Polymarket'],['saved','Watchlist']];
const check=(s:string)=>s==='' || /^\d{1,14}(\.\d{0,2})?$/.test(s);

type Props={app:MainProps;select:(w:Wallet)=>void;sample:(b:boolean)=>void;publicWallet:(address:string)=>void};
export function Discovery(props:Props){
  const [view,change]=useState<'wallets'|'markets'>('wallets');
  return <>
    <Choices options={[[ 'wallets','Traders' ],['markets','Markets']]} value={view} change={change}/>
    {view==='wallets'?<WalletDiscovery {...props}/>:<Markets app={props.app} select={props.select}/>}
  </>;
}
function WalletDiscovery({app,select,sample,publicWallet}:Props){
  const [pool,setPool]=useState<Pool>('sample');
  const wide=useWide();
  const c=useColors();
  const [showFilters,expand]=useState(false);
  const [query,setQuery]=useState<LeaderboardQuery>(starts);
  const [demo,setDemo]=useState(true);
  const [venue,setVenue]=useState<'polymarket'|'hyperliquid'>('polymarket');
  const [sort,order]=useState<'change'|'drawdown'|'withoutBest'>('change');
  const [search,find]=useState('');
  const [minimum,limit]=useState('');
  const [gain,setGain]=useState('');
  const [ceiling,setCeiling]=useState('');
  const [steady,setSteady]=useState(false);
  const [group,setGroup]=useState(0);
  const [data,setData]=useState<{page:Leaderboard;time:number}>();
  const [busy,waiting]=useState(false);
  const [error,fail]=useState('');
  const current=useRef<AbortController|null>(null);
  const saved=pool==='saved';
  useEffect(()=>()=>{current.current?.abort();current.current=null;},[]);
  function reset() {
    current.current?.abort();current.current=null;
    setData(undefined);fail('');waiting(false);
  }
  function update(change:Partial<LeaderboardQuery>){
    reset();setQuery({...query,...change});
  }
  async function load() {
    if(pool!=='venue'||app.mode.demo||busy)return;
    reset();
    const op=new AbortController();current.current=op;waiting(true);
    try {
      const result=await read(leaderboardUrl(query),op.signal,undefined,1000);
      if(current.current===op)setData({page:normalizeLeaderboard(result,query),time:Date.now()});
    }catch{
      if(current.current===op)fail('Could not read this board. Wait a minute and try again.');
    }finally{
      if(current.current===op){current.current=null;waiting(false);}
    }
  }
  const page=pool==='sample'?sampleLeaderboard(query):data?.page;
  const filtering=!!(search||minimum||ceiling||gain||steady);
  const valid=check(minimum)&&check(ceiling)&&check(gain)&&(!ceiling||
    (saved?Number(ceiling)<=100:Number(ceiling)>=Number(minimum)));
  const minPnl=gain?Number(gain):undefined;
  const matches=page&&valid&&!saved?filterLeaderboard(page,{search,minVolume:Number(minimum),
    minPnl,maxVolume:ceiling?Number(ceiling):undefined}):null;
  const groupRow=app.signals.groups.find(g=>g.id===group);
  const subset=groupRow?app.saved.filter(w=>groupRow.members.includes(walletKey(w))):app.saved;
  const ranked=saved&&valid?rankWatchlist(subset,{site:venue,demo,period:query.period,sort,search,
    minChange:minPnl,minUp:ceiling?Number(ceiling):undefined,withoutBest:steady,
    maxDrawdown:minimum?Number(minimum):undefined}):null;
  const both=app.saved.filter(w=>w.site==='polymarket'&&w.demo).length===2;
  function clearFilters(){find('');limit('');setCeiling('');setGain('');setSteady(false);}
  function choosePool(key:Pool) {
    reset();setPool(key);clearFilters();setGroup(0);
    setQuery({...starts,period:query.period});
  }
  const selector=<Choices options={poolNames} value={pool} change={choosePool}/>;
  if(pool==='venue'&&app.mode.demo)return <Panel>
    {selector}
    <Subhead title="Public rankings are off in this preview" detail="Compare Cedar and Birch using the sample board. No wallet lookup is needed."/>
    <Action label="View sample rankings" onPress={()=>choosePool('sample')}/>
  </Panel>;
  const controls=<Panel>
    {wide&&<Subhead title="Rank wallets"/>}
    {selector}
    {saved&&<>
      {app.mode.demo?<T small>Sample wallets only</T>:
        <Choices options={[['sample','Samples'],['real','Public wallets']]} value={demo?'sample':'real'}
          change={v=>{setGroup(0);setDemo(v==='sample');}}/>}
      <Choices options={[['polymarket','Polymarket'],['hyperliquid','Hyperliquid']]} value={venue} change={setVenue}/>
      {app.signals.groups.length>0&&<>
        <T small>Wallet group</T>
        <Choices options={[[String(0),'All saved'],...app.signals.groups.map(g=>[String(g.id),g.name] as [string,string])]}
          value={String(group)} change={g=>setGroup(Number(g))}/>
      </>}
    </>}
    <T small>Period</T>
    <Choices options={windows} value={query.period} change={period=>update({period})}/>
    {pool==='venue'&&<>
      <T small>Market category</T>
      <Choices options={categories.map(k=>[k,k[0].toUpperCase()+k.slice(1)])} value={query.category}
        change={category=>{update({category,sort:category==='combos'?'pnl':query.sort});limit('');setCeiling('');}}/>
    </>}
    {saved?<Choices options={[['change','Highest gain'],['drawdown','Smallest drop'],['withoutBest','Without best gain']]} value={sort} change={order}/>:
      query.category!=='combos'?<Choices options={[['pnl','Profit'],['volume','Share volume']]}
        value={query.sort} change={sort=>update({sort})}/>:<T small>Combos rank by profit only.</T>}
    {pool==='venue'&&<Action label={busy?'Loading…':data?'Refresh rankings':'Load rankings'}
      onPress={()=>void load()} disabled={busy}/>}
    <Problem text={error}/>
    <Rule/>
    {!wide&&<Tap accessibilityState={{expanded:showFilters}} onPress={()=>expand(!showFilters)}
      style={{...s.row,justifyContent:'flex-start',paddingHorizontal:3}}>
      <ListFilter size={18} color={c.blue}/>
      <T tone="blue" style={[s.grow,s.strong]}>{showFilters?'Hide filters':filtering?'Filters applied':'Filter wallets'}</T>
      {showFilters?<ChevronUp color={c.blue} size={18}/>:<ChevronDown color={c.blue} size={18}/>}
    </Tap>}
    {(wide||showFilters)&&<>
    <Labeled label="Filter by name or address" placeholder="Search these results" value={search} onChangeText={find} maxLength={120}/>
    {query.category!=='combos'&&<Labeled label={saved?'Maximum peak drop in USD':'Minimum shares traded'}
      placeholder="Any" value={minimum} onChangeText={limit} keyboardType="decimal-pad"/>}
    <Labeled label={saved?'Minimum gain in USD':'Minimum PnL in USD'} value={gain} onChangeText={setGain} placeholder="Any" keyboardType="decimal-pad"/>
    {query.category!=='combos'&&<Labeled label={saved?'Minimum rising intervals (%)':'Maximum shares traded'}
      value={ceiling} onChangeText={setCeiling} placeholder="Any" keyboardType="decimal-pad"/>}
    {saved&&<>
      <T small>After removing the largest interval gain</T>
      <Choices options={[[ 'all','Any result' ],['steady','Still positive']]} value={steady?'steady':'all'} change={v=>setSteady(v==='steady')}/>
    </>}
    {!valid&&<Problem text={saved?'Use positive amounts or zero with up to two decimals. Percentages stop at 100.':'Use positive amounts or zero with up to two decimals. Check the share range.'}/>}
    {filtering&&<Link label="Clear filters" onPress={clearFilters}/>}
    </>}
  </Panel>;
  const board=<Panel>
    <Subhead title={pool==='sample'?'Polymarket sample':'Polymarket'} detail={pool==='sample'?'Illustrative readings from May 11, 2026.':data?'Read '+asTime(data.time):'Up to 25 public traders per request.'}/>
    <T small>{query.period==='all'?'All-time realized PnL in USDC.':'Marked PnL in USDC, adjusted for transfers.'}
      {query.category!=='combos'?' Volume counts shares on both sides.':''}</T>
    {matches?<>
      <T small>{matches.rows.length} shown of {matches.received} received. {matches.hasMore?'More traders exist. ':''}
        {matches.excluded?matches.excluded+' invalid rows excluded.':''}</T>
      {matches.rows.map(r=><React.Fragment key={r.address}>
        <Rule/>
        <View style={s.row}>
          <T style={{width:32,fontWeight:'700'}}>{r.rank}</T>
          <View style={s.grow}>
            <T numberOfLines={2} style={s.strong}>{r.name}</T>
            <T small>{matches.demo?'Sample':short(r.address)}</T>
          </View>
          <View style={{maxWidth:'48%',alignItems:'flex-end'}}>
            <T style={s.strong} tone={ink(r.pnl)}>{signed(r.pnl)}</T>
            {r.volume!==undefined&&<T small>{volume.format(r.volume)} shares</T>}
          </View>
        </View>
        {!matches.demo&&<T small selectable>{r.address}</T>}
        <Tap disabled={app.busy} accessibilityLabel={(matches.demo?'Open sample ':'Look up ')+r.name}
          onPress={()=>matches.demo?sample(r.address==='Sample B'):publicWallet(r.address)}
          style={{backgroundColor:c.raised}}>
          <T tone="blue" style={s.strong}>{matches.demo?'Open '+r.name:'Look up wallet'}</T>
        </Tap>
      </React.Fragment>)}
      {!matches.rows.length&&<T>{matches.received?'No usable rows match these filters.':'The venue returned an empty board.'}</T>}
      {matches.demo&&!both&&<Link label="Save both samples" onPress={app.onExamples}/>}
      {matches.demo&&both&&<T small>Both sample wallets are on your watchlist.</T>}
    </>:<T>{page?'Check the filter above.':'Load the board to see the venue’s rankings. Selecting a wallet makes a separate lookup.'}</T>}
    <Rule/>
    <T small>Today’s leaders can leave out traders who stopped after losses. Rank alone cannot establish skill.</T>
  </Panel>;
  const list=<Panel>
    <Subhead title={groupRow?.name??'Saved wallets'} detail="Only comparable snapshots from this venue and period can rank together."/>
    {ranked&&<>
      <T small>{ranked.rows.length} shown of {ranked.received}. {ranked.excluded} excluded.</T>
      {!!ranked.reason&&<T>{ranked.reason}</T>}
      {ranked.rows.map(({wallet:w,rank,change,drawdown,points,up,withoutBest})=><React.Fragment key={walletKey(w)}>
        <Rule/>
        <Tap onPress={()=>select(w)} disabled={app.busy} style={{alignItems:'stretch',gap:6}}>
          <View style={s.split}>
            <T style={s.strong}>{rank}. {w.name}</T>
            <T style={s.strong} tone={ink(change)}>{signed(change)}</T>
          </View>
          <T small>{w.demo?'Sample':short(w.address)} / {asTime(w.asOf)}</T>
          <T small>Peak drop {amount(drawdown,'USD')} over {points} observations</T>
          <T small>{up} of {points-1} intervals rose · {signed(withoutBest)} without the best gain</T>
        </Tap>
      </React.Fragment>)}
      {ranked.filtered>0&&<T small>{ranked.filtered} hidden by filters. Ranks are assigned before filtering.</T>}
      {demo&&venue==='polymarket'&&!groupRow&&!both&&<Link label="Save both samples" onPress={app.onExamples}/>}
    </>}
  </Panel>;
  return <Pair left={controls} right={busy?<Reading label="Reading Polymarket rankings…"/>:saved?list:board} ratio={1.38}/>;
}
