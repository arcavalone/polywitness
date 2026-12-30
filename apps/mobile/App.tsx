import React, {useEffect, useRef, useState} from 'react';
import {ActivityIndicator, Alert, AppState, Linking, Platform, Pressable, Text, useColorScheme, View} from 'react-native';
import { SafeAreaProvider, SafeAreaView } from 'react-native-safe-area-context';
import { StatusBar } from 'expo-status-bar';
import * as LocalAuth from 'expo-local-authentication';
import Constants from 'expo-constants';
import { fetch as expoFetch } from 'expo/fetch';
import Main from './src/ui';
import { lookup, more, sample, nextExample, setNativeFetch, validate } from './src/data';
import { blank, encode, restore, retainSnapshot, desktopOrigin, remember, toggle, selectedSnapshot, type Library } from './src/library';
import type {Site, Wallet} from './src/types';
import {read,write} from './src/store';
import {desktop, getMode, localTransport, otherPage, otherWallet} from './src/insights/desktop';
import {key,retainPair,forComparison} from './src/library';
import {canReplace,monitorTarget,validateStudy,type Study} from './src/study';
import {dark as darkPalette, light as lightPalette} from './src/ui/controls';
import {validateSignals} from './src/insights/signals.mjs';

const preview=process.env.EXPO_PUBLIC_POLYWITNESS_SAMPLES==='1';
const demoDefault=preview || Platform.OS==='web';
setNativeFetch(preview ? async()=>{throw Error('Sample preview only.');}
  : desktop ? localTransport : Platform.OS==='web'?fetch:expoFetch as typeof fetch);
