import type {Wallet,Period} from '../types';
import {date, list, row, short, usd, amount, words, timestamp, parseReply} from '../data/common.ts';
import {parseSnapshot, type Snapshot} from './fills.mjs';
import {marketUrl} from './markets.mjs';

export const desktop = typeof document!=='undefined' && window.location.hostname==='127.0.0.1'
  && window.location.protocol==='http:' && window.location.pathname==='/insights';

function request(path:string, signal?:AbortSignal, address?:string) {
  if(!desktop)throw Error('Open the desktop app to use this feature.');
  const headers:Record<string,string>={'X-Polywitness':'insights'};
  if(address)headers['X-Wallet']=address;
  return fetch(path,{headers,cache:'no-store',credentials:'omit',redirect:'error',signal});
}

// Keep wallet addresses out of local URLs. The desktop server independently
// constructs the same allowlisted query and applies the venue request budget.
export function localRoute(raw:string) {
  if(raw===marketUrl)return {path:'/api/insights/markets'};
  const url=new URL(raw);
  if(url.origin!=='https://data-api.polymarket.com' || url.username || url.password ||
    !/^\/v2\/(leaderboard|activity|user-pnl|user-stats)$/.test(url.pathname))throw Error('Unknown source.');
  const route=url.pathname.slice(4);
  const path='/api/insights/'+route;
  if(route==='leaderboard')return {path:path+url.search};
  const address=url.searchParams.get('user')??'';
  if(!/^0x[0-9a-fA-F]{40}$/.test(address))throw Error('Invalid public wallet.');
  const cursor=url.searchParams.get('cursor');
  return {address,path:path+(route==='activity'&&cursor?'?cursor='+encodeURIComponent(cursor):'')};
}
export const localTransport:typeof fetch=async(input,options)=>{
  if(typeof input!=='string' || options?.body || (options?.method && options.method!=='GET'))throw Error('Read unavailable.');
  const {path,address}=localRoute(input);
  const r=await request(path,options?.signal??undefined,address);
  if(r.redirected || r.url!==new URL(path,window.location.href).href)throw Error('Unexpected reply.');
  return new Response(r.body,{status:r.status,headers:r.headers});
};

