import React,{useEffect,useRef,useState} from 'react';
import {Keyboard, View} from 'react-native';
import {catalogue,covered,recorded,recordings,outcomes,matchRecording,type Catalogue,type RecordingEntry} from '../insights/desktop';
import {parseSnapshot,selectBook,serializeSnapshot,simulateFill,demoRecording,compareSizes,type Scenario,
  type FillResult,type Snapshot} from '../insights/fills.mjs';
import type {Trade} from './Changes';
import type {Wallet} from '../types';
import {Archive} from './Archive';
import {Choices,Panel,Rule,s,T,Tap,useColors} from './controls';
import {Action,DataLine,Labeled,Link,Pair,Problem,Reading,Subhead,useWide} from './layout';
import {short} from '../data/common';

type Source='sample'|'recording'|'paste';
type Result={book:Snapshot;fill:FillResult;source:Source;alias?:string};
type Trial={delay:number;orders?:Scenario[];missing?:string};
const matchText = {
  insufficient: 'Could not fill the whole order',
  no_reference: 'Full fill without a reference price',
  at_or_better: 'Full fill at the reference price or better after fees',
  worse: 'Full fill at a worse price after fees',
};
function displayPrice(value:string){
  if(!/\.\d{7}/.test(value))return cash(value);
  const rounded=Math.round(Number(value)*1000000)/1000000;
  return rounded===0&&Number(value)>0?'<$0.000001':'≈'+cash(String(rounded));
}
function Comparison({trials,reference,alias,pasted}:{trials:Trial[];reference?:string;alias?:string;pasted:boolean}){
  return <Panel>
    <Subhead title={reference?'Could you match the trade?':'How much could fill?'}
      detail={pasted?'Pasted snapshot · source unverified':alias?'Recording · '+alias:'Synthetic order book'}/>
    {pasted?<T small>One snapshot shows only the arrival book. It cannot verify the earlier trade or intervening activity.</T>
      :<T accessibilityLiveRegion="polite">{trials.filter(r=>r.orders).length} of {trials.length} arrival times have usable depth.</T>}
    <T small>Each delay tests the requested size and twice that size separately. Missing depth leaves the outcome unknown. Queue position and other traders’ reactions are unknown.</T>
    {reference&&<T small>Extra cost compares filled shares with {cash(reference)} per share, including your assumed fee. Negative means a better price after fees.</T>}
    {trials.map(r=><View style={{gap:8}} key={r.delay}>
      <Rule/><T style={s.strong}>{r.delay===0?'At the start':r.delay>=1000?r.delay/1000+' s later':r.delay+' ms later'}</T>
      {r.orders&&<T small selectable>Book at {pasted||alias?utc(r.orders[0].bookMs):r.orders[0].bookMs/1000+' s in sample'}</T>}
      {r.orders?r.orders.map(o=><View key={o.shares} style={{gap:4}}>
        <View style={{flexDirection:'row',justifyContent:'space-between',gap:6,flexWrap:'wrap'}}>
          <T tone="muted">{o.filled} of {o.shares} shares</T>
          <T style={s.strong} selectable>{o.vwap===null?'No fill':displayPrice(o.vwap)+' avg'}</T>
        </View>
        <T>{matchText[o.match]}</T>
        {o.reason&&<T small>{o.reason==='limit'?'Price limit reached':'No more visible depth'}</T>}
        {o.vwap!==null&&<T small selectable>Cash after fees {cash(o.cash)}{o.adverseUsd!==null?' · Extra cost '+cash(o.adverseUsd):''}</T>}
      </View>):<T small>{r.missing}</T>}
    </View>)}
  </Panel>;
}
const modes:[Source,string][]=[['sample','Sample'],['recording','Recording'],['paste','Paste book']];
const times:[string,string][]=[['1000','1.0 s'],['1500','1.5 s'],['2000','Gap'],['2500','2.5 s'],['3000','3.0 s']];
const utc=(ms:number)=>new Date(ms).toISOString().replace('T',' ').replace('Z',' UTC');
function millis(s:string) {
  if(!/^\d{1,15}$/.test(s))throw Error('Use whole milliseconds for time and delay.');
  return Number(s);
}
const cash=(n:string|null)=>n===null?'Unknown':(n.startsWith('-')?'−$'+n.slice(1):'$'+n);
function Depth({book}:{book:Snapshot}){
  const c=useColors();
  const maximum=Math.max(1,...book.bids.slice(0,6).map(r=>Number(r[1])),...book.asks.slice(0,6).map(r=>Number(r[1])));
  return <View style={{gap:14}}>
    {(['bids','asks'] as const).map(side=>{
      const tint=side==='bids'?'green':'red';
      return <View style={{gap:7}} key={side}>
        <View style={s.split}>
          <T small tone={tint} style={s.strong}>{side==='bids'?'Bid price':'Ask price'}</T><T small>Available shares</T>
        </View>
        {book[side].slice(0,6).map(([p,v])=><View key={p} style={{position:'relative'}}>
          <View accessible={false} style={{position:'absolute',right:0,top:0,bottom:0,backgroundColor:c[tint],opacity:0.14,
            width:`${100*Number(v)/maximum}%`}}/>
          <View style={[s.split,{paddingHorizontal:7,paddingVertical:4}]}>
            <T selectable>{cash(p)}</T><T selectable>{v}</T>
          </View>
        </View>)}
        {!book[side].length&&<T small>No visible levels.</T>}
      </View>;
    })}
    {(book.bids.length>6||book.asks.length>6)&&<T small>Showing up to six levels per side. The calculation uses all supplied levels.</T>}
  </View>;
}

