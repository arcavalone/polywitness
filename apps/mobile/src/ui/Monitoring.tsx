import React,{useEffect,useRef,useState} from 'react';
import {View} from 'react-native';
import {Bell,Check,Plus} from 'lucide-react-native';
import {watchRequest,threshold,type Status,type Watch,type WatchAction} from '../insights/service';
import type {MainProps} from './index';
import {Panel,T,s,Choices,Tap,useColors,Rule} from './controls';
import {Action,Problem,asTime,confirmRemove,Labeled,Link,Pair,Subhead} from './layout';
import {amount} from './history';
import {short} from '../data/common';

const price=(n:number)=>amount(n/100,'USD');
const message=(error:unknown)=>error instanceof Error?error.message:'Could not contact the workspace.';

export function useLocalService(app:MainProps){
  const enabled=!!app.mode.workspace&&!app.samplesOnly;
  const demo=app.mode.demo;
  const [status,set]=useState<Status>();
  const [error,warn]=useState('');
  const [busy,wait]=useState(false);
  const current=useRef<AbortController|null>(null);
  const writing=useRef(false);
  async function send(action?:WatchAction){
    if(!enabled||writing.current||(current.current&&!action))return;
    current.current?.abort();
    const op=new AbortController();current.current=op;
    if(action){writing.current=true;wait(true);}
    const timeout=setTimeout(()=>op.abort(),8000);
    try{
      const next=await watchRequest(demo,op.signal,action,status);
      if(current.current===op){
        set(next);warn('');
        if(next.active&&app.running)app.onPause();
      }
    }catch(e){
      if(current.current===op)warn(op.signal.aborted?'Status unknown. Reload to verify.':message(e));
    }finally{
      clearTimeout(timeout);
      if(current.current===op){current.current=null;writing.current=false;wait(false);}
    }
  }
  useEffect(()=>{
    set(undefined);warn('');wait(false);
    if(enabled)void send();
    return ()=>{current.current?.abort();current.current=null;writing.current=false;};
  },[enabled,demo]);
  useEffect(()=>{
    if(!enabled)return;
    const tick=setInterval(()=>void send(),status?.active?12000:30000);
    return ()=>clearInterval(tick);
  },[enabled,demo,status?.active,app.running]);
  const unread=status?.alerts.filter(n=>!n.read).length??0;
  return {enabled,status,error,busy,send,unread};
}
export type Service=ReturnType<typeof useLocalService>;

function Form({app,service}:{app:MainProps;service:Service}){
  const c=useColors();
  const desk=service.status!;
  const [minutes,choose]=useState(String(desk.minutes));
  const [rows,edit]=useState(()=>desk.rules.map(rule=>({key:rule.key,direction:rule.direction,
    raw:(rule.threshold/100).toFixed(2)})));
  const candidates=desk.demo?['Sample A','Sample B']:app.saved.filter(w=>w.site==='polymarket'&&!w.demo)
    .map(w=>w.address.toLowerCase());
  const label=(id:string)=>desk.demo?(id==='Sample A'?'Cedar':'Birch'):
    app.saved.find(w=>w.site==='polymarket'&&!w.demo&&w.address.toLowerCase()===id)?.name??short(id);
  const picks=rows.map(r=>({key:r.key,direction:r.direction,threshold:threshold(r.raw)}));
  const invalid=picks.some(r=>r.threshold===null);
  const start=()=>{
    if(invalid||!picks.length)return;
    app.onPause();
    void service.send({action:'arm',rules:picks as Watch[],minutes:Number(minutes)});
  };
  return <Panel>
    <Subhead title={desk.active?'Checks running':'Desktop watch'} detail={desk.demo?'Synthetic wallet readings. No external requests.':
      'Each check sends the selected addresses to Polymarket. This process keeps running when you close the browser.'}/>
    <T small>One rule per wallet, up to eight. Each watches all-time position PnL. The first fresh reading sets a baseline.</T>
    {!desk.active&&desk.permitted&&<>
      <Choices options={[[ '5','5 min' ],['15','15 min'],['30','30 min']]} value={minutes} change={choose}/>
      {!candidates.length&&<T>Save a public Polymarket wallet to create a watch.</T>}
      {candidates.map(key=>{
        const selected=rows.some(r=>r.key===key);
        return <Tap key={key} accessibilityState={{selected}} accessibilityLabel={(selected?'Remove ':'Watch ')+label(key)}
          disabled={!selected&&rows.length>=8} onPress={()=>edit(selected?rows.filter(r=>r.key!==key):
            [...rows,{key,direction:'above',raw:desk.demo?(key==='Sample A'?'180':'0'):''}])}
          style={{...s.row,backgroundColor:selected?c.chosen:c.raised,paddingHorizontal:12}}>
          {selected?<Check size={17} color={c.blue}/>:<Plus size={17} color={c.blue}/>}
          <T style={s.grow}>{label(key)}</T>
          {!desk.demo&&<T small>{short(key)}</T>}
        </Tap>;
      })}
    </>}
    {(desk.active||!desk.permitted?desk.rules.map(r=>({...r,raw:String(r.threshold/100)})):rows).map(r=>{
      const last=desk.latest[r.key];
      return <View key={r.key} style={{gap:8}}>
        <Rule/>
        <T style={s.strong}>{label(r.key)}</T>
        {!desk.demo&&<T small selectable>{r.key}</T>}
        {desk.active||!desk.permitted?<T>{r.direction==='above'?'At least ':'At most '}{price(threshold(r.raw)!)}</T>:<>
          <Choices options={[[ 'above','At least' ],['below','At most']]} value={r.direction}
            change={direction=>edit(rows.map(x=>x.key===r.key?{...x,direction}:x))}/>
          <Labeled label={label(r.key)+' PnL threshold in USD'} value={r.raw}
            onChangeText={raw=>edit(rows.map(x=>r.key===x.key?{...x,raw}:x))} maxLength={17}/>
          {!candidates.includes(r.key)&&<Link label="Remove from watch" onPress={()=>edit(rows.filter(x=>x.key!==r.key))}/>}
        </>}
        {last&&<T small>{last.state==='ready'?'Last observed '+price(last.value!)+' · '+asTime(last.asOf!):
          'No usable reading · '+last.state+' · '+asTime(last.checked)}</T>}
      </View>;
    })}
    {desk.active?<><T small>Every {desk.minutes} minutes · Next check {asTime(desk.nextDue!)}</T>
      <Action label="Pause desktop watch" disabled={service.busy} onPress={()=>void service.send({action:'pause'})}/>
      {desk.demo&&<Link label="Advance sample readings" disabled={service.busy} onPress={()=>void service.send({action:'sample'})}/>}
    </>:desk.permitted?<>
      {invalid&&<T tone="red">Enter one signed amount per wallet with up to two decimal places.</T>}
      <Action label={desk.demo?'Start sample watch':'Start public wallet checks'} disabled={!rows.length||invalid||
        service.busy||!!service.error||desk.busy||desk.cooldown>Date.now()} onPress={start}/>
    </>:<T>Public monitoring is off for this process. Only a desktop started with explicit watch access can run it.</T>}
    <T small>Stopping the desktop process pauses all checks. A restart requires an explicit start. Your saved monitor settings and last 100 notifications stay on this computer.</T>
  </Panel>;
}

