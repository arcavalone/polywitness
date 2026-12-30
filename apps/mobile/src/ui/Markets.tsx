import React,{useEffect,useRef,useState} from 'react';
import {View} from 'react-native';
import {Star} from 'lucide-react-native';
import {marketUrl,normalizeMarkets,orderMarkets,sampleMarkets,marketActivity,type MarketBoard,type MarketOrder} from '../insights/markets.mjs';
import {priceDifference,screenMarkets,type Level,type Signal} from '../insights/marketSignals.mjs';
import {SignalFilters} from './SignalFilters';
import {read,usd} from '../data/common';
import {Choices,Panel,Rule,T,Tap,s,useColors} from './controls';
import {Action,asTime,DataLine,ink,Labeled,Link,Pair,Problem,Subhead} from './layout';
import type {MainProps} from './index';
import type {Wallet} from '../types';

function print(n:number|null,signed=false){
  if(n===null)return 'Unknown';
  return (signed&&n>0?'+':'')+Number((n*100).toFixed(2))+'¢';
}

function dollars(n:number){
  return usd(n).replace(/\d(?=(?:\d{3})+\.)/g,'$&,');
}

function Largest({app,demo,select}:{app:MainProps;demo:boolean;select:(w:Wallet)=>void}){
  const wallets=app.saved.filter(w=>w.demo===demo&&w.site==='polymarket');
  const rows=wallets.flatMap(w=>w.activity.flatMap(r=>{
    const f=r.replay;
    const size=Number(f?.shares),p=Number(f?.price);
    if(!f||!r.ms||r.ms>w.asOf||!Number.isFinite(size)||size<=0||!(p>0&&p<1))return [];
    return [{wallet:w,title:r.title,when:r.ms,usd:size*p,side:f.side}];
  })).sort((a,b)=>b.usd-a.usd);
  return <Panel>
    <Subhead title="Largest observed trades" detail={'From '+rows.length+' priced '+(rows.length===1?'fill':'fills')+' across '+wallets.length+' saved '+(demo?'sample':'public')+(wallets.length===1?' wallet.':' wallets.')+' Coverage differs by wallet.'}/>
    {rows.slice(0,5).map((r,i)=><Tap key={i} style={{alignItems:'stretch',gap:5}} onPress={()=>select(r.wallet)}>
      <DataLine label={r.wallet.name+' · '+r.side} value={dollars(r.usd)}/>
      <T numberOfLines={2}>{r.title}</T><T small>{asTime(r.when)}</T>
    </Tap>)}
    <T small>{rows.length?'Gross size before fees. Only loaded activity is included.':'Save a wallet with priced Polymarket trades to see its largest fills.'}</T>
  </Panel>;
}