async function text(path:string,signal?:AbortSignal,address?:string) {
  const answer=await request(path,signal,address);
  if(answer.status===409&&path.startsWith('/api/insights/library/book?'))
    throw Error('No reliable book at the start or arrival time.');
  if(!answer.ok || answer.redirected)throw Error(answer.status===503 ?
    'Desktop is busy or the recording is unavailable. Try again.' : 'Could not read this from the computer.');
  const size=Number(answer.headers.get('content-length'));
  if(!Number.isSafeInteger(size)||size<=0||size>4_000_000)throw Error('Unexpected desktop reply size.');
  return answer.text();
}
export async function getMode(signal:AbortSignal) {
  const mode=row(JSON.parse(await text('/api/mode',signal)));
  if(typeof mode.demo!=='boolean'||typeof mode.tape!=='boolean')throw Error('Could not verify desktop mode.');
  return {demo:mode.demo,tape:mode.tape,...(mode.library===true&&!mode.demo?{library:true}:{}),
    ...(mode.workspace===true?{workspace:true}:{})};
}
export type Catalogue={first:number;last:number;assets:{id:string;label:string}[];limited:boolean};
export async function catalogue(signal:AbortSignal):Promise<Catalogue>{
  const health=row(JSON.parse(await text('/api/tape/health',signal)));
  if(health.source!=='recording')throw Error('Choose a local recording when starting the desktop app.');
  const first=health.first_ms,last=health.last_ms;
  if(typeof first!=='number'||typeof last!=='number'||!Number.isSafeInteger(first)||!Number.isSafeInteger(last)
    ||first<0||first>last||last>8640000000000000)throw Error('This recording has no usable time range.');
  const markets=row(JSON.parse(await text('/api/tape/markets',signal)));
  const assets=Object.entries(row(markets.assets)).filter(([id])=>/^\d{1,78}$/.test(id)).map(([id,value])=>{
    const entry=row(value);
    const title=words(entry.title)||words(entry.slug)||'Market';
    return {id,label:title+' / '+(words(entry.outcome)||short(id))};
  });
  if(!assets.length)throw Error('No recorded outcomes found.');
  return {first,last,assets,limited:health.catalogue_truncated===true};
}
export function covered(c:Catalogue,asset:string,t:number,delay:number) {
  if(!c.assets.some(item=>item.id===asset))throw Error('That outcome is missing from this recording.');
  if(!Number.isSafeInteger(t)||!Number.isSafeInteger(delay)||delay<0||
    t<c.first||t>c.last||t+delay>c.last)throw Error('Both trade time and delayed arrival must be inside the recording.');
  return t+delay;
}
const libraryPath='/api/insights/library';
function name(value:unknown){
  if(typeof value!=='string'||!/^[A-Za-z][A-Za-z0-9_-]{0,31}$/.test(value))throw Error('Invalid recording name.');
  return value;
}
function clock(n:unknown){
  if(typeof n!=='number'||!Number.isSafeInteger(n)||n<0||n>8640000000000000)throw Error('Invalid recording time.');
  return n;
}
function range(r:Record<string,unknown>){
  const first=clock(r.first),last=clock(r.last);
  if(first>last)throw Error('Invalid recording range.');
  return {first,last};
}
function query(asset:string,t:number,delay:number){
  if(!/^\d{1,78}$/.test(asset))throw Error('Invalid outcome.');
  clock(t+delay);
  return 'asset='+asset+'&t='+clock(t)+'&delay='+clock(delay);
}
export type RecordingEntry={alias:string;info?:{first:number;last:number;count:number;limited:boolean}};
export async function recordings(signal:AbortSignal):Promise<RecordingEntry[]>{
  const rows=list(row(JSON.parse(await text(libraryPath,signal))).recordings,8);
  if(!rows.length||rows.length>8)throw Error('Could not read the recording list.');
  return rows.map(item=>{
    const r=row(item),alias=name(r.alias);
    if(r.status!=='ok')return {alias};
    return {alias,info:{...range(r),count:clock(r.count),limited:r.limited===true}};
  });
}
export async function outcomes(alias:string,signal:AbortSignal):Promise<Catalogue>{
  const data=row(JSON.parse(await text(libraryPath+'/assets?alias='+name(alias),signal)));
  const assets=list(data.assets,500).map(raw=>{
    const a=row(raw);
    if(typeof a.id!=='string'||!/^\d{1,78}$/.test(a.id))throw Error('Invalid recorded outcome.');
    return {id:a.id,label:words(a.label)||short(a.id)};
  });
  return {...range(data),assets,limited:data.limited===true};
}
export async function matchRecording(asset:string,t:number,delay:number,signal:AbortSignal){
  const data=row(JSON.parse(await text(libraryPath+'/match?'+query(asset,t,delay),signal)));
  if(data.asset!==asset||data.t!==t||data.arrival!==t+delay||!Array.isArray(data.matches)||!Array.isArray(data.unavailable))
    throw Error('Unexpected recording match.');
  if(data.status==='unique'&&data.matches.length===1&&!data.unavailable.length)return name(data.matches[0]);
  if(data.status==='ambiguous')throw Error('Multiple recordings match. Choose one below.');
  if(data.status==='none')throw Error('No reliable book at both times. Check the delay or choose another trade.');
  throw Error('Some recordings could not be checked. Choose one below to verify it directly.');
}
export async function recorded(c:Catalogue,asset:string,t:number,delay:number,signal:AbortSignal,alias?:string):Promise<Snapshot> {
  const arrival=covered(c,asset,t,delay);
  const data=await text(alias!==undefined?libraryPath+'/book?alias='+name(alias)+'&'+query(asset,t,delay):
    '/api/tape/book_at?asset='+asset+'&t='+arrival+'&levels=10000',signal);
  const raw=row(JSON.parse(data));
  if(raw.state==='unavailable' && (raw.reason==='recorder_busy'||raw.reason==='recorder_deadline'))
    throw Error('The recorder was busy or took too long. Try again.');
  if(raw.t!==arrival || raw.state!=='ok' || raw.asset!==asset)
    throw Error('No reliable book at that time. The recording may have a gap.');
  return parseSnapshot(data);
}

export async function matchedFrame(fixed:Catalogue|undefined,key:string,t:number,delay:number,signal:AbortSignal){
  if(fixed){
    if(delay)await recorded(fixed,key,t,0,signal);
    return recorded(fixed,key,t,delay,signal);
  }
  const alias=await matchRecording(key,t,delay,signal);
  const list=await outcomes(alias,signal);
  if(list.limited&&!list.assets.some(a=>a.id===key))list.assets.push({id:key,label:'Requested outcome'});
  return recorded(list,key,t,delay,signal,alias);
}