export function Monitoring({app,service}:{app:MainProps;service:Service}){
  const desk=service.status;
  const c=useColors();
  if(!service.enabled)return <Panel>
    <Subhead title="Desktop watch is optional" detail="Use the desktop app with the local workspace enabled to check multiple wallets while the browser is closed."/>
    <T>The single-wallet monitor works while this app is open.</T>
  </Panel>;
  return <>
    <Problem text={service.error}/>
    <View style={s.split}>
      <T small>{desk?.active?'Running on this computer':desk?'Paused on this computer':'Reading workspace…'}</T>
      <Link label="Reload status" disabled={service.busy} onPress={()=>void service.send()}/>
    </View>
    {desk?.issue&&<Problem text={desk.issue==='provider'?'The provider limited reads. Checks paused. Earliest restart '+asTime(desk.cooldown):
      'Local workspace storage failed. Checks stopped. Restart after checking the disk.'}/>}
    {desk&&<Pair left={<Form app={app} service={service} key={desk.instance+desk.revision}/>}
      right={<Panel>
        <View style={s.row}><Bell size={20} color={c.blue}/>
          <T style={s.title} accessibilityLiveRegion="polite">Notifications · {service.unread} unread</T>
        </View>
        <T small>Local inbox. A crossing requires two recent, ordered readings. Gaps reset the baseline. No device push.</T>
        {service.unread>0&&<Link label="Mark notices read" disabled={service.busy}
          onPress={()=>void service.send({action:'read',through:desk.alerts[0].id})}/>}
        {!desk.alerts.length&&<T>No crossings recorded yet.</T>}
        {desk.alerts.map(a=><View key={a.id} style={s.list}>
          <Rule/>
          <T tone={a.read?'muted':'blue'} style={s.strong} selectable>{desk.demo?(a.key==='Sample A'?'Cedar':'Birch'):a.key}</T>
          <T>{price(a.previous)} → {price(a.value)} · {a.direction==='above'?'at least':'at most'} {price(a.threshold)}</T>
          <T small>{asTime(a.asOf)}{a.read?' · Read':' · New'}</T>
        </View>)}
        {!desk.active&&desk.rules.length>0&&<Link label="Clear desktop watch" remove disabled={service.busy||desk.busy}
          onPress={()=>confirmRemove('Clear desktop watch?','Remove the rules, latest readings and local inbox from this workspace.',
            ()=>void service.send({action:'clear'}))}/>}
      </Panel>}/>}
  </>;
}
