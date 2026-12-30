import React,{useMemo,useState} from 'react';
import {Keyboard,View} from 'react-native';
import {Bell,Check,Plus} from 'lucide-react-native';
import * as local from '../insights/signals.mjs';
import {key} from '../library';
import type {MainProps} from './index';
import type {Wallet} from '../types';
import {Choices,Panel,Rule,s,T,Tap,useColors} from './controls';
import {Action,asTime,ChoiceRow,confirmRemove,Labeled,Link,Pair,Problem,Subhead,useWide} from './layout';
import {sites} from './wallets';
import {amount} from './history';

type Props={app:MainProps;select:(w:Wallet)=>void};
const describe=(w:Wallet)=>sites[w.site]+(w.demo?' sample':' public wallet');
const walletName=(w?:Wallet)=>w?w.name+' on '+sites[w.site]:'Unknown wallet';
const dollars=(v:number)=>amount(v,'USD');
const metricNames={gain:'Gain',loss:'Loss',drop:'Peak drop'};
const periods={week:'Week',month:'Month',all:'All time'};
const label=(r:local.Rule|local.Match)=>[metricNames[r.metric]+' of '+dollars(r.threshold)+' or more',periods[r.period]].join(' / ');
function useUpdates(app:MainProps) {
  const [message,report]=useState('');
  function commit(build:(s:local.Signals,saved:Wallet[])=>local.Signals,done?:()=>void){
    try{app.onSignals(build);report('');done?.();}
    catch(err){report(err instanceof Error?err.message:'Could not save this change.');}
  }
  return {message,report,commit};
}
export function Groups({app,select,openRules}:Props&{openRules:(id:number)=>void}) {
  const c=useColors();
  const {signals:state,saved}=app;
  const {message,report,commit}=useUpdates(app);
  const [id,pick]=useState<number>();
  const [name,type]=useState('');
  const [edit,rename]=useState('');
  const group=state.groups.find(g=>g.id===id)??state.groups[0];
  const create=()=>commit(current=>local.createGroup(current,name),()=>{
    pick(state.nextId);type('');rename('');
  });
  const left=<Panel>
    <Subhead title="Wallet groups" detail="Keep samples and public wallets in separate groups on this device."/>
    <Labeled label="Group name" placeholder="Weekend watch" maxLength={40} value={name} onChangeText={type}
      returnKeyType="done" onSubmitEditing={create}/>
    <Action label="Create group" onPress={create}/>
    <Problem text={message}/>
    {state.groups.map(g=><ChoiceRow key={g.id} label={g.name} detail={g.members.length+' saved'}
      selected={g===group} choose={()=>{pick(g.id);rename('');report('');}}/>)}
  </Panel>;
  const right=group?<Panel>
    <Subhead title={group.name} detail="Select a wallet to add it. A wallet can belong to multiple groups."/>
    {saved.map(w=>{
      const member=group.members.includes(key(w));
      const name=saved.some(other=>other!==w&&other.name===w.name)?walletName(w):w.name;
      const submit=()=>commit((current,wallets)=>local.toggleMember(current,group.id,key(w),wallets));
      const Icon=member?Check:Plus;
      return <View key={key(w)}>
        <Tap accessibilityLabel={(member?'Remove ':'Add ')+name} accessibilityState={{selected:member}}
          onPress={()=>member&&state.history.some(h=>h.walletKey===key(w)&&state.rules.some(r=>r.groupId===group.id&&r.id===h.ruleId))?
            confirmRemove('Remove '+name+'?', 'Its alerts for this group will also be removed.',submit):submit()}
          style={{...s.row,backgroundColor:member?c.chosen:c.raised,padding:12}}>
          <View style={s.grow}>
            <T style={s.strong}>{w.name}</T><T small>{describe(w)}</T>
          </View>
          <Icon color={c.blue} size={20}/>
        </Tap>
        {member&&<Link label={'Open '+name} onPress={()=>select(w)}/>}
      </View>;
    })}
    {!saved.length&&<><T>Save a wallet first or add the two samples.</T>
      <Link label="Save both samples" onPress={app.onExamples}/></>}
    {saved.some(w=>w.site!=='pumpfun'&&group.members.includes(key(w)))&&
      <Link label="Add group alert" onPress={()=>openRules(group.id)}/>}
    <Rule/>
    <Labeled label="Rename group" value={edit} onChangeText={rename} maxLength={40} placeholder={group.name}/>
    <View style={s.split}>
      <Link label="Save name" disabled={!edit.trim()} onPress={()=>commit(current=>local.renameGroup(current,group.id,edit),()=>rename(''))}/>
      <Link remove label="Remove group" onPress={()=>confirmRemove('Remove '+group.name+'?',
        'This removes the group, its rules and alerts. Wallets stay saved.',
        ()=>commit(current=>local.removeGroup(current,group.id),()=>{pick(undefined);rename('');}))}/>
    </View>
  </Panel>:<Panel>
    <Subhead title="No groups yet" detail="Give a group a name, then select the wallets you want to track together."/>
    {!saved.length&&<Link label="Save both samples" onPress={app.onExamples}/>}
  </Panel>;
  return <Pair left={left} right={right}/>;
}