export async function otherWallet(site:'hyperliquid'|'pumpfun',address:string,signal:AbortSignal):Promise<Wallet> {
  const raw=row(parseReply(await text('/api/overview?site='+site,signal,address)));
  const pump=site==='pumpfun';
  if(raw.demo || typeof raw.address!=='string' || (pump ? raw.address!==address :
    raw.address.toLowerCase()!==address.toLowerCase()))throw Error('Unexpected wallet returned.');
  const w:Wallet={site,address,name:short(address),demo:false,asOf:Date.now(),metric:pump?'Wallet balance':'All-time PnL',
    unit:pump?'SOL':'USD',value:null,stats:[],activity:[],notes:[],series:{},seriesTimes:{},cursor:'start'};
  if(pump) {
    w.value=amount(raw.sol);
    if(w.value===null)throw Error('No wallet balance available.');
    w.exact=String(raw.sol);
    w.stats.push({label:'Exact balance (SOL)',value:w.exact});
    w.notes.push('Solana balance only. Load activity to scan transactions.');
  } else {
    const periods=row(raw.periods);
    const series=row(raw.series);
    for(const k of ['day','week','month','all'] as Period[]) {
      try {
        const part=row(series[k]);
        const points=list(part.points,10000).map(p=>{
          const pair=list(p,2);
          const value=amount(pair[1]);
          if(value===null)throw Error();
          return {ms:timestamp(pair[0])*1000,value};
        });
        if(!points.length || Number(part.skipped)>0)throw Error();
        w.series[k]=points.map(p=>p.value);
        w.seriesTimes![k]=points.map(p=>p.ms);
      }catch{(w.failedParts??=[]).push(k);w.notes.push('Incomplete '+k+' history.');}
    }
    w.value=amount(row(periods.all).pnl);
    const account=amount(raw.value);
    if(account!==null)w.evidence={balance:String(raw.value)};
    w.stats.push({label:'Account incl. vaults',value:usd(account)},
      {label:'All-time volume',value:usd(row(periods.all).volume)});
    if(w.value===null && !Object.keys(w.series).length)throw Error('Desktop could not read the portfolio.');
  }
  return w;
}

export async function otherPage(w:Wallet,signal:AbortSignal) {
  const pump=w.site==='pumpfun';
  const path='/api/overview/rows?site='+w.site+'&kind='+(pump?'trades':'fills')+
    (w.cursor && w.cursor!=='start'?'&cursor='+encodeURIComponent(w.cursor):'');
  const page=row(parseReply(await text(path,signal,w.address)));
  const activity=w.activity.slice();
  for(const record of list(page.rows,2000)) {
    const item=row(record);
    const ms=amount(item.time)===null?undefined:timestamp(item.time)*1000;
    const title=pump ? [words(item.side),short(words(item.coin_mint))].join(' ') :
      [words(item.direction),words(item.coin)].join(' ');
    activity.push({id:String(activity.length),title,time:ms?date(ms):'',ms,
      amount:pump ? words(item.coin_amount)||'—' : usd(item.closed_pnl),
      detail:pump?'Token quantity':'Closed PnL before fees'});
  }
  const cursor=typeof page.next==='string'&&page.next? page.next:undefined;
  if(cursor && (cursor===w.cursor || cursor.length>2048)) throw Error('This page has expired. Refresh the wallet.');
  const notes=w.notes.filter(n=>!n.startsWith('Latest scan checked '));
  if(pump) {
    const counts=[page.read,page.unread,page.failed].map(x=>{
      const n=amount(x);
      if(n===null || !Number.isSafeInteger(n) || n<0 || n>10000)
        throw Error('Could not verify how many transactions were read.');
      return n;
    });
    const [read,unread,failed]=counts;
    notes.push('Latest scan checked '+(read+unread+failed)+' transactions. Unreadable '+unread+
      ', failed '+failed+'. Only recognized Pump.fun events appear.');
    if(unread)notes.push('Some transactions could not be read.');
  } else if(page.capped===true)notes.push('Limited to the most recent 2,000 fills.');
  return {...w,activity,cursor,notes:[...new Set(notes)]};
}
