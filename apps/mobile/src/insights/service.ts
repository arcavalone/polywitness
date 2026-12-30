import {desktop} from './desktop.ts';

export type Watch={key:string;direction:'above'|'below';threshold:number};
export type Notice=Watch&{id:number;read:boolean;asOf:number;received:number;previousAt:number;previous:number;value:number};
export type Last={checked:number;state:'unavailable'|'conflict'|'stale'|'ready';asOf?:number;value?:number;met?:boolean};
export type Status={space:string;demo:boolean;instance:string;revision:number;
  active:boolean;permitted:boolean;busy:boolean;issue:'provider'|'storage'|null;
  cooldown:number;minutes:number;nextDue:number|null;rules:Watch[];latest:Record<string,Last>;alerts:Notice[]};
type Action={action:'arm';minutes:number;rules:Watch[]}|{action:'read';through:number}|{action:'pause'|'clear'|'sample'};

export function threshold(raw:string){
  const s=raw.trim();
  if(!/^-?\d{1,13}(\.\d{1,2})?$/.test(s))return null;
  const [d,f='']=s.replace(/^-/,'').split('.');
  const amount=Number(d)*100+Number(f.padEnd(2,'0'));
  return amount>1e14?null:amount*(s.startsWith('-')?-1:1);
}

function validID(text:unknown){
  return typeof text==='string'&&/^[0-9a-f]{32}$/.test(text);
}
function validAmount(n:number){
  return Number.isSafeInteger(n)&&Math.abs(n)<=1e14;
}
function time(n:number){
  return Number.isSafeInteger(n)&&n>=0&&n<=8640000000000000;
}
function crossed(a:Notice){
  return a.direction==='above'?a.previous<a.threshold&&a.value>=a.threshold:
    a.previous>a.threshold&&a.value<=a.threshold;
}
export function validateStatus(raw:unknown,demo:boolean):Status{
  const r=raw as Status;
  const validKey=(k:string)=>typeof k==='string'&&(demo?['Sample A','Sample B'].includes(k):/^0x[0-9a-f]{40}$/.test(k));
  const validRule=(w:Watch)=>w&&validKey(w.key)&&['above','below'].includes(w.direction)&&validAmount(w.threshold);
  if(!r||!validID(r.space)||!validID(r.instance)||r.demo!==demo||!time(r.revision)||
    ![5,15,30].includes(r.minutes)||!time(r.cooldown)||(r.nextDue!==null&&!time(r.nextDue))||
    ![r.active,r.permitted,r.busy].every(v=>typeof v==='boolean')||
    r.active!==(r.nextDue!==null)||(r.active&&(!r.permitted||r.issue!==null))||
    ![null,'provider','storage'].includes(r.issue)||
    !Array.isArray(r.rules)||r.rules.length>8||(r.active&&!r.rules.length)||!r.rules.every(validRule)||
    new Set(r.rules.map(o=>o.key)).size!==r.rules.length||
    !r.latest||typeof r.latest!=='object'||Array.isArray(r.latest)||
    Object.entries(r.latest).some(([k,p])=>!r.rules.some(rule=>rule.key===k)||!p||
      !time(p.checked)||!['unavailable','conflict','stale','ready'].includes(p.state)||
      (p.state==='ready'&&(!time(p.asOf!)||!validAmount(p.value!)||typeof p.met!=='boolean')))||
    !Array.isArray(r.alerts)||r.alerts.length>100||r.alerts.some((a,i)=>!validRule(a)||
      !time(a.id)||(i>0&&a.id>=r.alerts[i-1].id)||!time(a.asOf)||!time(a.previousAt)||
      !time(a.received)||a.received<a.asOf||a.asOf<=a.previousAt||!validAmount(a.value)||!validAmount(a.previous)||!crossed(a)||
      typeof a.read!=='boolean'))throw Error('Unexpected workspace status. Reopen the desktop app.');
  return r;
}

export async function workspaceRequest(body:object,signal:AbortSignal){
  if(!desktop)throw Error('Open this workspace in the desktop app.');
  const path='/api/insights/workspace';
  const r=await fetch(path,{method:'POST',body:JSON.stringify(body),signal,credentials:'omit',
    cache:'no-store',redirect:'error',headers:{'Content-Type':'application/json','X-Polywitness':'workspace'}});
  if(r.status===409)throw Error('The workspace changed. Reload it and review the current version.');
  if(!r.ok||r.redirected||r.url!==new URL(path,window.location.href).href||
    !r.headers.get('content-type')?.startsWith('application/json'))throw Error('Could not open the local workspace.');
  const size=Number(r.headers.get('content-length'));
  if(!Number.isSafeInteger(size)||size<1||size>2000000)throw Error('Unexpected workspace response size.');
  return r.json();
}

export async function watchRequest(demo:boolean,signal:AbortSignal,action?:Action,previous?:Status){
  if(action&&(!previous||previous.demo!==demo))throw Error('Reload the workspace before changing settings.');
  const body=action?{...action,instance:previous!.instance,revision:previous!.revision}:{action:'status'};
  const state=validateStatus(await workspaceRequest(body,signal),demo);
  if(action&&state.instance!==previous?.instance)throw Error('Reopen the restarted workspace.');
  return state;
}
export type WatchAction=Action;
