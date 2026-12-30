import type {Wallet} from './types';
import {identity} from './insights/evidence.ts';
import {reference,type Reference} from './insights/research.ts';

export type Note={id:number;wallet:string;name:string;observed:number;written:number;metric:string;
  value:number|null;unit:string;text:string;transferred?:true};
export type Study={next:number;notes:Note[];minutes:number;target:string|null;checked:number|null;markets?:string[];hideGuide?:boolean;references?:Reference[]};
export const emptyStudy:Study={next:1,notes:[],minutes:5,target:null,checked:null};
const validTime=(n:number)=>Number.isSafeInteger(n)&&n>=0&&n<=8640000000000000;
function validText(s:string,max:number){
  return typeof s==='string'&&s.length<=max&&!!s.trim()&&!/[\u0000-\u0008\u000b-\u001f\u007f\u202a-\u202e\u2066-\u2069]/.test(s);
}
export function validateStudy(value:Study,saved:Wallet[]):Study{
  if(value?.references!==undefined){
    const rows=value.references;
    if(!Array.isArray(rows)||rows.length>60||
      new Set(rows.map(r=>reference(r,r?.wallet?.startsWith('demo:')).wallet)).size!==rows.length)throw Error('Invalid wallet references.');
  }
  if(value?.hideGuide!==undefined&&typeof value.hideGuide!=='boolean')throw Error('Invalid guide setting.');
  if(value?.markets!==undefined&&(!Array.isArray(value.markets)||value.markets.length>50||
    new Set(value.markets).size!==value.markets.length||value.markets.some(k=>typeof k!=='string'||
      !/^(sample|public):0x[0-9a-f]{64}$/.test(k))))throw Error('Invalid saved markets.');
  if(!value||!Number.isSafeInteger(value.next)||value.next<1||![5,15,30].includes(value.minutes)||
    (value.target!==null&&!saved.some(w=>w.site==='polymarket'&&identity(w)===value.target))||
    (value.checked!==null&&!validTime(value.checked))||!Array.isArray(value.notes)||value.notes.length>100||
    new Set(value.notes.map(n=>n.id)).size!==value.notes.length||
    value.notes.some(n=>(n.transferred!==undefined&&n.transferred!==true)||!Number.isSafeInteger(n.id)||n.id<1||n.id>=value.next||!validTime(n.written)||!validTime(n.observed)||
      !validText(n.wallet,200)||!validText(n.name,512)||!validText(n.text,1500)||!validText(n.metric,128)||
      !validText(n.unit,32)||(n.value!==null&&!Number.isFinite(n.value))))throw Error('Invalid research notebook.');
  return value;
}
export function saveNote(state:Study,w:Wallet,raw:string,now:number,id?:number):Study{
  const text=raw.replace(/\r\n?/g,'\n').trim();
  if(/[\ud800-\udfff]/u.test(text))throw Error('The note has an incomplete character. Retype it and save again.');
  if(!validText(text,1500)||!validTime(now))throw Error('Write a note of up to 1,500 characters.');
  if(id!==undefined){
    if(!state.notes.some(n=>n.id===id&&n.wallet===identity(w)))throw Error('Reopen the original wallet.');
    return {...state,notes:state.notes.map(n=>n.id===id?{...n,text,written:now}:n)};
  }
  if(state.notes.length>=100)throw Error('The notebook holds 100 notes. Remove one before adding another.');
  const note={id:state.next,text,wallet:identity(w),name:w.name||w.address,observed:w.asOf,written:now,
    metric:w.metric,unit:w.unit,value:w.value};
  return {...state,next:state.next+1,notes:[note,...state.notes]};
}
export function monitorTarget(state:Study,w:Wallet,minutes:number):Study{
  if(w.site!=='polymarket'||![5,15,30].includes(minutes))throw Error('Choose a saved Polymarket wallet and interval.');
  const target=identity(w);
  return {...state,minutes,target,checked:target===state.target?state.checked:null};
}
export function canReplace(previous:Wallet,fresh:Wallet){
  if(previous.venueAsOf!==undefined&&(fresh.venueAsOf===undefined||fresh.venueAsOf<=previous.venueAsOf))return false;
  return identity(previous)===identity(fresh)&&fresh.asOf>previous.asOf&&fresh.value!==null&&
    Number.isFinite(fresh.value)&&!fresh.failedParts?.length&&fresh.unit===previous.unit&&fresh.metric===previous.metric;
}
