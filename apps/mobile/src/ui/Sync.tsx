// Hallmark • app scope. The two columns always name source and destination.
import React,{useEffect,useRef,useState} from 'react';
import {Platform,View} from 'react-native';
import {ArrowLeftRight,ArrowLeft,ArrowRight,Square,SquareCheck} from 'lucide-react-native';
import type {MainProps} from './index';
import type {Service} from './Monitoring';
import {Monitoring} from './Monitoring';
import {Choices,Panel,T,Tap,s,useColors,Rule} from './controls';
import {Action,Problem,asTime,confirmRemove,Labeled,Link,Pair,Subhead} from './layout';
import {workspaceRequest} from '../insights/service';
import {
  additions,combine,count,emptyDocument,localResearch,verifyVersions,readDocument,importDocument,validateDocument,
  type Document,type Versions,type Identity,type WalletScope,
} from '../insights/research';

const message=(e:unknown)=>e instanceof Error?e.message:'Could not read this copy.';
const size=(d:Document)=>[ [d.notes.length,'note'],[d.wallets.length,'wallet'],[d.markets.length,'market'] ]
  .map(([n,k])=>n+' '+k+(n===1?'':'s')).join(' · ');

function Contents({doc,caption,expanded=false,what}:{doc:Document;caption:string;expanded?:boolean;what?:string}){
  const [show,toggle]=useState(expanded);
  return <View style={{gap:5}}>
    <T style={s.strong}>{caption}</T>
    <T small>{size(doc)}</T>
    {!!count(doc)&&<Link label={(show?'Hide ':'Show ')+(what??caption.toLowerCase())} onPress={()=>toggle(!show)}/>}
    {show&&<>
      {doc.wallets.map(w=><View key={w.wallet} style={{gap:4}}>
        <T>{w.name}</T><T small selectable>{w.wallet}</T>
      </View>)}
      {doc.notes.map((n,i)=><View key={i} style={s.list}>
        <Rule/>
        <T style={s.strong}>{n.name} · {asTime(n.written)}</T>
        <T small selectable>{n.wallet}</T>
        <T selectable>{n.text}</T>
        <T small>{n.metric} · {n.value??'Unknown'} {n.unit} · {asTime(n.observed)}</T>
      </View>)}
      {doc.markets.map(m=><T small key={m} selectable>{m}</T>)}
    </>}
  </View>;
}

function WalletPicker({scope,choose}:{scope:WalletScope;choose:(v:WalletScope)=>void}){
  return <>
    <T small>Each copy holds up to 60 wallets. Choose which wallet IDs to send. Each note still includes its wallet ID.</T>
    <Choices options={[[ 'all','All' ],['saved','Saved only'],['references','Imported only'],['none','No wallets']]}
      value={scope} change={choose}/>
  </>;
}