function Receipt({result,trade}:{result:Result;trade?:Trade}){
  const {book,fill:f,source}=result;
  const [copy,reveal]=useState(false);
  const [show,expand]=useState(8);
  const t=(n:number)=>source==='sample'?n+' ms':utc(n);
  const serialized=copy?serializeSnapshot(book):'';
  return <>
    <Panel>
      <Subhead title="Hypothetical fill" detail={source==='sample'?'Synthetic recording':source==='paste'?
        'Pasted snapshot. Its source and coverage are unverified.':'Desktop recording at local receive time'}/>
      <T accessibilityLiveRegion="polite" style={{fontSize:26,fontWeight:'700'}}>
        {f.filled} of {f.shares} shares
      </T>
      <T>{f.side==='buy'?'Buy':'Sell'}{f.limit!==null?' with a limit of '+cash(f.limit):' without a price limit'}</T>
      {f.status!=='full'&&<T>{f.remaining} shares remain. {f.reason==='limit'?
        (f.side==='buy'?'The next ask exceeded the limit.':'The next bid fell below the limit.'):
        'Depth beyond the displayed book is unknown.'}</T>}
      {result.alias&&<DataLine label="Recording" value={result.alias}/>}
      <DataLine label="Average price" value={cash(f.vwap)}/>
      <DataLine label="Best price" value={cash(f.best)}/>
      <DataLine label="Spread" value={cash(f.spread)}/>
      <DataLine label="Slippage per share" value={cash(f.slippage)}/>
      <Rule/>
      <DataLine label="Filled value" value={cash(f.notional)}/>
      <DataLine label={'Assumed fee ('+f.feeBps+' bps)'} value={cash(f.fee)}/>
      <DataLine label="Cash change after fee" value={cash(f.cash)}/>
      {trade?.replay?.price&&source!=='sample'&&<DataLine label="Reported trade price" value={cash(trade.replay.price)}/>}
      <T small>Start {t(f.t)}</T><T small>Arrival {t(f.arrivalMs)}</T><T small>Book {t(f.bookMs)}</T>
      {f.levels.length>0&&<>
        <Subhead title="Levels used"/>
        {f.levels.slice(0,show).map(l=><DataLine key={l.price} label={l.shares+' at '+cash(l.price)} value={cash(l.notional)}/>)}
        {show<f.levels.length&&<Link label="Show more levels" onPress={()=>expand(show+20)}/>}
      </>}
    </Panel>
    <Panel>
      <Subhead title="Visible depth"/>
      {source==='recording'&&<T small>Up to 10,000 levels per side. Greater depth is unknown.</T>}
      <Depth book={book}/>
      <T small selectable>Outcome {f.asset}</T>
      {source!=='paste'&&<Link label={copy?'Hide snapshot':'Show snapshot to copy'} onPress={()=>reveal(!copy)}/>}
      {copy&&(serialized.length<=2000000?<><T small>Copy only to a trusted device. This is one timestamp.</T>
        <T small selectable>{serialized}</T></>:<T>This book is too large to paste.</T>)}
    </Panel>
    <Panel>
      <Subhead title="What the estimate assumes"/>
      {f.assumptions.map(a=><T key={a} small>{a}</T>)}
      <T small>Queue position, hidden liquidity and other traders’ reactions are unknown. This is a calculation only.</T>
    </Panel>
  </>;
}

