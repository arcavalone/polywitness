// A deliberately passive subset of a library. References can prefill a form,
// never trigger a lookup or stand in for a wallet snapshot.
import type {Wallet} from '../types';
import type {Study,Note} from '../study';
import {identity} from './evidence.ts';
import {integer,parsePortable,shape} from './portable.mjs';

export type Reference={wallet:string;name:string};
export type WalletScope='all'|'saved'|'references'|'none';
export type Memo=Omit<Note,'id'|'value'|'transferred'>&{value:string|null};
export type Document={format:'pw-research/1';scope:'sample'|'public';notes:Memo[];markets:string[];wallets:Reference[]};
export type Versions={instance:string;space:string;demo:boolean;generation:number;current:Document|null;previous:Document|null};
export type Identity=Pick<Versions,'instance'|'space'|'demo'>;

const demoKey=/^demo:(?:(?:polymarket|hyperliquid):sample [ab]|pumpfun:Sample [AB])$/;
const publicKey=/^public:(?:(?:polymarket|hyperliquid):0x[0-9a-f]{40}|pumpfun:[1-9A-HJ-NP-Za-km-z]{32,44})$/;
const number=/^-?(?:0|[1-9][0-9]{0,17})(?:\.[0-9]{1,24})?(?:e[+-]?[0-9]{1,3})?$/;
const MAX=320000;

function requireValid(good:unknown):asserts good{
  if(!good)throw Error('Invalid research data. Use an unmodified Polywitness research export for this library.');
}
function text(t:string,max:number){
  requireValid(typeof t==='string'&&t.length<=max&&t.trim()&&!/[\u0000-\u0008\u000b-\u001f\u007f\u202a-\u202e\u2066-\u2069\ud800-\udfff]/u.test(t));
  return t;
}
function key(t:string,demo:boolean){
  requireValid(typeof t==='string'&&(demo?demoKey:publicKey).test(t));
  return t;
}

export function reference(row:Reference,demo:boolean):Reference{
  shape(row,['wallet','name']);
  return {wallet:key(row.wallet,demo),name:text(row.name,512)};
}

function memo(n:Memo,demo:boolean):Memo{
  shape(n,['wallet','name','observed','written','metric','unit','value','text']);
  if(typeof n.text==='string'&&/[\ud800-\udfff]/u.test(n.text))
    throw Error('A note has an incomplete character. Edit it in the original notebook before copying.');
  const wallet=key(n.wallet,demo);
  requireValid(n.unit===(wallet.includes(':pumpfun:')?'SOL':'USD'));
  const v=n.value;
  requireValid(v===null||(typeof v==='string'&&number.test(v)&&Number.isFinite(Number(v))&&String(Number(v))===v));
  return {wallet,name:text(n.name,512),observed:integer(n.observed,8640000000000000),
    written:integer(n.written,8640000000000000),metric:text(n.metric,128),unit:n.unit,value:v,text:text(n.text,1500)};
}

