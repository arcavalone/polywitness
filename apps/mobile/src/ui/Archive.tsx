import React,{useEffect,useRef,useState} from 'react';
import {Platform,View} from 'react-native';
import {inspectHistory, readHistory, sampleHistory, type History} from '../insights/archive.mjs';
import {Panel,Rule,s,T,useColors} from './controls';
import {Portfolio} from './Portfolio';
import {pickHistory,readHistoryFile} from './historyFile';
import {walletHistory} from '../insights/batch';
import type {Wallet} from '../types';
import {Action,DataLine,Labeled,Link,Pair,Problem,Subhead,asTime} from './layout';

function Coverage({data}:{data:History}){
  const c=useColors();
  const x=inspectHistory(data);
  const [pos,select]=useState(0);
  const date=(t:number)=>data.source==='Sample'?t/1000+' s':asTime(t);
  const p=data.points[pos];
  const label=data.instruments.find(i=>i.key===p?.key);
  const q=x.quotes;
  return <Panel>
    <Subhead title={x.source==='Sample'?'Sample history':x.source} detail={x.scope}/>
    <T small>{date(x.first)} to {date(x.last)}</T>
    {q?<><T style={s.strong}>{q.usable.toLocaleString()} two-sided {q.usable===1?'quote':'quotes'} out of {q.total.toLocaleString()}</T>
      <T small selectable>{q.market}</T>
      <T small>{q.outcome?(q.outcome==='U'?'Up':'Down')+' outcome · '+q.prints+' trade prints · '+q.outside+' rows outside this hour':
        'First observations, grouped only by condition. Either outcome may appear.'}</T>
      {q.examples.map(([t,b,a],i)=><DataLine key={i} label={date(t)} value={b+' / '+a}/>)}
    </>:<>
      <T style={s.title}>{x.requested===1?(x.clean?'Depth available at arrival':'Depth unavailable at arrival'):x.clean+' of '+x.requested+' times have depth'}</T>
      <View accessible accessibilityLabel={x.clean+' usable books of '+x.requested} style={{height:9,backgroundColor:c.line}}>
        <View style={{width:`${100*x.clean/x.requested}%`,height:9,backgroundColor:c.blue}}/>
      </View>
      <DataLine label="With a known token" value={String(x.identified)}/>
      {x.worstAgeMs!==null&&<DataLine label="Oldest quote at arrival" value={x.worstAgeMs+' ms'}/>}
      {!!x.orders&&<DataLine label="Orders with a matching book" value={x.coveredOrders+' of '+x.orders}/>}
      {x.ordersAt500Ms!==null&&<>
        <DataLine label="At most 500 ms old" value={x.ordersAt500Ms+' of '+x.orders}/>
        {x.ordersAt500Ms<x.coveredOrders&&<T small>Replay uses the 500 ms limit by default. Older observations are available only if you select a wider window.</T>}
      </>}
      {Object.entries(x.gaps).map(([reason,n])=><DataLine key={reason} label={'Skipped · '+reason} value={String(n)}/>)}
      <Rule/>
      <Subhead title={'Arrival '+(pos+1)+' of '+data.points.length} detail={date(p.at)}/>
      <T selectable>{label?.market}{label?.outcome?' / '+label.outcome:''}</T>
      {p.state==='gap'?<T>Unavailable · {p.reason}</T>:<>
        {p.journal?<T small>Recorded state at arrival. Quote age unknown.</T>:<>
          <DataLine label="Source age" value={Math.ceil((p.at*1000-p.sourceUs)/1000)+' ms'}/>
          <DataLine label="Allowed age" value={p.maxAgeMs+' ms'}/>
        </>}
        <DataLine label="Best bid × shares" value={p.bids[0]?.join(' × ')??'None'}/>
        <DataLine label="Best ask × shares" value={p.asks[0]?.join(' × ')??'None'}/>
      </>}
      <View style={s.split}>
        <Link label="Previous point" disabled={!pos} onPress={()=>select(pos-1)}/>
        <Link label="Next point" disabled={pos===data.points.length-1} onPress={()=>select(pos+1)}/>
      </View>
    </>}
  </Panel>;
}