type ReplayProps={wallet:Wallet;tape:boolean;library?:boolean;samplePortfolio?:boolean;trade?:Trade;clearTrade:()=>void;top:()=>void};
export function Replay(props:ReplayProps){
  const [mode,setMode]=useState<'trade'|'archive'>(props.samplePortfolio?'archive':'trade');
  return <>
    <Choices options={[[ 'trade','One trade' ],['archive','Portfolio']]} value={mode} change={setMode}/>
    {mode==='trade'?<SingleTrade {...props}/>:<Archive {...props}/>}
  </>;
}
function SingleTrade({tape,library,trade,clearTrade,top}:ReplayProps){
  const wide=useWide();
  const ref=trade?.replay;
  const [source,setSource]=useState<Source>(ref?(tape?'recording':'paste'):'sample');
  const [direction,side]=useState<'buy'|'sell'>(ref?.side??'buy');
  const [size,quantity]=useState(ref?.shares??'10');
  const [wait,delay]=useState('0');
  const [bound,setLimit]=useState('');
  const [fee,bps]=useState('0');
  const [time,when]=useState(trade?.ms?String(trade.ms):'1000');
  const [catalog,setCatalog]=useState<Catalogue>();
  const [entries,setEntries]=useState<RecordingEntry[]>([]);
  const [selection,select]=useState<{alias:string;automatic:boolean}>();
  const [asset,pick]=useState(ref?.asset??'');
  const [search,find]=useState('');
  const [text,paste]=useState('');
  const [result,save]=useState<Result>();
  const [trials,compare]=useState<Trial[]>();
  const [horizon,setHorizon]=useState<'short'|'seconds'>('short');
  const initial=source==='sample'?demoRecording.find(frame=>frame.t===Number(time)):undefined;
  const quote=(direction==='buy'?initial?.asks:initial?.bids)?.[0]?.[0];
  const reference=source==='sample'?quote?.toString():direction===ref?.side?ref?.price:undefined;
  const [error,fail]=useState('');
  const [status,pending]=useState('');
  const current=useRef<AbortController|null>(null);
  useEffect(()=>()=>{current.current?.abort();current.current=null;},[]);
  const options=(!tape?modes.filter(([k])=>k!=='recording'):modes).filter(([k])=>!ref||k!=='sample');
  const change=(fn:()=>void)=>{
    current.current?.abort();current.current=null;pending('');save(undefined);compare(undefined);fail('');fn();
  };
  const fixed=source==='paste';
  const local=source==='recording';
  const chosen=catalog?.assets.find(a=>a.id===asset);
  const filtered=(catalog?.assets??[]).filter(a=>(a.label+' '+a.id).toLowerCase().includes(search.trim().toLowerCase()));
  async function task(job:'list'|'run'|'compare',manual?:string){
    if(current.current)return;
    const op=new AbortController();current.current=op;
    pending(job==='list'?'Reading recorded outcomes…':'Calculating fill…');fail('');save(undefined);
    compare(undefined);
    const timer=setTimeout(()=>op.abort(),job==='compare'?32000:12000);
    try{
      if(job==='list'){
        setCatalog(undefined);select(undefined);find('');
        let alias=manual;
        if(library&&!manual){
          setEntries([]);
          const items=await recordings(op.signal);
          if(current.current!==op)return;
          setEntries(items);
          if(ref)alias=await matchRecording(ref.asset,millis(time),millis(wait),op.signal);
          else if(items.length===1&&items[0].info)alias=items[0].alias;
          else return;
          if(!items.some(e=>e.alias===alias&&e.info))throw Error('Reload the recording list.');
        }
        const data=alias?await outcomes(alias,op.signal):await catalogue(op.signal);
        if(current.current!==op)return;
        if(alias&&ref&&data.limited&&!data.assets.some(a=>a.id===ref.asset))
          data.assets.push({id:ref.asset,label:'Requested outcome (checked on simulation)'});
        if(!data.assets.length)throw Error('No recorded outcomes found.');
        if(alias)select({alias,automatic:!!ref&&!manual});
        setCatalog(data);if(!ref){pick(data.assets[0].id);when(String(data.last));}
        return;
      }
      const delayMs=millis(wait);
      const pasted=fixed?parseSnapshot(text):null;
      const t=pasted&&!ref?pasted.t:millis(time);
      if(pasted&&ref&&pasted.asset!==ref.asset)throw Error('The outcome does not match this trade.');
      const id=local?asset:pasted?.asset??'1';
      if(local&&(!catalog||!chosen))throw Error('Load the outcomes and select one first.');
      if(job==='compare'){
        if(pasted){
          const orders=compareSizes([pasted],{asset:id,t,delayMs,side:direction,shares:size.trim(),
            limit:bound.trim(),feeBps:fee.trim()},reference);
          compare([{delay:delayMs,orders}]);
          Keyboard.dismiss();
          top();
          return;
        }
        if(local&&!selection)throw Error('Choose a named recording or the sample.');
        if(!local)selectBook(demoRecording,id,t);
        const rows:Trial[]=[];
        const delays=horizon==='seconds'?[0,1000,5000,30000]:[0,500,1000,1500];
        for(const ms of [...new Set([...delays,delayMs])].sort((a,b)=>a-b)){
          let frames;
          try{
            if(local){
              if(selection!.automatic&&await matchRecording(id,t,ms,op.signal)!==selection!.alias)
                throw Error('Different recording matched. Choose an alias directly.');
              frames=[await recorded(catalog!,id,t,ms,op.signal,selection!.alias)];
            }else{
              selectBook(demoRecording,id,t+ms);
              frames=demoRecording;
            }
          }catch(e){
            if(op.signal.aborted)throw e;
            rows.push({delay:ms,missing:e instanceof Error?e.message:'Unknown coverage'});
            continue;
          }
          rows.push({delay:ms,orders:compareSizes(frames,{asset:id,t,delayMs:ms,side:direction,shares:size.trim(),
            limit:bound.trim(),feeBps:fee.trim()},reference)});
        }
        if(current.current===op){compare(rows);Keyboard.dismiss();top();}
        return;
      }
      if(source==='sample')selectBook(demoRecording,id,t);
      if(local&&library){
        covered(catalog!,id,t,delayMs);
        if(!selection)throw Error('Choose a recording first.');
        if(selection.automatic&&await matchRecording(id,t,delayMs,op.signal)!==selection.alias)
          throw Error('The matching recording changed. Reload outcomes.');
      }
      const book=local?await recorded(catalog!,id,t,delayMs,op.signal,selection?.alias):pasted??selectBook(demoRecording,id,t+delayMs);
      if(current.current!==op)return;
      const fill=simulateFill(source==='sample'?demoRecording:[book],{asset:id,t,delayMs,side:direction,shares:size.trim(),
        limit:bound.trim(),feeBps:fee.trim()});
      Keyboard.dismiss();
      save({fill,book,source,alias:local?selection?.alias:undefined});
      top();
    }catch(e){
      if(current.current===op)fail(op.signal.aborted?'The desktop took too long to answer. Try again.':
        e instanceof Error?e.message:'This book could not be read.');
    }finally{
      clearTimeout(timer);
      if(current.current===op){current.current=null;pending('');}
    }
  }
  const form=<Panel>
    <Subhead title="Trade simulation" detail="Test a hypothetical fill against recorded prices. Nothing is sent to an exchange."/>
    {ref&&<View style={{gap:6}}>
      <T style={s.strong}>{trade!.title}</T>
      <T small selectable>Outcome {ref.asset}</T>
      <T small>Reported time {utc(trade!.ms!)}</T>
      <T small>The venue reports whole seconds. The recording uses local receive time. The book may already reflect this trade.</T>
      <Link label="Start without this trade" onPress={clearTrade}/>
    </View>}
    {options.length>1&&<Choices options={options} value={source} change={v=>change(()=>{
      setSource(v);when(ref?String(trade!.ms):v==='recording'&&catalog?String(catalog.last):'1000');
      delay('0');
    })}/>}
    {source==='sample'&&<>
      <T small>Start time in the sample recording</T>
      <Choices options={times} value={time} change={v=>change(()=>when(v))}/>
      <T small>Coverage runs from 1 to 3 seconds. A gap starts at 2 seconds and ends at 2.5.</T>
    </>}
    {fixed&&<>
      <Labeled label="Book snapshot JSON" value={text} multiline style={{minHeight:96,maxHeight:200,textAlignVertical:'top',padding:10}}
        placeholder="Paste one recorded outcome" maxLength={2000001} onChangeText={s=>change(()=>paste(s))}/>
      <T small>On desktop, run a simulation and choose Show snapshot to copy. A pasted book covers only the timestamp it contains.</T>
      {!ref&&<Link label="Use a sample snapshot" onPress={()=>change(()=>paste(serializeSnapshot(demoRecording[0])))}/>}
    </>}
    {local&&<>
      <Link label={catalog?'Reload outcomes':'Load recorded outcomes'} disabled={!!status} onPress={()=>void task('list')}/>
      {entries.length>0&&<T style={s.strong}>{selection?.automatic?'Matched recording':'Choose a recording'}</T>}
      {entries.map(({alias,info})=><View key={alias}>
        <Link label={(selection?.alias===alias?'Selected / ':'')+alias} disabled={!!status||!info} onPress={()=>void task('list',alias)}/>
        <T small>{info?utc(info.first)+' to '+utc(info.last)+' · '+info.count+' outcomes'+(info.limited?' (list limited)':''):'Recording unavailable'}</T>
      </View>)}
      {catalog&&<>
        {!library&&<T small>{utc(catalog.first)} to {utc(catalog.last)}</T>}
        {catalog.limited&&<T small>The recording catalogue was truncated.</T>}
        {!ref&&<>
          <Labeled label="Filter outcomes" placeholder="Market, outcome or token" value={search} maxLength={120}
            onChangeText={v=>change(()=>find(v))}/>
          {filtered.slice(0,8).map(a=><Tap key={a.id} onPress={()=>change(()=>pick(a.id))}
            accessibilityState={{selected:asset===a.id}} style={{alignItems:'flex-start'}}>
            <T style={s.strong} tone={asset===a.id?'blue':'text'}>{asset===a.id?'Selected / ':''}{a.label}</T>
            <T small>{short(a.id)}</T>
          </Tap>)}
          {!filtered.length&&<T>No matching outcomes.</T>}
          {filtered.length>8&&<T small>First eight matches. Narrow your search to see another outcome.</T>}
        </>}
        {chosen?<T small selectable>Using {chosen.label} / {chosen.id}</T>:<T tone="red">No matching outcome in the recording.</T>}
        {!ref&&<Labeled label="Start time in Unix milliseconds" keyboardType="number-pad" value={time}
          onChangeText={v=>change(()=>when(v))}/>}
      </>}
    </>}
    <Rule/>
    <Choices options={[['buy','Buy'],['sell','Sell']]} value={direction} change={v=>change(()=>side(v))}/>
    <View style={{flexDirection:'row',gap:10}}>
      <View style={s.grow}><Labeled label="Shares" keyboardType="decimal-pad" value={size} maxLength={31}
        onChangeText={v=>change(()=>quantity(v))}/></View>
      <View style={s.grow}><Labeled label="Price limit" placeholder="Optional" keyboardType="decimal-pad" value={bound}
        maxLength={20} onChangeText={v=>change(()=>setLimit(v))}/></View>
    </View>
    <View style={{flexDirection:'row',gap:10}}>
      {(!fixed||!!ref)&&<View style={s.grow}><Labeled label="Delay in ms" keyboardType="number-pad" value={wait}
        maxLength={12} onChangeText={v=>change(()=>delay(v))}/></View>}
      <View style={s.grow}><Labeled label="Fee in bps" keyboardType="decimal-pad" value={fee}
        maxLength={18} onChangeText={v=>change(()=>bps(v))}/></View>
    </View>
    <T small>100 basis points equal 1% of the fill. Actual fees vary by market. Zero excludes fees and can overstate proceeds.</T>
    <Action label="Simulate fill" disabled={!!status||(local&&!chosen)} onPress={()=>void task('run')}/>
    {fixed&&<Link label="Compare two sizes" disabled={!!status} onPress={()=>void task('compare')}/>}
    {!fixed&&(!local||library)&&<>
      <T small>Compare at the start, your delay and three more delays</T>
      <Choices options={[['short','0.5, 1, 1.5 s'],['seconds','1, 5, 30 s']]}
        value={horizon} change={v=>change(()=>setHorizon(v))}/>
      <Link label="Compare sizes and delays" disabled={!!status||(local&&!chosen)} onPress={()=>void task('compare')}/>
    </>}
    <Problem text={error}/>
  </Panel>;
  const empty=<Panel>
    {source==='sample'?<>
      <Subhead title="Sample order book" detail="First six levels at the selected start, before delay."/>
      {time==='2000'?<T>Recording gap. There is no reliable book at this time.</T>:
        <Depth book={selectBook(demoRecording,'1',Number(time))}/>}
    </>:<Subhead title="No fill calculated" detail="Select the historical book, quantity and fee estimate. The result will show the price and shares taken at every level."/>}
  </Panel>;
  if(trials){
    const output=<Comparison trials={trials} reference={reference} alias={local?selection?.alias:undefined} pasted={fixed}/>;
    return wide?<Pair left={form} right={output}/>:<><Link label="Edit simulation" onPress={()=>{compare(undefined);top();}}/>{output}</>;
  }
  if(!wide&&result) {
    const edit=()=>{save(undefined);top();};
    return <>
      <Link label="Edit simulation" onPress={edit}/>
      <Receipt result={result} trade={trade}/>
      <Action label="Adjust inputs" onPress={edit}/>
    </>;
  }
  return <Pair left={form} right={status?<Reading label={status}/>:result?<Receipt result={result} trade={trade}/>:empty} ratio={1.1}/>;
}