function confirmAction(title:string, message:string, action:string, ok:()=>void) {
  if (Platform.OS === 'web') {
    if (window.confirm(title + '\n' + message)) ok();
  } else Alert.alert(title, message, [{text:'Cancel', style:'cancel'}, {text:action,onPress:ok}]);
}
function notice(title:string,message:string) {
  if (Platform.OS === 'web') window.alert(title + '\n' + message);
  else Alert.alert(title,message);
}
function launch(raw:string) {
  const url=desktopOrigin(raw);
  if (!url) return notice('Check the private address','Paste the full HTTPS address printed by Polywitness on your computer, including port 8443.');
  confirmAction('Open your paired page?',url+'\nContinue only if this matches the address on your own computer.', 'Open browser', () => {
    Linking.openURL(url).catch(()=>notice('Could not open browser','Open the address printed on your computer in your browser.'));
  });
}
function Mobile() {
  const [lib,setLib] = useState<Library>(blank);
  const latest = useRef(blank);
  const [mode,setMode]=useState({demo:demoDefault,tape:false});
  const [modeAttempt,retryMode]=useState(0);
  useEffect(()=>{
    if(!desktop || preview){void load(demoDefault);return;}
    const controller=new AbortController();
    const clock=setTimeout(()=>controller.abort(),10000);
    let active=true;
    getMode(controller.signal).then(next=>{
      if(!active)return;
      setMode(next);
      void load(next.demo);
    }).catch(()=>{if(active)setGate('offline');}).finally(()=>clearTimeout(clock));
    return ()=>{active=false;clearTimeout(clock);controller.abort();};
  },[modeAttempt]);
  const [samplesOnly,setSamplesOnly]=useState(false);
  function startFresh(temporary:boolean) {
    setSamplesOnly(temporary);
    latest.current=blank;
    setLib(blank);
    select(sample('polymarket'));
    reset(x=>x+1);
    setGate('ready');
  }
  function recover() {
    confirmAction('Clear unreadable data?', 'Permanently remove all local wallets and settings from this app. Your computer is unchanged.', 'Clear',()=>{
      setGate('loading');
      write(encode(blank),mode.demo).then(()=>startFresh(false)).catch(()=>setGate('error'));
    });
  }
  const [wallet,setWallet] = useState(()=>sample('polymarket'));
  const [pair,setPair]=useState<Wallet[]>([]);
  // Extra pages and cursors belong to the exact lookup the user expanded.
  const expanded=useRef(new WeakSet<Wallet>());
  const [running,run]=useState(false);
  const [monitorMessage,report]=useState('');
  const [checking,checkingNow]=useState(false);
  const monitor=useRef<AbortController|null>(null);
  const lastRequest=useRef(0);
  const [gate,setGate] = useState<'loading'|'ready'|'locked'|'error'|'offline'>('loading');
  const [partial,setPartial]=useState<Wallet|null>(null);
  const [busy,setBusy] = useState(false);
  const [error,setError] = useState('');
  const [epoch,reset] = useState(0);
  const verifying=useRef(false);
  const current=useRef<AbortController|null>(null);
  const writes=useRef(Promise.resolve());
  const system=useColorScheme();
  const dark=lib.theme==='dark' || (lib.theme==='system' && system==='dark');
  const palette=dark?darkPalette:lightPalette;
  const color=palette.text;

  function change(next:Library) {
    if(next.study.target!==latest.current.study.target){
      monitor.current?.abort();run(false);report('');
    }
    latest.current=next;
    setLib(next);
    if(samplesOnly)return;
    writes.current=writes.current.then(()=>write(encode(next),mode.demo)).catch(()=>{
      notice('Could not save on this device','Changes may be lost when you close the app. Check storage and try again.');
    });
  }
  function cancel() {
    current.current?.abort();
    setPartial(null);
    current.current=null;
    setBusy(false);
    setError('');
  }
  function study(update:(s:Study)=>Study){
    const state=latest.current;
    change({...state,study:validateStudy(update(state.study),state.saved)});
  }
  function pause(){
    monitor.current?.abort();
    run(false);
    report('Paused. Start again to resume checks.');
  }
  async function checkWallet(){
    if(monitor.current||gate!=='ready'||AppState.currentState!=='active')return;
    if(current.current){report('Skipped while a wallet was loading.');return;}
    const state=latest.current;
    const prior=state.saved.find(w=>key(w)===state.study.target);
    if(!prior||prior.site!=='polymarket'||(!prior.demo&&(mode.demo||samplesOnly)))return;
    if(!prior.demo&&Date.now()-lastRequest.current<60000){report('Wait a minute between public checks.');return;}
    if(!prior.demo)lastRequest.current=Date.now();
    const controller=new AbortController();
    monitor.current=controller;checkingNow(true);
    const timeout=setTimeout(()=>{if(!controller.signal.aborted){controller.abort();report('Check timed out. Kept the saved snapshot.');}},30000);
    try{
      const fresh=prior.demo?nextExample(prior):await lookup(prior.site,prior.address,controller.signal);
      const now=latest.current;
      if(controller.signal.aborted||AppState.currentState!=='active'||current.current||now.study.target!==key(prior)||!now.saved.includes(prior))return;
      if(!canReplace(prior,fresh)||retainSnapshot(now,fresh)){
        report('No complete newer reading. Kept the saved snapshot.');return;
      }
      const next=remember(now,fresh,prior);
      change({...next,study:{...now.study,checked:Date.now()}});
      const update=(w:Wallet)=>key(w)===key(fresh)&&w.asOf<=prior.asOf&&!expanded.current.has(w)?fresh:w;
      setWallet(update);
      setPair(last=>last.map(update));
      const newCount=next.signals.history.filter(a=>!now.signals.history.some(b=>a.id===b.id)).length;
      report(newCount?newCount+' new alert'+(newCount===1?'':'s')+' for '+fresh.name:'Updated '+fresh.name+'. No new crossings.');
    }catch{
      if(!controller.signal.aborted)report('Check failed. Kept the saved snapshot.');
    }finally{
      clearTimeout(timeout);
      if(monitor.current===controller){monitor.current=null;checkingNow(false);}
    }
  }
  useEffect(()=>{
    if(!running||!lib.study.target||gate!=='ready')return;
    const timer=setInterval(()=>void checkWallet(),lib.study.minutes*60000);
    return ()=>clearInterval(timer);
  },[running,lib.study.minutes,lib.study.target,gate,mode.demo,samplesOnly]);
  function select(w:Wallet) {
    cancel();
    setWallet(forComparison(pair,w));
  }
  async function load(demo:boolean) {
    try {
      const raw=await read(demo);
      const state=restore(raw);
      if(demo && [...state.saved,...state.recent].some(w=>!w.demo))throw Error('Expected samples.');
      latest.current=state;
      setLib(state);
      setWallet(selectedSnapshot(state,sample('polymarket')));
      setGate(state.locked?'locked':'ready');
    } catch {setGate('error');}
  }
  useEffect(()=>{
    const sub=AppState.addEventListener('change',state=>{
      if(state!=='active'){
        monitor.current?.abort();run(false);report('');
      }
      if (state!=='active' && latest.current.locked && !verifying.current) {
        cancel();
        setGate('locked');
      }
    });
    return ()=>{sub.remove();current.current?.abort();monitor.current?.abort();};
  },[]);
  async function auth(enable?:boolean) {
    if(verifying.current) return;
    if(Platform.OS==='web' || (Platform.OS==='ios' && Constants.executionEnvironment==='storeClient')) {
      return notice('Device lock unavailable','Use the standalone mobile build for device authentication. Desktop pairing has its own browser lock.');
    }
    verifying.current=true;
    try {
      const result=await LocalAuth.authenticateAsync({promptMessage:'Unlock Polywitness',cancelLabel:'Cancel'});
      if(result.success) {
        if(enable!==undefined) change({...latest.current,locked:enable});
        setGate(AppState.currentState==='background' && latest.current.locked?'locked':'ready');
      } else if(!['user_cancel','system_cancel'].includes(result.error)) {
        notice('Could not unlock','Check your device passcode or biometric settings and try again.');
      }
    } catch {notice('Could not unlock','Device authentication is unavailable.');}
    finally {verifying.current=false;}
  }
  async function request(site:Site,raw:string,previous?:Wallet) {
    monitor.current?.abort();
    cancel();
    if(samplesOnly || mode.demo) return setError('This preview uses samples. Open the app in public mode for lookups.');
    const address=raw.trim();
    if(!validate(site,address)) return setError('Check the public address for this site.');
    const controller=new AbortController();
    current.current=controller;
    setBusy(true);
    try {
      const w=desktop && site!=='polymarket'
        ? await (previous?otherPage(previous,controller.signal):otherWallet(site,address,controller.signal))
        : await (previous ? more(previous,controller.signal) : lookup(site,address,controller.signal));
      if(current.current!==controller)return;
      const old=previous ? undefined : retainSnapshot(latest.current,w);
      if(old) {
        setPartial({...w,failedParts:w.failedParts?.length?w.failedParts:['Partial refresh']});
        setWallet(old);
        setError('Refresh incomplete. Showing the previous snapshot with its original date.');
        return;
      }
      if(previous&&w!==previous)expanded.current.add(w);
      setPair(last=>retainPair(last,w));
      setWallet(w);
      // Paging a held view must not roll back the newer saved watch reading.
      if(!previous||selectedSnapshot(latest.current,w).asOf<=w.asOf)change(remember(latest.current,w));
    } catch (e) {
      if(current.current===controller) setError(e instanceof Error ? e.message : 'Could not read that wallet. Try again.');
    } finally {
      if(current.current===controller){current.current=null;setBusy(false);}
    }
  }
  function save(w:Wallet) {
    const id=key(w);
    const group=latest.current.signals.groups.some(g=>g.members.includes(id));
    const ruled=latest.current.signals.rules.some(r=>r.walletKey===id);
    const commit=()=>{
      try{change(toggle(latest.current,w));}
      catch{notice('Watchlist full','Remove a saved wallet before adding another.');}
    };
    if(group||ruled)confirmAction('Remove saved wallet?', 'Remove it from every group and clear its rules and alert history.', 'Remove',commit);
    else commit();
  }
  function chooseSample(site:Site,alternate=false) {
    const w=sample(site,alternate);
    select([...latest.current.saved,...latest.current.recent].find(x=>key(x)===key(w))??w);
  }
  function saveExamples() {
    let state=latest.current;
    try{
      for(const b of [false,true]){
        const w=sample('polymarket',b);
        if(!state.saved.some(x=>key(x)===key(w)))state=toggle(state,state.recent.find(x=>key(x)===key(w))??w);
      }
      change(state);
    }catch{notice('Watchlist full','Make room for both sample wallets.');}
  }
  const clear=()=>confirmAction('Clear on this device?', 'Remove wallets, groups, alerts, research notes, local history and preferences. Your computer is unchanged.', 'Clear',()=>{
    pause();report('');
    select(sample('polymarket'));
    setPair([]);
    change({...blank,locked:latest.current.locked});
    reset(x=>x+1);
  });
  return <SafeAreaView style={{flex:1,backgroundColor:palette.bg}}>
    <StatusBar style={dark?'light':'dark'} />
    {gate==='ready' ? <Main samplesOnly={samplesOnly} mode={{...mode,demo:mode.demo||samplesOnly}}
      study={lib.study} onStudy={study} running={running} checking={checking} monitorMessage={monitorMessage}
      onMonitor={(w,minutes)=>{study(s=>monitorTarget(s,w,minutes));run(true);report('Scheduled checks started.');}}
      onPause={pause} onCheck={()=>void checkWallet()}
      previous={lib.previous} signals={lib.signals} onSignals={update=>{
        const state=latest.current;
        change({...state,signals:validateSignals(update(state.signals,state.saved),state.saved)});
      }}
      onNewExample={()=>{
        if(!wallet.demo)return;
        const w=sample(wallet.site,wallet.address==='Sample B');
        select(w);
        change(remember(latest.current,w));
      }}
      onExamples={saveExamples}
      onAdvance={()=>{const w=nextExample(wallet);select(w);change(remember(latest.current,w,wallet));}} key={epoch} wallet={wallet} alternate={sample(wallet.site,true)}
      pair={pair}
      acceptPartial={partial ? ()=>{cancel();setPair(last=>retainPair(last,partial));setWallet(partial);change(remember(latest.current,partial));} : undefined}
      saved={lib.saved} recent={lib.recent} dark={dark} theme={lib.theme} lockedOnExit={lib.locked}
      error={error} busy={busy} onLookup={(site,address)=>void request(site,address)}
      onSelect={select} onSample={chooseSample}
      onMore={()=>void request(wallet.site,wallet.address,wallet)}
      onSave={save}
      onTheme={theme=>change({...latest.current,theme})} onDesktop={samplesOnly||mode.demo?()=>notice("Samples only","Use the standalone app to connect."):launch}
      onClear={samplesOnly?()=>startFresh(true):clear} onLockSetting={enabled=>{if(!samplesOnly)void auth(enabled);}} />
      : <View style={{flex:1,justifyContent:'center',alignItems:'center',gap:20,padding:22}}>
        <Text style={{color,fontSize:24,fontWeight:'700'}}>Polywitness</Text>
        {gate==='loading'?<ActivityIndicator/>:gate==='offline'?<>
          <Text style={{color}}>Could not verify the desktop mode. Wallets are closed.</Text>
          <Pressable accessibilityRole="button" style={{padding:16,backgroundColor:palette.button,borderRadius:12}}
            onPress={()=>{setGate('loading');retryMode(i=>i+1);}}>
            <Text style={{color:palette.white,fontWeight:'600'}}>Retry connection</Text>
          </Pressable>
        </>:<>
          <Text style={{color}}>{gate==='error'?'Saved data could not be read. Nothing was overwritten.':'Locked on this device'}</Text>
          <Pressable accessibilityRole="button" style={{padding:16,backgroundColor:palette.button,borderRadius:12}}
            onPress={()=>gate==='error'?void load(mode.demo):void auth()}>
            <Text style={{color:palette.white,fontWeight:'600'}}>{gate==='error'?'Try again':'Unlock'}</Text>
          </Pressable>
          {gate==='error' && <>
            <Pressable accessibilityRole="button" style={{padding:14}} onPress={()=>startFresh(true)}>
              <Text style={{color}}>Try samples without saving</Text>
            </Pressable>
            <Pressable accessibilityRole="button" style={{padding:14}} onPress={recover}>
              <Text style={{color}}>Clear local data</Text>
            </Pressable>
          </>}
        </>}
      </View>}
  </SafeAreaView>;
}
export default function App() {return <SafeAreaProvider><Mobile/></SafeAreaProvider>;}