function Transfer({app,demo}:{app:MainProps;demo:boolean}){
  const c=useColors();
  const [scope,choose]=useState<WalletScope>('all');
  const [include,pick]=useState({wallets:true,markets:true,notes:true});
  const [sent,show]=useState('');
  const [draft,edit]=useState('');
  const [preview,stage]=useState<Document>();
  const [warning,warn]=useState('');
  const [problem,fail]=useState('');
  const [result,tell]=useState('');
  const [copied,confirm]=useState(false);
  const selected=localResearch(app.study,app.saved,demo,include,scope);
  const local=localResearch(app.study,app.saved,demo);
  const fresh=preview&&additions(local,preview);
  function generate(){
    try{show(JSON.stringify(validateDocument(selected,demo)));warn('');confirm(false);}
    catch(e){warn(message(e));}
  }
  function review(){
    fail('');tell('');stage(undefined);
    try{stage(readDocument(draft,demo));}
    catch(e){fail(message(e));}
  }
  function accept(){
    if(!preview||!fresh)return;
    try{
      app.onStudy(study=>importDocument(study,app.saved,preview,demo));
      stage(undefined);edit('');tell('Added to this library · '+size(fresh));fail('');
    }catch(e){fail(message(e));}
  }
  const toggles={notes:'Notes and readings',wallets:'Wallet references',markets:'Starred markets'};
  return <Pair left={<Panel>
    <Subhead title="Send a copy" detail={demo?'Sample library':'Public wallet library'}/>
    <T small>Choose what to include. The text is unencrypted. Use a private channel you trust and keep sensitive notes out.</T>
    {(Object.keys(toggles) as (keyof typeof toggles)[]).map(k=>{
      const Icon=include[k]?SquareCheck:Square;
      return <Tap key={k} accessibilityLabel={toggles[k]} accessibilityState={{selected:include[k]}}
        style={{...s.row,paddingHorizontal:12,backgroundColor:include[k]?c.chosen:c.raised}}
        onPress={()=>{pick({...include,[k]:!include[k]});show('');warn('');}}>
        <T style={s.grow}>{toggles[k]}</T>
        <Icon size={21} color={include[k]?c.blue:c.muted}/>
      </Tap>;
    })}
    {include.wallets&&(local.wallets.length>60||scope!=='all')&&
      <WalletPicker scope={scope} choose={v=>{choose(v);show('');warn('');}}/>}
    <Contents doc={selected} caption="Selected items"/>
    <Action label="Prepare transfer" disabled={!count(selected)||selected.wallets.length>60} onPress={generate}/>
    <Problem text={warning}/>
    {!!sent&&<>
      <Labeled label="Transfer text" value={sent} multiline selectTextOnFocus readOnly
        style={{height:108,textAlignVertical:'top'}} hint="Select all and copy. Paste it into Receive a copy on the other device."/>
      {Platform.OS==='web'&&!!navigator.clipboard?.writeText&&<Link label={copied?'Copied':'Copy text'} onPress={()=>{
        navigator.clipboard.writeText(sent).then(()=>confirm(true)).catch(()=>warn('Select the text and copy it manually.'));
      }}/>}
      <Link label="Hide transfer text" onPress={()=>show('')}/>
    </>}
  </Panel>} right={<Panel>
    <Subhead title="Receive a copy" detail="Paste a transfer from a trusted device."/>
    <Labeled label="Paste research text" value={draft} multiline onChangeText={v=>{edit(v);stage(undefined);tell('');fail('');}}
      style={{height:108,textAlignVertical:'top'}} maxLength={320001} placeholder="Paste the entire export"/>
    <Link label="Review incoming items" disabled={!draft} onPress={review}/>
    {!!draft&&<Link label="Discard text" onPress={()=>{stage(undefined);edit('');fail('');}}/>}
    <Problem text={problem}/>
    {!!result&&<T tone="blue" accessibilityRole="alert">{result}</T>}
    {fresh&&preview&&<>
      <Rule/>
      {count(fresh)>0?<><Contents caption="New items" doc={fresh} expanded/>
        <T small>Review the wallet IDs and text. Names and readings are unverified. Edits stay as separate notes. Importing never starts checks or fetches a wallet.</T>
        <Action label="Add to this library" onPress={accept}/></>:<T>Everything here is already in your library.</T>}
      <T small>{count(preview)-count(fresh)} already present</T>
    </>}
  </Panel>}/>;
}