export function Archive({wallet,tape,library,top,samplePortfolio}:{wallet:Wallet;tape:boolean;library?:boolean;top:()=>void;samplePortfolio?:boolean}){
  const [raw,type]=useState('');
  const [data,show]=useState<History|undefined>(()=>samplePortfolio?readHistory(sampleHistory()):undefined);
  const [err,warn]=useState('');
  const [provided,markProvided]=useState(false);
  const [version,bump]=useState(0);
  const [excluded,setExcluded]=useState(0);
  const [ready,configure]=useState(!!samplePortfolio);
  const [wait,delay]=useState('1000');
  const [busy,mark]=useState(false);
  const current=useRef<AbortController|null>(null);
  useEffect(()=>()=>{current.current?.abort();current.current=null;},[]);
  function load(text:string,external=false,skipped=0){
    setExcluded(skipped);
    current.current?.abort();current.current=null;mark(false);
    bump(n=>n+1);warn('');show(undefined);markProvided(external);
    try{show(readHistory(text));}
    catch(e){warn(e instanceof Error?e.message:'Could not inspect this history.');}
  }
  function chooseFile(){
    if(Platform.OS!=='web'||busy)return;
    pickHistory(async file=>{
      if(current.current)return;
      mark(true);show(undefined);type('');warn('');setExcluded(0);
      const op=new AbortController();current.current=op;
      try{
        const text=await readHistoryFile(file);
        if(current.current===op)load(text,true);
      }catch(error){
        if(current.current===op)warn(error instanceof Error?error.message:'Could not read the selected file.');
      }finally{if(current.current===op){current.current=null;mark(false);}}
    });
  }
  async function local(){
    if(busy||!tape)return;
    if(!/^\d{1,8}$/.test(wait)){warn('Enter a delay in whole milliseconds.');return;}
    show(undefined);type('');warn('');mark(true);setExcluded(0);
    const op=new AbortController();current.current=op;
    const timer=setTimeout(()=>op.abort(),30000);
    try{
      let skipped=0;
      const text=await walletHistory(wallet,!!library,Number(wait),op.signal,()=>setExcluded(++skipped));
      if(current.current===op)load(text,false,skipped);
    }catch(e){if(current.current===op)warn(e instanceof Error?e.message:'Could not read local books.');}
    finally{clearTimeout(timer);if(current.current===op){current.current=null;mark(false);}}
  }
  if(ready&&data)return <Portfolio data={data} provided={provided} back={()=>{configure(false);top();}} top={top}
    readDelay={!provided&&tape&&data.source==='Local recording'?
      (ms,signal)=>walletHistory(wallet,!!library,ms,signal):undefined}/>;
  return <Pair left={<Panel>
    <Subhead title="Historical coverage" detail="Check the depth available at each arrival before simulating a portfolio."/>
    <Link label="Try five sample orders" onPress={()=>{type('');load(sampleHistory());}}/>
    {tape&&!wallet.demo&&wallet.site==='polymarket'&&<>
      <Rule/>
      <Subhead title={'From '+wallet.name} detail="Check up to 16 loaded trades against local recordings. Both trade and arrival need coverage. Uses up to 100 levels per side."/>
      <Labeled label="Arrival delay in ms" value={wait} onChangeText={s=>{delay(s);show(undefined);setExcluded(0);}} keyboardType="number-pad" editable={!busy}/>
      <Link label={busy?'Reading recordings…':'Check wallet trades'} disabled={busy} onPress={()=>void local()}/>
      {excluded>0&&<T small>Trades skipped because the saved price rounds to 0 or 1 at 12 decimals · {excluded}</T>}
      {busy&&<Link label="Cancel recording check" onPress={()=>current.current?.abort()}/>}
    </>}
    <Rule/>
    {Platform.OS==='web'&&<>
      <Link label="Open history file" disabled={busy} onPress={chooseFile}/>
      <T small>Choose one local JSON export up to 500 KB. It stays in this tab.</T>
    </>}
    <Labeled label="History export" hint="Use the local history tool to extract a pw-history/1 file. The app keeps this copy in memory."
      placeholder="Paste the JSON here" multiline maxLength={500001} style={{minHeight:94,maxHeight:180,padding:10,textAlignVertical:'top'}}
      value={raw} editable={!busy} onChangeText={v=>{type(v);warn('');show(undefined);setExcluded(0);}}/>
    <Action label="Inspect coverage" disabled={!raw.trim()||busy} onPress={()=>load(raw,true)}/>
    {!!err&&<Problem text={err}/>}
    {(raw||data)&&<Link label="Clear history" onPress={()=>{type('');warn('');show(undefined);setExcluded(0);}}/>}
  </Panel>} right={data?<>
    {provided&&<T small>Imported history · Source labels, times and outcome mappings come from the file. Verify them before relying on a result.</T>}
    {!!data.orders.length&&<Action label="Set portfolio limits" onPress={()=>{configure(true);top();}}/>}
    <Coverage key={version} data={data}/>
  </>:<Panel>
    <Subhead title="What counts as a match?" detail="A historical order needs the same outcome, usable depth and an observation received by its arrival time."/>
    <T>A price chart alone cannot tell you how many shares were available. Gaps remain visible in the results.</T>
  </Panel>}/>;
}
