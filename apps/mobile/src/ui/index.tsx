import React, { useRef,useState } from 'react';
import {
  ActivityIndicator, Image, KeyboardAvoidingView, Platform, ScrollView, Switch, View,
  type KeyDownEvent,
} from 'react-native';
import { ChartNoAxesCombined, House, Search,ChartNoAxesColumn,ChevronLeft,Bell,UsersRound,Compass,LibraryBig } from 'lucide-react-native';
import type { Wallet, Site, Period } from '../types';
import { Choices, dark, Field, light, Palette, Panel, Rule, s, T, Tap, useColors } from './controls';
import { History } from './history';
import {Link,Pair,Subhead,useWide} from './layout';
import {Discovery} from './Discovery';
import {Changes,changesFor,type Trade} from './Changes';
import {Alerts,Groups} from './Signals';
import {Notebook,Monitor as WalletMonitor} from './Study';
import type {Study} from '../study';
import {Replay} from './Replay';
import {LibraryHome,Walkthrough,type Destination} from './Workspace';
import {useLocalService} from './Monitoring';
import {WorkspacePanel} from './Sync';
import {TraderDNA} from './TraderDNA';
import {desktop} from '../insights/desktop';
import type {Signals} from '../insights/signals.mjs';
import {identity,type Baseline} from '../insights/evidence';
import { Compare, Screen, Profile, Records, sites, WalletRows } from './wallets';

export type MainProps = {
  wallet: Wallet;
  alternate: Wallet;
  acceptPartial?:()=>void;
  samplesOnly:boolean;
  pair:Wallet[];
  study:Study;
  onStudy:(update:(s:Study)=>Study)=>void;
  running:boolean;checking:boolean;monitorMessage:string;
  onMonitor:(w:Wallet,minutes:number)=>void;onPause:()=>void;onCheck:()=>void;
  previous:Baseline[];
  mode:{demo:boolean;tape:boolean;library?:boolean;workspace?:boolean};
  signals:Signals;
  onSignals:(update:(state:Signals,saved:Wallet[])=>Signals)=>void;
  onNewExample:()=>void;
  onExamples:()=>void;
  onAdvance:()=>void;
  saved: Wallet[];
  recent: Wallet[];
  busy: boolean;
  error: string;
  dark: boolean;
  theme: 'system' | 'light' | 'dark';
  lockedOnExit: boolean;
  onTheme: (t: 'system' | 'light' | 'dark') => void;
  onLockSetting: (enable: boolean) => void;
  onClear: () => void;
  onLookup: (site: Site, address: string) => void;
  onSample: (site: Site, alternate?:boolean) => void;
  onSelect: (wallet: Wallet) => void;
  onSave: (wallet: Wallet) => void;
  onMore: () => void;
  onDesktop: (url: string) => void;
};

const tabs = { Home: House, Discover: Compass, Analyze: ChartNoAxesCombined, Replay: ChartNoAxesColumn, Library: LibraryBig };
type Tab = keyof typeof tabs;
const tabNames=Object.keys(tabs) as Tab[];
const web=Platform.OS==='web';

// The five sections reuse one panel. Keep the tab strip a single stop on
// the web. Native platforms own their keyboard and accessibility navigation.
function webTab(name:Tab,index:number,active:boolean,navigate:(name:Tab)=>void){
  if(!web)return {};
  return {
    nativeID:'pw-tab-'+name,
    'aria-controls':'pw-content',
    tabIndex:active?0 as const:-1 as const,
    onKeyDown:(event:KeyDownEvent)=>{
      const e=event.nativeEvent;
      if(e.altKey||e.metaKey||e.ctrlKey||e.shiftKey)return;
      const count=tabNames.length;
      let next:number;
      switch(e.key){
        case 'ArrowLeft':next=(index+count-1)%count;break;
        case 'ArrowRight':next=(index+1)%count;break;
        case 'Home':next=0;break;
        case 'End':next=count-1;break;
        case ' ':event.preventDefault();if(!e.repeat)navigate(name);return;
        default:return;
      }
      event.preventDefault();
      const destination=tabNames[next];
      if(destination!==name)navigate(destination);
      document.getElementById('pw-tab-'+destination)?.focus();
    },
  };
}