function bytes(s:string){
  let b=0;
  for(const c of s){
    const p=c.codePointAt(0)!;
    b+=p<128?1:p<2048?2:p<65536?3:4;
  }
  return b;
}
const signature=(n:Memo)=>JSON.stringify(n);
export function validateDocument(raw:unknown,demo:boolean):Document{
  shape(raw,['format','scope','notes','markets','wallets']);
  const r=raw as Document;
  requireValid(r.format==='pw-research/1'&&r.scope===(demo?'sample':'public'));
  if(!Array.isArray(r.notes)||r.notes.length>100||!Array.isArray(r.markets)||r.markets.length>50||
    !Array.isArray(r.wallets)||r.wallets.length>60)throw Error('One transfer holds up to 100 notes, 50 markets and 60 wallet references.');
  const wallets=r.wallets.map(w=>reference(w,demo));
  const notes=r.notes.map(n=>memo(n,demo));
  const markets=r.markets.slice();
  requireValid(markets.every(k=>typeof k==='string'&&/^0x[0-9a-f]{64}$/.test(k))&&
    new Set(markets).size===markets.length&&new Set(wallets.map(w=>w.wallet)).size===wallets.length&&
    new Set(notes.map(signature)).size===notes.length);
  const doc={format:r.format,scope:r.scope,notes,markets,wallets};
  if(bytes(JSON.stringify(doc))>MAX)throw Error('This transfer exceeds 320 KB. Choose fewer items.');
  return doc;
}
export function readDocument(raw:string,demo:boolean):Document{
  return validateDocument(parsePortable(raw,MAX),demo);
}
export function verifyVersions(raw:unknown,expected:Identity):Versions{
  shape(raw,['instance','space','demo','generation','current','previous']);
  const v=raw as Versions;
  requireValid(v.instance===expected.instance&&v.space===expected.space&&v.demo===expected.demo);
  const current=v.current===null?null:validateDocument(v.current,v.demo);
  const previous=v.previous===null?null:validateDocument(v.previous,v.demo);
  requireValid((!previous||current)&&(!current||v.generation>0));
  return {instance:v.instance,space:v.space,demo:v.demo,generation:integer(v.generation),current,previous};
}
export function emptyDocument(demo:boolean):Document{
  return {format:'pw-research/1',scope:demo?'sample':'public',notes:[],markets:[],wallets:[]};
}
function unique<T>(rows:T[],key:(r:T)=>string){
  const keys=new Set<string>();
  return rows.filter(r=>{
    const k=key(r);
    if(keys.has(k))return false;
    keys.add(k);return true;
  });
}
export function localResearch(study:Study,saved:Wallet[],demo:boolean,
    include={wallets:true,markets:true,notes:true},scope:WalletScope='all'):Document{
  const doc=emptyDocument(demo);
  const belongs=(w:Reference)=>w.wallet.startsWith(demo?'demo:':'public:');
  if(include.wallets&&scope!=='none'){
    const pinned=saved.filter(w=>w.demo===demo).map(w=>({wallet:identity(w),name:w.name||w.address}));
    const known=new Set(pinned.map(w=>w.wallet));
    const imported=(study.references??[]).filter(w=>belongs(w)&&!known.has(w.wallet));
    doc.wallets=scope==='saved'?pinned:scope==='references'?imported:[...pinned,...imported];
  }
  if(include.markets){
    doc.markets=(study.markets??[]).filter(k=>k.startsWith(doc.scope+':')).map(k=>k.slice(doc.scope.length+1));
  }
  if(include.notes){
    // Preview old notes even if they need editing. Validate before every export or publish.
    doc.notes=unique(study.notes.filter(belongs).map(n=>({wallet:n.wallet,name:n.name,observed:n.observed,
      written:n.written,metric:n.metric,unit:n.unit,value:n.value===null?null:String(n.value),text:n.text})),signature);
  }
  return doc;
}

export function additions(local:Document,incoming:Document):Document{
  requireValid(local.scope===incoming.scope);
  const existing=new Set(local.notes.map(signature));
  const known=new Set(local.wallets.map(w=>w.wallet));
  return {...incoming,notes:incoming.notes.filter(n=>!existing.has(signature(n))),
    markets:incoming.markets.filter(k=>!local.markets.includes(k)),wallets:incoming.wallets.filter(w=>!known.has(w.wallet))};
}
export function count(d:Document){
  return d.notes.length+d.markets.length+d.wallets.length;
}
export function combine(local:Document,more:Document):Document{
  const fresh=additions(local,more);
  return validateDocument({...local,notes:[...local.notes,...fresh.notes],markets:[...local.markets,...fresh.markets],
    wallets:[...local.wallets,...fresh.wallets]},local.scope==='sample');
}
export function importDocument(state:Study,saved:Wallet[],doc:Document,demo:boolean):Study{
  const extra=additions(localResearch(state,saved,demo),validateDocument(doc,demo));
  if(!count(extra))return state;
  const refs=state.references??[];
  const pinned=state.markets??[];
  if(refs.length+extra.wallets.length>60||state.notes.length+extra.notes.length>100||
    pinned.length+extra.markets.length>50||!Number.isSafeInteger(state.next+extra.notes.length)){
    throw Error('There is not enough room on this device. Nothing was added.');
  }
  const fresh:Note[]=extra.notes.map((n,i)=>({...n,value:n.value===null?null:Number(n.value),id:state.next+i,transferred:true}));
  return {...state,next:state.next+fresh.length,notes:[...fresh,...state.notes],
    references:[...refs,...extra.wallets],markets:[...pinned,...extra.markets.map(k=>doc.scope+':'+k)]};
}
