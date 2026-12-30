/* Hallmark | app scope | Polywitness. Keep the denominators next to the
   difference and show each account independently below the matched fills. */
import React,{useEffect,useRef,useState} from 'react';
import {Platform,View} from 'react-native';
import {laterSample,type History} from '../insights/archive.mjs';
import {compareDelays,type DelayTrial,type PortfolioOptions} from '../insights/portfolio.mjs';
import {Panel,Rule,T,s} from './controls';
import {Action,DataLine,Labeled,Link,Problem,Subhead,asTime} from './layout';
import {pickHistory,readHistoryFile} from './historyFile';
import {cash,FillCounts} from './Execution';
export type DelayReader=(ms:number,signal:AbortSignal)=>Promise<string>;
type Props={data:History;options:PortfolioOptions;provided:boolean;readDelay?:DelayReader};

function Matched({pair,sample}:{pair:DelayTrial;sample:boolean}){
  const {first,second}=pair;
  return <>
    <Rule/>
    <T style={s.strong} accessibilityLiveRegion="polite">{first.delayMs} ms vs {second.delayMs} ms</T>
    <T small>{first.orders} {first.orders===1?'order':'orders'} per run · Through {sample?pair.end/1000+' s':asTime(pair.end)}</T>
    {pair.settlementsAfterCutoff>0&&<T small>Recorded payouts after this cutoff excluded from both runs · {pair.settlementsAfterCutoff}</T>}
    <DataLine label="Known at both delays" value={pair.bothKnown+' of '+first.orders}/>
    <DataLine label="Filled at both" value={String(pair.bothFilled)}/>
    <DataLine label="Same quantity filled" value={String(pair.equalFills)}/>
    {pair.extraCost===null?<T small>No equal fills to compare.</T>:<>
      <DataLine label={'Extra cost at '+second.delayMs+' ms'} value={cash(pair.extraCost)}/>
      <T small>Only equal fills count here. Includes fees. A negative amount means the second run cost less.</T>
    </>}
    {pair.firstOnly+pair.secondOnly>0&&<T small>Among known outcomes, {pair.firstOnly} filled only in the first run and {pair.secondOnly} only in the second.</T>}
    {first.orders>pair.bothKnown&&<T small>Gaps can change later holdings. Cash differences alone cannot measure the effect of delay.</T>}
    {[first,second].map(row=><View key={row.delayMs} style={s.list}>
      <Rule/>
      <T style={s.strong}>{row.delayMs} ms delay</T>
      <FillCounts row={row}/>
      <DataLine label="Fees" value={cash(row.fees)}/>
      <DataLine label="Ending cash" value={cash(row.endingCash)}/>
      {row.filled+row.partial?<DataLine label={row.positions?'PnL bounds':'Realized PnL'} value={row.positions?cash(row.lower)+' to '+cash(row.upper):cash(row.lower)}/>:<T small>No simulated fills</T>}
    </View>)}
  </>;
}

export function Arrival({data,options,readDelay,provided}:Props){
  const sample=!provided&&data.source==='Sample';
  const [open,expand]=useState(false);
  const [other,setText]=useState('');
  const [wait,delay]=useState('');
  const [result,set]=useState<DelayTrial>();
  const [error,warn]=useState('');
  const [busy,mark]=useState(false);
  const current=useRef<AbortController|null>(null);
  useEffect(()=>()=>{current.current?.abort();current.current=null;},[]);
  function clear(){
    current.current?.abort();current.current=null;
    set(undefined);warn('');mark(false);
  }
  async function run(file?:File){
    if(current.current)return;
    clear();mark(true);
    const op=new AbortController();current.current=op;
    const timer=setTimeout(()=>op.abort(),30000);
    try{
      let history=other;
      if(readDelay){
        if(!/^\d{1,8}$/.test(wait)||Number(wait)>86400000||Number(wait)===(data.delayMs??0))
          throw Error('Choose a different delay in whole milliseconds, up to one day.');
        history=await readDelay(Number(wait),op.signal);
      }else if(sample)history=laterSample();
      else if(file){setText('');history=await readHistoryFile(file);}
      if(current.current!==op)return;
      if(op.signal.aborted)throw Error('Comparison stopped.');
      set(compareDelays(JSON.stringify(data),history,options).delayTrial);
    }catch(e){
      if(current.current===op)warn(e instanceof Error?e.message:'Could not compare these observations.');
    }finally{
      clearTimeout(timer);
      if(current.current===op){current.current=null;mark(false);}
    }
  }
  return <Panel>
    <Subhead title="Arrival time" detail="Replay the same orders at a second delay with the same limits and starting cash."/>
    <Link label={open?'Close delay comparison':'Compare arrival delays'} onPress={()=>{
      clear();setText('');expand(!open);if(!open&&sample)void run();
    }}/>
    {open&&<>
      {readDelay?<Labeled label="Second delay in ms" editable={!busy} value={wait} onChangeText={v=>{clear();delay(v);}}
        placeholder="Whole milliseconds" keyboardType="number-pad" maxLength={8}/>:!sample&&<>
        <T small>Use a second export with the same tokens, order IDs, prices, quantities and settlement records. Check its source before comparing.</T>
        {Platform.OS==='web'&&<Link label="Open second history file" disabled={busy} onPress={()=>pickHistory(file=>void run(file))}/>}
        <Labeled label="Second history export" placeholder="Paste the other export" editable={!busy} value={other}
          multiline maxLength={500001} style={{minHeight:94,maxHeight:180,padding:10,textAlignVertical:'top'}}
          onChangeText={v=>{clear();setText(v);}}/>
      </>}
      {!sample&&<Action label={readDelay?'Compare recorded delays':'Compare pasted delays'}
        disabled={busy||!(readDelay?wait:other.trim())} onPress={()=>void run()}/>}
      {busy&&<Link label="Stop comparison" onPress={clear}/>}
      <Problem text={error}/>
      {result&&<Matched pair={result} sample={data.source==='Sample'}/>}
    </>}
  </Panel>;
}