function Desktop({ open }: { open: MainProps['onDesktop'] }) {
  const [url, setUrl] = useState('');
  return <>
    <T accessibilityRole="header" style={s.heading}>Connect to desktop</T>
    <Panel>
      <T>Connect both devices to Tailscale. On your computer, run the command below and copy the private link.</T>
      <T selectable style={s.strong}>polywitness phone</T>
      <Field accessibilityLabel="Private desktop link" placeholder="Paste private HTTPS address"
        keyboardType="url" value={url} onChangeText={setUrl} />
      <Tap primary disabled={!url.trim()} onPress={() => open(url.trim())}>
        <T tone="white" style={s.strong}>Open in browser</T>
      </Tap>
      <T small>For a new pairing, enter the desktop code in your browser. Confirm the phone on your computer, then unlock on your phone.</T>
    </Panel>
    <Panel>
      <T accessibilityRole="header" style={s.title}>Saved audits</T>
      <T>Look up a Polymarket wallet in the paired browser to open its saved audit.</T>
      <Rule />
      <T accessibilityRole="header" style={s.title}>Recorded books</T>
      <T>Select a recording on your computer to view its order books in the paired browser. Keep the computer online.</T>
      <Rule />
      <T accessibilityRole="header" style={s.title}>Collection</T>
      <T>The paired browser can start and stop collection only when you enable it on your computer for that wallet. Otherwise, access is read only.</T>
    </Panel>
  </>;
}

function Settings({ app }: { app: MainProps }) {
  const c = useColors();
  return <>
    <T accessibilityRole="header" style={s.heading}>Settings</T>
    <Panel>
      <T accessibilityRole="header" style={s.title}>Appearance</T>
      <Choices options={[['system', 'System'], ['light', 'Light'], ['dark', 'Dark']]}
        value={app.theme} change={app.onTheme} />
    </Panel>
    <Panel>
      <View style={s.row}>
        <T style={[s.title, s.grow]}>Lock when I leave</T>
        <Switch disabled={app.samplesOnly||Platform.OS==='web'} accessibilityLabel="Lock when I leave" value={app.lockedOnExit}
          onValueChange={app.onLockSetting} trackColor={{ true: c.button }} />
      </View>
      <T small>{Platform.OS==='web'?'Device authentication requires the native app.':'Device authentication hides the app on return. It is unavailable in Expo Go on iPhone.'} Snapshots are not encrypted by the app and may appear in device backups.</T>
      <Rule />
      <T accessibilityRole="header" style={s.title}>Local data</T>
      <T>Watchlists, notes, groups and alert history are saved on this device. Public lookups and refreshes send the address to the selected venue or its network.</T>
      {app.mode.workspace&&<T small>Clearing this browser leaves the desktop workspace and its checks running. Manage those separately in Library.</T>}
      <Tap disabled={app.busy} onPress={app.onClear}>
        <T tone="red" style={s.strong}>{app.samplesOnly?'Reset samples':'Clear local data'}</T>
      </Tap>
    </Panel>
    <T small>Polywitness is independent of Polymarket, Hyperliquid and Pump.fun.</T>
  </>;
}