export function Markets({app,select}:{app:MainProps;select:(w:Wallet)=>void}){
  const c=useColors();
  const [demo,sample]=useState(true);
  const [view,order]=useState<MarketOrder>('move');
  const [q,find]=useState('');
  const [pins,only]=useState(false);
  const [detail,expand]=useState('');
  const [watched,restrict]=useState(false);
  const [floor,limit]=useState('');
  const [screening,showSignals]=useState(false);
  const [signal,setSignal]=useState<Signal>();
  const [cents,edit]=useState('60');
  const [direction,setDirection]=useState<Level['direction']>('above');
  const [page,setPage]=useState<MarketBoard>();
  const [busy,wait]=useState(false),[err,warn]=useState('');
  const current=useRef<AbortController|null>(null);
  const prefix=demo?'sample:':'public:';
  const saved=app.study.markets??[];
  const ids=saved.filter(k=>k.startsWith(prefix)).map(k=>k.slice(prefix.length));
  const board=demo?sampleMarkets():page;
  const valid=!floor||/^\d{1,13}(\.\d{0,2})?$/.test(floor);
  const matches=board?marketActivity(board,app.saved,demo):undefined;
  const scope=board&&valid?orderMarkets(board,{view,search:q,minVolume:Number(floor),favorites:pins?ids:undefined})
    .filter(m=>!watched||!!matches?.get(m.id)?.length):[];
  const level=signal==='price'&&/^[1-9]\d?$/.test(cents)?{direction,cents:Number(cents)}:undefined;
  const results=board&&valid?screenMarkets(scope,board.at,level):undefined;
  const active=results?.checks.find(r=>r.key===signal);
  const rows=results?.rows.filter(m=>!signal||m.signals[signal]===true)??[];
  const filters=[pins?'Saved':'',watched?'Watchlist activity':'',view==='end'?'Calendar':'',
    q.trim(),floor?'Minimum $'+floor:''].filter(Boolean);
  const missing=board?ids.filter(k=>!board.rows.some(row=>row.id===k)):[];
  useEffect(()=>()=>{current.current?.abort();current.current=null;},[]);
  async function load(){
    if(demo||app.mode.demo||busy)return;
    const op=new AbortController();current.current=op;
    wait(true);warn('');setPage(undefined);
    try{
      const data=await read(marketUrl,op.signal,undefined,1000);
      if(current.current===op)setPage(normalizeMarkets(data,Date.now()));
    }catch{
      if(current.current===op)warn('Market data unavailable. Try again later.');
    }finally{
      if(current.current===op){wait(false);current.current=null;}
    }
  }
  function toggle(id:string){
    const k=prefix+id;
    app.onStudy(s=>{
      const marks=s.markets??[];
      return {...s,markets:marks.includes(k)?marks.filter(v=>v!==k):marks.length<50?[...marks,k]:marks};
    });
  }
  return <Pair left={<>
    <Panel>
      <Subhead title={screening?'Market signals':'Market activity'} detail={screening?
        [demo?'Sample':'Polymarket',scope.length+' in scope',...filters].join(' · '):
        'Prices refer to the first outcome. Change is the move over one day.'}/>
      {results&&<Tap accessibilityState={{expanded:screening}} style={{backgroundColor:c.chosen}}
        onPress={()=>{showSignals(!screening);setSignal(undefined);}}>
        <T style={s.strong} tone="blue">{screening?'Close signal filters':'Show signal filters'}</T>
      </Tap>}
      {screening&&results?<SignalFilters checks={results.checks} signal={signal}
        choose={setSignal} cents={cents} edit={edit} direction={direction} setDirection={setDirection}/>:<>
      {!app.mode.demo&&<Choices options={[[ 'sample','Samples' ],['public','Polymarket']]} value={demo?'sample':'public'}
        change={v=>{current.current?.abort();current.current=null;sample(v==='sample');wait(false);warn('');setPage(undefined);}}/>}
      {!demo&&<Action label={busy?'Reading markets…':page?'Refresh markets':'Load markets'} onPress={()=>void load()} disabled={busy}/>}
      <Problem text={err}/>
      <Choices options={[[ 'move','Biggest moves' ],['volume','Volume'],['spread','Spread'],['end','Calendar']]} value={view} change={order}/>
      <Choices options={[[ 'all','All markets' ],['star','Saved ('+ids.length+')']]} value={pins?'star':'all'} change={v=>only(v==='star')}/>
      <Choices options={[[ 'any','Any wallet' ],['watch','Watchlist activity']]} value={watched?'watch':'any'} change={v=>restrict(v==='watch')}/>
      {watched&&<T small>Matches require a condition ID in saved wallet activity. A market outside the loaded page cannot appear.</T>}
      <Labeled label="Search questions" placeholder="Filter these markets" maxLength={120} value={q} onChangeText={find}/>
      <Labeled label="Minimum 24h volume in USD" value={floor} onChangeText={limit} keyboardType="decimal-pad" placeholder="Any"/>
      {!valid&&<Problem text="Enter a nonnegative amount with up to two decimals."/>}
      {(!!q||!!floor||pins||watched)&&<Link label="Reset market filters" onPress={()=>{find('');limit('');only(false);restrict(false);}}/>}
      </>}
      {saved.length>=50&&<T small>All 50 saved places are in use. Remove a star before adding another.</T>}
      {pins&&missing.map(id=><Link key={id} label={'Remove unavailable '+id.slice(0,10)+'…'} onPress={()=>toggle(id)}/>)}
    </Panel>
    {!screening&&<Largest app={app} demo={demo} select={select}/>}
  </>} right={<Panel>
    <Subhead title={active?.label??(view==='end'?'Scheduled market ends':'Market overview')} detail={board?
      (demo?'Sample · ':'Polymarket · ')+asTime(board.at)+' · '+rows.length+' shown of '+board.received+' · '+board.excluded+' excluded':
      'Read one page of up to 50 active markets.'}/>
    {active&&<>
      <T>{active.rule}</T>
      <T accessibilityLiveRegion="polite" small>{active.matched} matched · {active.known-active.matched} outside the rule · {scope.length-active.known} unknown</T>
    </>}
    <T small>{view==='end'?'Only upcoming end times on this page. Settlement can happen later.':
      'The bar shows the size of a daily move on a 0–100¢ scale. Missing data stays unknown.'}</T>
    {rows.map(row=>{
      const star=ids.includes(row.id);
      const fills=matches?.get(row.id)??[];
      const opened=detail===prefix+row.id;
      const flags=results?.checks.filter(r=>r.key!=='overlap'&&row.signals[r.key])??[];
      return <View key={row.id} style={{gap:6}}>
        <Rule/>
        <View style={s.row}>
          <T selectable style={[s.grow,s.strong]}>{row.title}</T>
          <Tap accessibilityLabel={(star?'Unsave ':'Save ')+row.title} accessibilityState={{selected:star}}
            disabled={!star&&saved.length>=50} onPress={()=>toggle(row.id)}>
            <Star color={c.blue} fill={star?c.blue:'transparent'} size={19}/>
          </Tap>
        </View>
        <View style={s.split}><T>{row.outcome+' '+print(row.price)}</T>
          <T style={s.strong} tone={ink(row.move)}>{print(row.move,true)}</T></View>
        {view!=='end'&&row.move!==null&&<View style={{height:5,borderRadius:3,backgroundColor:c.raised}}>
          <View style={{height:5,borderRadius:3,width:`${Math.abs(row.move)*100}%`,backgroundColor:c[ink(row.move)]}}/>
        </View>}
        <T small>24h volume {row.volume===null?'unknown':dollars(row.volume)} · Spread {print(row.spread)}</T>
        <T small>{row.end===null?'No end time':(row.overdue?'Past scheduled end · ':'Scheduled end · ')+asTime(row.end)}</T>
        {screening&&flags.length>0&&<T small tone="blue" style={s.strong}>{flags.map(r=>r.label).join(' · ')}</T>}
        {(screening||opened)&&<>
          <DataLine label="1h change" value={print(row.hour,true)}/>
          <DataLine label="Preceding 23h estimate" value={print(priceDifference(row.move,row.hour),true)}/>
          <DataLine label="7d daily mean" value={row.signals.pace===null||row.week===null?'Unknown':dollars(row.week/7)}/>
        </>}
        <Tap accessibilityState={{expanded:opened}} accessibilityLabel={(opened?'Hide details for ':'Show details for ')+row.title}
          style={s.split} onPress={()=>expand(opened?'':prefix+row.id)}>
          <T tone="blue" style={s.strong}>{opened?'Hide details':'Market details'}</T>
          {!!fills.length&&<T small>{fills.length} saved {fills.length===1?'fill':'fills'}</T>}
        </Tap>
        {opened&&<>
          <T small selectable>{row.id}</T>
          <DataLine label="Liquidity" value={row.liquidity===null?'Unknown':dollars(row.liquidity)}/>
          <T style={s.strong}>Watchlist activity</T>
          <T small>{fills.length?(fills.length===1?'One fill':'Newest '+Math.min(5,fills.length)+' of '+fills.length+' fills')+' matched by condition ID. Values are before fees.':
            'No matching trades in saved activity through this observation. Other activity may be missing.'}</T>
          {fills.slice(0,5).map((r,i)=><Tap key={i} style={{alignItems:'stretch',gap:4}} onPress={()=>select(r.wallet)}>
            <DataLine label={r.wallet.name+' · '+r.side} value={r.size===null?'Unknown':dollars(r.size)}/>
            <T small>{r.detail} · {asTime(r.at)}</T>
            <T tone="blue">Open wallet</T>
          </Tap>)}
        </>}
      </View>;
    })}
    {results&&!rows.length&&<T>{signal==='price'&&!level?'Check the price level.':'No eligible markets in this selection.'}</T>}
  </Panel>}/>;
}
