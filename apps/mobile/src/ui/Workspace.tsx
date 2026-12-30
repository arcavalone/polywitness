/* Hallmark | app scope | Polywitness, docs/DESIGN.md
   Show a dated reading, an explanation and an executable next step in sequence.
   The two-component change strip is only drawn for a complete, aligned split. */
import React from 'react';
import {View} from 'react-native';
import {ArrowRight,Bell,BookOpen,Bookmark,ChevronRight,Monitor,Radio,Settings,UsersRound,Workflow} from 'lucide-react-native';
import {Link,Pair,Subhead,ink,signed,asTime,confirmRemove} from './layout';
import {Panel,Rule,T,Tap,s,useColors} from './controls';
import {changesFor} from './Changes';
import type {MainProps} from './index';

export type Destination='Groups'|'Alerts'|'Monitor'|'Notebook'|'Settings'|'Desktop'|'Guide'|'Workspace';

export function Walkthrough({app,change,compare,simulate,hide}:{
  app:MainProps;change:()=>void;compare:()=>void;simulate:()=>void;hide?:()=>void;
}){
  const c=useColors();
  const w=app.wallet;
  const bridge=changesFor(app);
  const parts=bridge?.rows.filter(x=>x.k==='realized'||x.k==='unrealized')??[];
  const scale=parts.reduce((n,r)=>n+Math.abs(r.delta??0),0);
  const canSplit=bridge&&w.site==='polymarket'&&bridge.remainder===0&&!bridge.incomplete&&
    !bridge.mismatched&&bridge.clock!=='unordered'&&scale>0;
  return <Panel>
    <View style={s.split}>
      <T tone="muted" style={s.strong}>{w.demo?'Sample walkthrough':'Research guide'}</T>
      {hide&&<Link label="Dismiss" onPress={hide}/>}
    </View>
    <T style={s.title}>{bridge?'What moved '+w.name+'’s '+(w.unit==='USD'?'PnL':'balance')+'?':'Start with a second reading'}</T>
    {bridge?<View style={{gap:9}}>
      <View style={s.split}>
        <T tone={ink(bridge.delta)} style={{fontSize:26,fontWeight:'700'}}>{signed(bridge.delta,w.unit)}</T>
        <T small>{bridge.clock==='unordered'?'Source clocks conflict':'Since '+asTime(bridge.begin)}</T>
      </View>
      {canSplit&&<>
        <View style={{flexDirection:'row',gap:3,height:8}}>
          {parts.map((p,i)=>p.delta!==0&&<View key={p.k} style={{flex:Math.abs(p.delta!),backgroundColor:i?c.muted:c.blue,borderRadius:3}}/>)}
        </View>
        {parts.map((p,i)=><View style={s.row} key={p.k}>
          <View style={{backgroundColor:i?c.muted:c.blue,width:9,height:9,borderRadius:2}}/>
          <T style={s.grow}>{p.label}</T><T style={s.strong}>{signed(p.delta)}</T>
        </View>)}
        <T small>Bar lengths show absolute changes. Check the totals and the trades behind this interval.</T>
      </>}
      {!canSplit&&<T small>Compare the source readings and check what the available activity can explain.</T>}
    </View>:<T small>Load the wallet again after its next update. Two observations let you compare the figures side by side.</T>}
    <Tap primary onPress={change} style={s.row}>
      <T tone="white" style={s.strong}>{bridge?'Review the change':'Check readings'}</T><ArrowRight size={18} color={c.white}/>
    </Tap>
    <Rule/>
    <Tap style={s.split} onPress={compare}>
      <View style={s.grow}>
        <T tone="blue" style={s.strong}>Compare two wallets</T>
        <T small>Check their activity over the same dates.</T>
      </View>
      <ChevronRight color={c.blue} size={18}/>
    </Tap>
    <Tap style={s.split} onPress={simulate}>
      <View style={s.grow}>
        <T tone="blue" style={s.strong}>Replay five sample orders</T>
        <T small>See partial fills and a gap in the book.</T>
      </View>
      <ChevronRight color={c.blue} size={18}/>
    </Tap>
  </Panel>;
}

export function LibraryHome({app,open,desktop,watchlist,prepare}:{
  app:MainProps;open:(k:Destination)=>void;desktop:boolean;watchlist:React.ReactNode;prepare:(key:string)=>void;
}){
  const c=useColors();
  function entry(destination:Destination,Icon:typeof Bell,label:string,hint:string){
    return <Tap onPress={()=>open(destination)} style={{...s.row,alignItems:'center',paddingVertical:6}}>
      <Icon size={20} color={c.blue}/>
      <View style={[s.grow,{gap:3}]}><T style={s.strong}>{label}</T><T small>{hint}</T></View>
      <ChevronRight size={17} color={c.muted}/>
    </Tap>;
  }
  const n=app.study.notes.length;
  const alerts=app.signals.history.filter(h=>!h.read).length;
  return <Pair left={<>
    <Panel>
      <Subhead title="Saved research" detail="On this device"/>
      {entry('Notebook',BookOpen,'Research notebook',n+' saved '+(n===1?'note':'notes'))}
      {entry('Groups',UsersRound,'Wallet groups',app.signals.groups.length+' groups')}
      {entry('Alerts',Bell,'Alert history',alerts+' unread')}
      {entry('Monitor',Radio,'Wallet monitor',app.running?'Running in this app':'Check an individual wallet')}
      {entry('Workspace',Workflow,'Research workspace',app.mode.workspace?'Desktop watch, sync and transfer':'Transfer notes, wallets and markets')}
    </Panel>
    {!!app.study.references?.length&&<Panel>
      <Subhead title="Wallet references" detail="Transferred names are unverified. Check the address before looking up a wallet."/>
      {app.study.references.map(r=><View key={r.wallet} style={{gap:4}}>
        <Rule/>
        <T style={s.strong}>{r.name}</T><T small selectable>{r.wallet}</T>
        <View style={s.split}>
          {(!app.mode.demo||r.wallet.startsWith('demo:'))&&<Link disabled={app.busy}
            label={r.wallet.startsWith('demo:')?'Open example':'Fill lookup form'} onPress={()=>prepare(r.wallet)}/>}
          <Link remove label="Remove reference" onPress={()=>confirmRemove('Remove wallet reference?',
            'Remove this address from device references. The watchlist is unchanged.',()=>
              app.onStudy(study=>({...study,references:study.references?.filter(x=>x.wallet!==r.wallet)})))}/>
        </View>
      </View>)}
    </Panel>}
    <Panel>
      {entry('Guide',Bookmark,'Open walkthrough','Changes, comparisons and replay')}
      {!desktop&&entry('Desktop',Monitor,'Connect to desktop','Open the private link from your computer')}
      {entry('Settings',Settings,'Settings','Appearance, device lock and local data')}
    </Panel>
  </>} right={watchlist}/>;
}