type Detail=Destination|'Changes'|'Trader DNA';
function Main(app: MainProps) {
  const service=useLocalService(app);
  const c = app.dark ? dark : light;
  const scroll=useRef<React.ComponentRef<typeof ScrollView>>(null);
  const top=()=>scroll.current?.scrollTo({y:0,animated:false});
  const wide=useWide();
  const [tab,setTab]=useState<Tab>('Home');
  const [compareMode,showComparison]=useState(false);
  const [example,setExample]=useState(false);
  const [detail,setDetail]=useState<Detail>();
  const [selection,chooseTrade]=useState<{owner:string;row:Trade}>();
  const [group,pickGroup]=useState<number>();
  const [site,setSite]=useState<Site>(app.wallet.site);
  const [drafts,setDrafts]=useState<Partial<Record<Site,string>>>({});
  const [period,setPeriod]=useState<Period>('all');
  const w=app.wallet;
  const owner=identity(w);
  const trade=selection?.owner===owner?selection.row:undefined;
  const unread=app.signals.history.filter(h=>!h.read).length;
  const address=drafts[site]??'';
  const canLoad=!app.busy && !!address.trim() && !app.mode.demo;
  const current=detail??(tab==='Analyze'&&compareMode?'Compare':tab);
  function navigate(name:Tab){
    setDetail(undefined);chooseTrade(undefined);pickGroup(undefined);setTab(name);
    showComparison(false);setExample(false);
    if(name==='Analyze')setSite(w.site);
    top();
  }
  function open(name:Detail){
    chooseTrade(undefined);pickGroup(undefined);setDetail(name);
  }
  const replay=(row:Trade)=>{navigate('Replay');chooseTrade({owner,row});};
  const explore=()=>navigate('Analyze');
  const compare=()=>{navigate('Analyze');showComparison(true);};
  const guide=(dismissible=false)=><Walkthrough app={app} change={()=>open('Changes')} compare={compare}
    simulate={()=>{navigate('Replay');setExample(true);}}
    hide={dismissible?()=>app.onStudy(study=>({...study,hideGuide:true})):undefined}/>;
  const select=(item:Wallet)=>{explore();setSite(item.site);app.onSelect(item);};
  const lookup=()=>{if(canLoad)app.onLookup(site,address.trim());};
  const focusTab=tab;
  const brand=<View style={s.row}>
    <Image source={require('../../assets/icon.png')} style={{width:36,height:36,borderRadius:9}}/>
    <T accessibilityRole="header" style={[s.heading,!wide&&s.grow]}>Polywitness</T>
  </View>;
  const nav=<View accessibilityRole="tablist" accessibilityLabel="Polywitness sections"
    style={{flexDirection:'row',gap:wide?9:0,width:wide?'auto':'100%',maxWidth:wide?850:680,alignSelf:'center'}}>
    {tabNames.map((name,index)=>{
      const Icon=tabs[name];
      const active=name===focusTab;
      return <Tap key={name} accessibilityRole="tab" accessibilityState={{selected:active}}
        {...webTab(name,index,active,navigate)}
        onPress={()=>navigate(name)} style={{...(wide?{paddingHorizontal:12}:{flex:1}),
          gap:wide?7:4,flexDirection:wide?'row':'column',paddingVertical:9,
          backgroundColor:wide&&active?c.chosen:c.panel}}>
        <Icon size={wide?19:22} color={active?c.blue:c.muted} strokeWidth={active?2.4:1.8}/>
        <T tone={active?'blue':'muted'} style={{fontWeight:active?'700':'500',fontSize:wide?15:12}}
          numberOfLines={1} adjustsFontSizeToFit>{name}</T>
      </Tap>;
    })}
  </View>;
  const home=tab==='Home';
  const shortcuts=<View style={s.row}>
    <Tap onPress={()=>navigate('Discover')} style={{...s.row,...(wide?{paddingHorizontal:10}:{flex:1,gap:5,backgroundColor:c.chosen})}}>
      <ChartNoAxesColumn size={18} color={c.blue}/><T tone="blue" style={s.strong}>Rankings</T>
    </Tap>
    {!wide&&<Tap onPress={()=>open('Guide')} style={{paddingHorizontal:8}}>
      <T tone="blue" style={s.strong}>Guide</T>
    </Tap>}
    <Tap onPress={()=>navigate('Replay')} style={{...s.row,...(wide?{paddingHorizontal:10}:{flex:1,gap:5,backgroundColor:c.chosen})}}>
      <ChartNoAxesCombined size={18} color={c.blue}/><T tone="blue" style={s.strong}>Trade replay</T>
    </Tap>
  </View>;
  const status=<>
    {app.busy&&<View style={s.row}>
      <ActivityIndicator color={c.blue}/><T accessibilityLiveRegion="polite">Loading wallet data…</T>
    </View>}
    {!!app.error&&<T accessibilityRole="alert" tone="red">{app.error}</T>}
    {app.acceptPartial&&<Link label="Replace snapshot with partial result" onPress={app.acceptPartial}/>}
  </>;
  const profile=<>
    {status}
    <Profile app={app} detail={home?explore:undefined}>
      <History wallet={w} period={period} choose={setPeriod}/>
      <Tap onPress={()=>open('Changes')} style={{...s.split,alignContent:'center',backgroundColor:c.raised,paddingHorizontal:12,paddingVertical:8}}>
        <T tone="blue" style={s.strong}>What changed?</T>
        <T small>{changesFor(app)?'Compare snapshots':'View history'}</T>
      </Tap>
      {w.site==='polymarket'&&<Tap onPress={()=>open('Trader DNA')} style={{...s.split,backgroundColor:c.raised,paddingHorizontal:12,paddingVertical:8}}>
        <T tone="blue" style={s.strong}>Trader DNA</T>
        <T small>Size, timing and markets</T>
      </Tap>}
      <Link label="Research notebook" onPress={()=>open('Notebook')}/>
    </Profile>
  </>;
  const homeList=<>
    <View style={s.list}>
      <View style={s.split}>
        <T accessibilityRole="header" style={s.title}>Watchlist</T>
        <Link label="Find wallet" onPress={explore}/>
      </View>
      <View style={s.row}>
        <Tap onPress={()=>open('Groups')} style={{...s.row,flex:1,backgroundColor:c.panel}}>
          <UsersRound color={c.blue} size={18}/><T tone="blue" style={s.strong}>Groups</T>
        </Tap>
        <Tap onPress={()=>open('Alerts')} style={{...s.row,flex:1,backgroundColor:c.panel}}>
          <Bell color={c.blue} size={18}/><T tone="blue" style={s.strong}>{unread?'Alerts ('+unread+')':'Alerts'}</T>
        </Tap>
      </View>
      <Link label={app.running?'Monitor running':'Wallet monitor'} onPress={()=>open('Monitor')}/>
      {app.saved.length?<Screen wallets={app.saved} select={select} disabled={app.busy}/>:
        <><T tone="muted">Tap the bookmark on a wallet to save it here.</T>
          <Link label="Save both samples" onPress={app.onExamples}/></>}
    </View>
    <Rule/>
    <View style={s.list}>
      <Subhead title="Recent wallets"/>
      {app.recent.length?<WalletRows wallets={app.recent} select={select} disabled={app.busy}/>:
        <T tone="muted">Your recent lookups will appear here.</T>}
    </View>
  </>;
  const lookupForm=<Panel>
    <Choices options={Object.entries(sites) as [Site,string][]} value={site} change={setSite}/>
    {!app.mode.demo&&<Field key={site} accessibilityLabel={sites[site]+' public wallet address'}
      placeholder={site==='pumpfun'?'Solana wallet address':'Public wallet address (0x…)'}
      value={address} onChangeText={value=>setDrafts({...drafts,[site]:value})}
      maxLength={128} returnKeyType="search" onSubmitEditing={lookup}/>}
    <View style={s.row}>
      <Tap style={s.grow} disabled={app.busy} onPress={()=>app.onSample(site)}>
        <T tone="blue" style={s.strong}>Try sample</T>
      </Tap>
      {!app.mode.demo?<Tap style={s.grow} primary disabled={!canLoad} onPress={lookup}>
        <T tone="white" style={s.strong}>Look up</T>
      </Tap>:<Tap style={s.grow} disabled={app.busy} onPress={()=>app.onSample(site,true)}>
        <T tone="blue" style={s.strong}>Second sample</T>
      </Tap>}
    </View>
    {!app.mode.demo&&<T small>Only look up public addresses. This sends the address to the selected venue or network.</T>}
  </Panel>;
  const back=()=>{
    if(detail==='Alerts'&&group!==undefined)open('Groups');
    else {setDetail(undefined);chooseTrade(undefined);pickGroup(undefined);top();}
  };
  const bottomNav=!wide&&<View style={{backgroundColor:c.panel,borderTopColor:c.line,borderTopWidth:1}}>{nav}</View>;
  return <Palette.Provider value={c}>
    <KeyboardAvoidingView role={web?'main':undefined}
      style={{flex:1,backgroundColor:c.bg,flexDirection:web&&!wide?'column-reverse':'column'}}
      behavior={Platform.OS==='ios'?'padding':undefined}>
      {wide&&<View style={{backgroundColor:c.panel,borderBottomColor:c.line,borderBottomWidth:1}}>
        <View style={[s.split,{width:'100%',alignSelf:'center',maxWidth:1220,paddingVertical:12,paddingHorizontal:24}]}>{brand}{nav}</View>
      </View>}
      {web&&bottomNav}
      <ScrollView key={current} ref={scroll} keyboardShouldPersistTaps="handled" keyboardDismissMode="on-drag"
        {...(web?{nativeID:'pw-content',role:'tabpanel' as const,'aria-labelledby':'pw-tab-'+focusTab,tabIndex:0 as const}:{})}
        contentContainerStyle={[s.page,wide&&{maxWidth:detail==='Desktop'||detail==='Settings'||detail==='Guide'?740:1220,padding:24}]}>
        {app.samplesOnly&&<T small>Samples only. Changes will not be saved. Restart to try loading your data again.</T>}
        {detail?<View style={s.split}>
          <Tap onPress={back} style={s.row}>
            <ChevronLeft size={19} color={c.blue}/><T tone="blue">{detail==='Alerts'&&group!==undefined?'Groups':tab}</T>
          </Tap>
          <T accessibilityRole="header" style={s.heading}>{detail==='Changes'?'What changed?':detail==='Desktop'?'Connection':detail}</T>
        </View>:home?<View style={s.split}>
          {wide?<T accessibilityRole="header" style={s.heading}>Wallet overview</T>:brand}
          <View style={s.row}>
            {wide&&shortcuts}
            {!!unread&&<Tap accessibilityLabel={'Open '+unread+' unread '+(unread===1?'alert':'alerts')}
              onPress={()=>open('Alerts')} style={{...s.row,gap:4,backgroundColor:c.chosen,paddingHorizontal:8}}>
              <Bell color={c.blue} size={18}/><T tone="blue" style={s.strong}>{unread}</T>
            </Tap>}
            <Tap accessibilityLabel="Find a wallet" onPress={explore} style={{...s.row,backgroundColor:c.panel,paddingHorizontal:12}}>
              <Search color={c.blue} size={20}/>
              {wide&&<T tone="blue" style={s.strong}>Find a wallet</T>}
            </Tap>
          </View>
        </View>:<View style={s.split}>
          <T accessibilityRole="header" style={s.heading}>{tab==='Analyze'?(compareMode?'Wallet comparison':'Explore wallets'):tab}</T>
          {tab==='Analyze'&&<Link label="Rankings" onPress={()=>navigate('Discover')}/>}
        </View>}
        {detail==='Guide'&&guide()}
        {detail==='Changes'&&<Changes app={app} replay={replay} refresh={explore}/>}
        {detail==='Notebook'&&<Notebook app={app}/>}
        {detail==='Workspace'&&<WorkspacePanel app={app} service={service}/>}
        {detail==='Monitor'&&(service.enabled&&(service.status?.active||!service.status||!!service.error)?
          <Panel>
            <T>{service.status?.active?'Pause the desktop watch before running checks in this app.':'Verify the desktop watch is paused first.'}</T>
            <Link label="Open research workspace" onPress={()=>open('Workspace')}/>
          </Panel>:<WalletMonitor app={app} alerts={()=>open('Alerts')}/>)}
        {service.enabled&&detail!=='Workspace'&&(!detail||detail==='Monitor')&&
          (service.unread>0||service.status?.active||!!service.error||!!service.status?.issue)&&
          <Tap style={{...s.row,paddingHorizontal:12,backgroundColor:c.chosen}} onPress={()=>open('Workspace')}>
            <Bell size={18} color={c.blue}/>
            <T tone="blue" style={s.grow} accessibilityLiveRegion="polite">
              {service.error?'Check desktop status':service.status?.issue?'Desktop watch stopped':
                service.status?.active?'Desktop watch running':'Desktop watch'} · {service.unread} unread
            </T>
          </Tap>}
        {unread>0&&/^\d+ new alert/.test(app.monitorMessage)&&detail!=='Alerts'&&detail!=='Monitor'&&
          <Tap onPress={()=>open('Alerts')}><T accessibilityRole="alert" tone="blue">{app.monitorMessage}</T></Tap>}
        {detail==='Trader DNA'&&<TraderDNA app={app} compare={compare}/>}
        {detail==='Groups'&&<Groups app={app} select={select} openRules={id=>{pickGroup(id);setDetail('Alerts');}}/>}
        {detail==='Alerts'&&<Alerts app={app} select={select} groupId={group} groups={()=>open('Groups')} top={top}/>}
        {!detail&&tab==='Discover'&&<Discovery app={app} select={select} sample={b=>{explore();setSite('polymarket');app.onSample('polymarket',b);}}
          publicWallet={a=>{explore();setSite('polymarket');setDrafts({...drafts,polymarket:a});app.onLookup('polymarket',a);}}/>}
        {!detail&&tab==='Replay'&&
          <Replay key={owner+':'+(trade?.id??(example?'example':'empty'))} samplePortfolio={example} wallet={w}
            tape={app.mode.tape||!!app.mode.library} library={app.mode.library} trade={trade} clearTrade={()=>chooseTrade(undefined)} top={top}/>}
        {!detail&&home&&<>
          {!wide&&shortcuts}
          <Pair left={profile} right={<>{!app.study.hideGuide&&guide(true)}<Panel>{homeList}</Panel></>} ratio={0.85}/>
        </>}
        {!detail&&tab==='Analyze'&&<>
          <Choices options={[[ 'one','Wallet' ],['two','Compare wallets']]} value={compareMode?'two':'one'} change={v=>showComparison(v==='two')}/>
          {compareMode?<Compare app={app} explore={explore}/>:<Pair left={<>{lookupForm}{profile}</>} right={<Records app={app} replay={replay}/>}/>}
        </>}
        {!detail&&tab==='Library'&&<LibraryHome app={app} open={open} desktop={desktop} watchlist={<Panel>{homeList}</Panel>}
          prepare={key=>{
            const [scope,where,id]=key.split(':');
            const target=where as Site;
            explore();setSite(target);
            if(scope==='demo')app.onSample(target,id.toLowerCase()==='sample b');
            else setDrafts({...drafts,[target]:id});
          }}/>}
        {detail==='Desktop'&&!desktop&&<>
          {app.mode.demo?<Panel>
            <Subhead title="Sample preview" detail="Desktop pairing and public lookups are off. Try the order book with sample prices."/>
          </Panel>:<Desktop open={app.onDesktop}/>}
          <Link label="Trade replay" onPress={()=>navigate('Replay')}/>
        </>}
        {detail==='Settings'&&<Settings app={app}/>}
      </ScrollView>
      {!web&&bottomNav}
    </KeyboardAvoidingView>
  </Palette.Provider>;
}
export default Main;
