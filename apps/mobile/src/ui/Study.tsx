import React,{useState} from 'react';
import {Keyboard,View} from 'react-native';
import {key} from '../library';
import {saveNote} from '../study';
import type {MainProps} from './index';
import {Panel,T,s,Choices,Rule} from './controls';
import {Action,Link,Subhead,Pair,Problem,asTime,confirmRemove,Labeled} from './layout';

export function Notebook({app}:{app:MainProps}){
  const [draft,type]=useState('');
  const [filter,search]=useState('');
  const [edit,setEdit]=useState<number>();
  const [error,fail]=useState('');
  const [all,showAll]=useState(false);
  const [pinned,pin]=useState<MainProps['wallet']>();
  const wallet=pinned??app.wallet;
  const notes=app.study.notes.filter(n=>(all||n.wallet===key(wallet))&&
    [n.wallet,n.name,n.text,n.metric].join(' ').toLowerCase().includes(filter.trim().toLowerCase()));
  function cancel(){type('');pin(undefined);setEdit(undefined);fail('');Keyboard.dismiss();}
  function save(){
    try{app.onStudy(state=>saveNote(state,wallet,draft,Date.now(),edit));cancel();search('');}
    catch(e){fail(e instanceof Error?e.message:'Unable to save this note.');}
  }
  return <Pair left={<Panel>
    <Subhead title={wallet.name} detail={wallet.demo?'Sample wallet':wallet.address}/>
    <T small>{wallet.metric} · {wallet.value??'Unknown'} {wallet.unit} · {asTime(wallet.asOf)}</T>
    <Labeled label="Research note" value={draft} onChangeText={v=>{pin(v?wallet:undefined);type(v);}} multiline maxLength={1500}
      style={{minHeight:100,textAlignVertical:'top'}}
      placeholder="What changed? Which trade should you revisit?"/>
    <T small>{edit?'Editing keeps the original wallet reading.':'A new note includes the wallet reading shown above.'} Notes stay here unless you transfer them. Avoid sensitive information.</T>
    <Action label={edit?'Save changes':'Save note'} disabled={!draft.trim()} onPress={save}/>
    {edit&&<Link label="Cancel edit" onPress={cancel}/>}
    <Problem text={error}/>
  </Panel>} right={<Panel>
    <Subhead title="Saved notes" detail={app.study.notes.length+' of 100 notes on this device'}/>
    <Link label={all?'Show this wallet':'Show all wallets'} onPress={()=>showAll(!all)}/>
    <Labeled label="Search notes" value={filter} onChangeText={search} maxLength={150}/>
    {!notes.length&&<T small>No notes in this view.</T>}
    {notes.map(n=><View key={n.id} style={{gap:6}}>
      <Rule/>
      <T style={s.strong}>{n.name}</T>
      {n.transferred&&<T small>Transferred note · Reading unverified</T>}
      <T small selectable>{n.wallet}</T>
      <T selectable>{n.text}</T>
      <T small>{n.metric} · {n.value??'Unknown'} {n.unit} · observed {asTime(n.observed)}</T>
      <T small>Written {asTime(n.written)}</T>
      <View style={s.row}>
        {n.wallet===key(wallet)&&<Link label="Edit note" disabled={!!draft} onPress={()=>{type(n.text);setEdit(n.id);}}/>}
        <Link label="Remove note" remove onPress={()=>confirmRemove('Remove note?','This deletes the note on this device.',()=>{
          app.onStudy(state=>({...state,notes:state.notes.filter(item=>item.id!==n.id)}));
          if(edit===n.id)cancel();
        })}/>
      </View>
    </View>)}
  </Panel>}/>;
}

export function Monitor({app,alerts}:{app:MainProps;alerts:()=>void}){
  const items=app.saved.filter(w=>w.site==='polymarket'&&(w.demo||!app.mode.demo));
  const [chosen,pick]=useState(app.study.target??key(app.wallet));
  const [minutes,choose]=useState(String(app.study.minutes));
  const current=items.find(w=>key(w)===chosen)??items[0];
  const active=items.find(w=>key(w)===app.study.target);
  return <Pair left={<Panel>
    <Subhead title={app.running?'Monitoring '+active?.name:'Choose a saved wallet'}
      detail="One Polymarket wallet at a time. Checks pause when you leave the app. Start again when you return."/>
    {!items.length&&<T>Bookmark a Polymarket wallet on Home to check it here.</T>}
    {!app.running&&items.map(w=><Link key={key(w)} label={(current===w?'Selected · ':'')+w.name+(w.demo?' (sample)':' · '+w.address.slice(-8))} onPress={()=>pick(key(w))}/>)}
    {current&&<>
      {!app.running&&<Choices options={[['5','5 min'],['15','15 min'],['30','30 min']]} value={minutes} change={choose}/>}
      <T small selectable>{current.demo?'Each check advances the sample by one day. No public requests.':'Each check sends this address to Polymarket · '+current.address}</T>
      {app.running?<><T>Every {app.study.minutes} minutes while open</T>
        <Action label="Pause monitor" onPress={app.onPause}/>
        <Link label={current.demo?'Run sample check':'Refresh now'} disabled={app.busy||app.checking} onPress={app.onCheck}/>
      </>:<Action label="Start monitor" disabled={app.busy||app.checking} onPress={()=>app.onMonitor(current,Number(minutes))}/>}
    </>}
  </Panel>} right={<Panel>
    <Subhead title="Notifications" detail="Set thresholds in Alerts. Each crossing appears in the local alert history. No push notifications."/>
    {active&&<T>Last successful check for {active.name} · {app.study.checked?asTime(app.study.checked):'None yet'}</T>}
    <T accessibilityLiveRegion="polite">{app.checking?'Checking wallet…':app.monitorMessage||'Checks are paused.'}</T>
    <Link label="Open alerts" onPress={alerts}/>
  </Panel>}/>;
}