function ruleStatus(status?:local.Coverage) {
  if(!status)return 'Paused';
  if(!status.checked)return 'Awaiting data';
  return status.missing.length||status.conflicts.length?'Partial':'Active';
}

function CoverageNote({status,name}:{status:local.Coverage;name:(k:string)=>string}) {
  const total=status.checked+status.missing.length+status.conflicts.length;
  if(!total)return <T small>Add a Polymarket or Hyperliquid wallet to this group to check the rule.</T>;
  if(total===status.checked)return null;
  const list=(keys:string[])=>keys.slice(0,3).map(name).join(', ')+(keys.length>3?' and '+(keys.length-3)+' more':'');
  return <View style={s.list}>
    {total>1&&<T small>Checked {status.checked} of {total} eligible wallets.</T>}
    {!!status.missing.length&&<>
      <T small>Incomplete reading for {list(status.missing)}.</T>
      <T small>Refresh when the full period is available. Missing dates, partial readings or a slow device clock can leave gaps.</T>
    </>}
    {!!status.conflicts.length&&<>
      <T small>Conflicting readings for {list(status.conflicts)}.</T>
      <T small>The reading conflicts with the saved baseline. Wait for a newer point from the same source.</T>
    </>}
  </View>;
}

export function Alerts({app,select,groupId,groups,top}:Props&{groupId?:number;groups:()=>void;top:()=>void}) {
  const {signals:state,saved}=app;
  const wide=useWide();
  const [composing,compose]=useState(groupId!==undefined||!state.rules.length);
  const {message,report,commit}=useUpdates(app);
  const [metric,chooseMetric]=useState<local.SignalMetric>('gain');
  const [period,choosePeriod]=useState<local.SignalPeriod>('week');
  const [text,type]=useState('');
  const [target,choose]=useState(groupId?'group:'+groupId:'');
  const [checked,show]=useState(false);
  const [more,expand]=useState(false);
  const c=useColors();
  const targets=[...saved.filter(w=>w.site!=='pumpfun').map(w=>({id:key(w),name:w.name,source:describe(w)})),
    ...state.groups.filter(g=>saved.some(w=>w.site!=='pumpfun'&&g.members.includes(key(w))))
      .map(g=>({id:'group:'+g.id,name:g.name,source:'Group / '+(g.members[0]?.startsWith('demo:')?'samples':'public wallets')}))];
  const choice=targets.find(t=>t.id===target)??targets[0];
  const threshold=/^\d{1,13}(\.\d{1,2})?$/.test(text)?Number(text):0;
  const {matches,coverage}=useMemo(()=>local.inspectRules(state,saved),[state,saved]);
  const byKey=(k:string)=>saved.find(w=>key(w)===k);
  function create(){
    if(!choice||threshold<=0)return report('Choose a target and enter a positive amount with up to two decimals.');
    const input=choice.id.startsWith('group:')?{groupId:Number(choice.id.slice(6))}:{walletKey:choice.id};
    commit((current,wallets)=>local.addRule(current,{...input,threshold,period,metric},wallets),()=>{
      type('');show(true);Keyboard.dismiss();compose(false);top();
    });
  }
  const left=<Panel>
    <Subhead title="New alert" detail="Refresh a wallet or start the monitor on Home. The first valid reading sets the baseline. Alerts appear here when the value crosses your threshold."/>
    {!choice?<><T>Save a Polymarket or Hyperliquid wallet to set a USD alert.</T>
      <Link label="Save both samples" onPress={app.onExamples}/></>:<>
      <T small>Wallet or group</T>
      {targets.map(t=><ChoiceRow key={t.id} label={t.name} detail={t.source} selected={choice.id===t.id}
        choose={()=>{choose(t.id);report('');}}/>)}
      <Link label="Manage groups" onPress={groups}/>
      <T small>Change to track</T>
      <Choices options={[['gain','Gain'],['loss','Loss'],['drop','Peak drop']]} value={metric} change={chooseMetric}/>
      <T small>Period</T>
      <Choices options={[['week','Week'],['month','Month'],['all','All time']]} value={period} change={choosePeriod}/>
      <Labeled label="Threshold in USD" value={text} onChangeText={type} keyboardType="decimal-pad" maxLength={16}
        placeholder="100.00" hint={metric==='drop'?'Largest observed fall from a peak to a later low.':'Measured from the first point to the last.'}/>
      <Action label="Save alert" onPress={create}/>
    </>}
    <Problem text={message}/>
    <T small>Alerts stay on this device. No background checks or push notifications. Incomplete readings leave the baseline unchanged.</T>
    {period!=='all'&&<T small>A gain or loss can change as older days leave the selected period.</T>}
  </Panel>;
  const title=(r:local.Rule)=>r.groupId!==undefined?state.groups.find(g=>g.id===r.groupId)?.name??'Group':walletName(byKey(r.walletKey!));
  const rules=
    <Panel>
      <View style={s.split}>
        <Subhead title="Saved alerts"/>
        {state.rules.length>0&&<Link label={checked?'Hide matches':'Check now'} onPress={()=>show(!checked)}/>}
      </View>
      {!state.rules.length&&<T small>Saved rules and their current matches will appear here.</T>}
      {checked&&<T small>Current matches use saved readings. Checking again does not create an alert or contact a venue.</T>}
      {state.rules.map(r=>{
        const status=coverage.get(r.id);
        return <React.Fragment key={r.id}>
        <Rule/>
        <View style={s.row}>
          <Bell size={19} color={r.enabled?c.blue:c.muted}/>
          <T style={[s.strong,s.grow]}>{title(r)}{r.demo?' (sample)':''}</T>
          <T small>{ruleStatus(status)}</T>
        </View>
        <T>{label(r)}</T>
        {status&&<CoverageNote status={status} name={k=>walletName(byKey(k))}/>}
        {checked&&!!status?.checked&&<>
          {matches.filter(m=>m.ruleId===r.id).map(m=><View style={s.list} key={m.walletKey}>
            <T tone="blue">{walletName(byKey(m.walletKey))} matches at {dollars(m.value)}</T>
            <T small>{asTime(m.asOf)}</T>
          </View>)}
          {!matches.some(m=>m.ruleId===r.id)&&<T small>No match in the available readings.</T>}
        </>}
        <View style={s.split}>
          <Link label={r.enabled?'Pause':'Resume'} onPress={()=>commit((current,wallets)=>local.setRuleEnabled(current,r.id,!r.enabled,wallets))}/>
          <Link label="Remove rule" remove onPress={()=>confirmRemove('Remove this rule?','Its alert history will also be removed.',
            ()=>commit(current=>local.removeRule(current,r.id)))}/>
        </View>
      </React.Fragment>;
      })}
    </Panel>;
  const history=<Panel>
      <Subhead title="Alert history" detail="The latest 100 crossings stay on this device."/>
      {!state.history.length&&<T>No new crossings yet.</T>}
      {state.history.some(h=>!h.read)&&<Link label="Mark all read" onPress={()=>commit(current=>local.markRead(current))}/>}
      {state.history.slice(0,more?100:5).map(h=>{
        const w=byKey(h.walletKey)!;
        return <React.Fragment key={h.id}>
          <Rule/>
          <View style={s.split}>
            <T style={s.strong}>{walletName(w)}{w.demo?' (sample)':''}</T>
            <T small tone={h.read?'muted':'blue'}>{h.read?'Read':'New'}</T>
          </View>
          <T>{label(h)}</T>
          <T small>{dollars(h.previousValue)} on {asTime(h.previousAsOf)}</T>
          <T>{dollars(h.value)} on {asTime(h.asOf)}</T>
          <View style={s.split}>
            <Link label="Open wallet" onPress={()=>{commit(current=>local.markRead(current,h.id));select(w);}}/>
            <Link label="Dismiss" onPress={()=>confirmRemove('Dismiss alert?', 'This removes the crossing from this device.',
              ()=>commit(current=>local.dismissAlert(current,h.id)))}/>
          </View>
        </React.Fragment>;
      })}
      {state.history.length>5&&<Link label={more?'Show fewer':'Show all alerts'} onPress={()=>expand(!more)}/>}
    </Panel>;
  const right=state.history.length?<>{history}{rules}</>:<>{rules}{history}</>;
  if(wide)return <Pair left={left} right={right}/>;
  if(composing)return <>
    {!!state.rules.length&&<Link label="View saved alerts" onPress={()=>{compose(false);top();}}/>}
    {left}
  </>;
  return <>
    <Action label="New alert" onPress={()=>{compose(true);top();}}/>
    <Problem text={message}/>
    {right}
  </>;
}