function Managed({app,desk}:{app:MainProps;desk:Identity}){
  const c=useColors();
  const [scope,choose]=useState<WalletScope>('all');
  const [copy,loaded]=useState<Versions>();
  const [busy,wait]=useState(false);
  const [error,warn]=useState('');
  const [status,tell]=useState('');
  const controller=useRef<AbortController|null>(null);
  useEffect(()=>()=>{controller.current?.abort();controller.current=null;},[]);
  const local=localResearch(app.study,app.saved,desk.demo);
  const remote=copy?.current??emptyDocument(desk.demo);
  const selected=scope==='all'?local:localResearch(app.study,app.saved,desk.demo,undefined,scope);
  const incoming=(d:Document)=>scope==='none'?{...d,wallets:[]}:d;
  const here=additions(local,incoming(remote));
  const there=additions(remote,selected);
  const overflow=remote.wallets.length+there.wallets.length>60||
    (app.study.references?.length??0)+here.wallets.length>60;
  const changed=count(here)+count(there);
  async function run(action:'pull'|'sync'|'replace'|'restore'|'erase'){
    if(controller.current||(action!=='pull'&&!copy))return;
    const op=new AbortController();
    controller.current=op;wait(true);warn('');tell('');
    const timeout=setTimeout(()=>op.abort(),8000);
    try{
      const request={instance:desk.instance,space:desk.space,demo:desk.demo};
      let body:object;
      if(action==='pull')body={...request,action};
      else if(action==='sync'||action==='replace'){
        if(action==='sync')importDocument(app.study,app.saved,incoming(remote),desk.demo);
        const document=action==='sync'?combine(remote,selected):validateDocument(local,desk.demo);
        body={...request,action:'publish',base:copy!.generation,document};
      }else body={...request,action,base:copy!.generation};
      const next=verifyVersions(await workspaceRequest(body,op.signal),desk);
      if(controller.current!==op)return;
      loaded(next);
      if(action==='sync'){
        if(!next.current)throw Error('Compare the two copies again.');
        app.onStudy(s=>importDocument(s,app.saved,incoming(next.current!),desk.demo));
        tell(scope==='all'?'Both copies combined. Check Library for the new items.':'Selected items synced. Other wallets stayed in place.');
      }else if(action==='replace')tell('Saved this device’s copy on the desktop.');
      else if(action==='erase')tell('Removed both saved desktop versions.');
      else if(action==='restore')tell('Previous desktop version restored. The device copy is unchanged.');
    }catch(e){
      if(controller.current===op){
        loaded(undefined);
        warn(op.signal.aborted?'The result is unknown. Compare again before retrying.':message(e));
      }
    }finally{
      clearTimeout(timeout);
      if(controller.current===op){controller.current=null;wait(false);}
    }
  }
  return <Pair left={<Panel>
    <Subhead title="This device" detail={desk.demo?'Sample library':'Public wallet library'}/>
    {(scope!=='all'||overflow)&&<>
      <WalletPicker scope={scope} choose={v=>{if(!busy){choose(v);tell('');warn('');}}}/>
      <T small>Choose “No wallets” to keep both wallet lists unchanged.</T>
    </>}
    <Contents doc={selected} caption={scope==='all'?'Device items':'Selected device items'}/>
    <Rule/>
    <T small>Compare and combine notes, wallet references and starred markets. Different edits stay as separate notes. Wallet IDs take priority over labels. Alerts and settings stay separate.</T>
    <T small>Both copies are local and unencrypted. Use Transfer to reach a different computer or a phone.</T>
    <View style={s.row}><ArrowLeftRight color={c.blue} size={19}/>
      <Link label={copy?'Compare again':'Compare with desktop'} disabled={busy} onPress={()=>void run('pull')}/>
    </View>
    <Problem text={error}/>
    {!!status&&<T accessibilityRole="alert" tone="blue">{status}</T>}
  </Panel>} right={<Panel>
    <Subhead title="Desktop workspace" detail={'Local store '+desk.space.slice(0,8)+(copy?' · Version '+copy.generation:'')}/>
    {!copy?<T small>{busy?'Checking the workspace…':'Compare first. Nothing changes until you choose a save action.'}</T>:<>
      {!copy.current?<T small>There is no copy in this workspace yet.</T>:<Contents doc={remote} caption="Desktop items"/>}
      {!!changed?<View style={s.list}>
        <Rule/>
        {!!count(there)&&<View style={s.row}><ArrowRight color={c.blue} size={18}/>
          <View style={s.grow}><Contents doc={there} caption="Add to desktop" what="outgoing items"/></View></View>}
        {!!count(here)&&<View style={s.row}><ArrowLeft color={c.blue} size={18}/>
          <View style={s.grow}><Contents doc={here} caption="Add to device" what="incoming items"/></View></View>}
        {overflow&&<T small>This selection exceeds a wallet limit. Choose a smaller group or leave wallets out.</T>}
        <Action label={scope==='all'?'Sync both copies':'Sync selected items'} disabled={busy||overflow} onPress={()=>void run('sync')}/>
      </View>:<T tone="blue">{scope!=='all'?'No changes in the selected items.':copy.current?'Both copies contain the same items.':'Add a note, wallet or market to begin.'}</T>}
      {copy.current&&<>
        <Rule/>
        {scope==='all'&&local.wallets.length<=60&&
          <T small>Removing an item from this device leaves it on the desktop. To apply removals, replace the desktop copy. The workspace keeps one previous version.</T>}
        {scope==='all'&&local.wallets.length<=60&&count(here)>0&&count(local)>0&&<Link label="Replace desktop copy" disabled={busy} onPress={()=>
          confirmRemove('Replace the desktop copy?',count(here)+' desktop items will be left out. Your last desktop copy becomes the recovery version.',()=>void run('replace'))}/>}
        {copy.previous&&<>
          <Contents doc={copy.previous} caption="Previous version"/>
          <Link label="Restore previous version" disabled={busy} onPress={()=>confirmRemove('Restore the previous desktop version?',
            'Swap the two desktop copies. Your device library will stay unchanged.',()=>void run('restore'))}/>
        </>}
        <Link label="Remove desktop copies" remove disabled={busy} onPress={()=>confirmRemove('Remove both desktop versions?',
          'This removes current and recovery copies from the workspace. Device data and the desktop watch are unchanged.',()=>void run('erase'))}/>
      </>}
    </>}
  </Panel>}/>;
}

export function WorkspacePanel({app,service}:{app:MainProps;service:Service}){
  const [view,tab]=useState(service.enabled?'watch':'transfer');
  const [scope,choose]=useState(app.mode.demo||app.wallet.demo?'sample':'public');
  if(app.samplesOnly)return <Panel><T>Reopen the saved library to transfer research.</T></Panel>;
  return <>
    <Choices options={service.enabled?
      [['watch','Desktop watch'],['sync','Sync'],['transfer','Transfer']]:
      [['transfer','Transfer'],['watch','Desktop watch']]} value={view} change={tab}/>
    {view==='watch'&&<Monitoring app={app} service={service}/>}
    {view==='sync'&&service.enabled&&(service.status?
      <Managed key={service.status.instance} app={app} desk={service.status}/>:
      <Panel><Problem text={service.error}/><Link label="Reload workspace" onPress={()=>void service.send()}/></Panel>)}
    {view==='transfer'&&<>
      {!app.mode.demo&&<Choices options={[[ 'sample','Samples' ],['public','Public wallets']]} value={scope} change={choose}/>}
      <Transfer key={scope} app={app} demo={app.mode.demo||scope==='sample'}/>
    </>}
  </>;
}
