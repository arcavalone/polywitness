import type {Site, Wallet} from './types';
import {check, short} from './data/common';
import {decode58} from './data/events';
import {fillPage, hyperliquid} from './data/hyperliquid';
import {polymarket, polyPage} from './data/polymarket';
import {pump, pumpPage} from './data/pump';
export {setNativeFetch} from './data/common';

export function validate(site: Site, address: string) {
  if (site === 'pumpfun') {
    try { return address.length >= 32 && address.length <= 44 && decode58(address).length === 32; }
    catch { return false; }
  }
  return (site === 'hyperliquid' || site === 'polymarket') && /^0x[0-9a-fA-F]{40}$/.test(address);
}

function blank(site: Site, address: string): Wallet {
  return {
    site,address,name:short(address),demo:false,asOf:Date.now(),
    metric:site === 'pumpfun' ? 'Wallet balance' : site === 'polymarket' ? 'All-time position PnL' : 'All-time PnL',
    unit:site === 'pumpfun' ? 'SOL' : 'USD',
    value:null,series:{},stats:[],activity:[],notes:[],
  };
}

export async function lookup(site: Site, address: string, signal?: AbortSignal): Promise<Wallet> {
  check(signal);
  if (!validate(site,address)) throw Error('Check this public wallet address.');
  const w = blank(site,site === 'pumpfun' ? address : address.toLowerCase());
  try {
    await {polymarket,hyperliquid,pumpfun:pump}[site](w,signal);
  } catch {
    check(signal);
    throw Error('Public data unavailable. Check the address or try again in a minute.');
  }
  check(signal);
  w.asOf = Date.now();
  return w;
}

export async function more(wallet: Wallet, signal?: AbortSignal): Promise<Wallet> {
  check(signal);
  if (wallet.demo || !wallet.cursor) return wallet;
  if (!validate(wallet.site,wallet.address)) throw Error('Invalid wallet.');
  const w = {...wallet,activity:[...wallet.activity],notes:[...wallet.notes]};
  if (w.site === 'hyperliquid') fillPage(w,wallet);
  else if (w.site === 'pumpfun') await pumpPage(w,signal);
  else await polyPage(w,signal,wallet);
  check(signal);
  w.notes = [...new Set(w.notes)];
  return w;
}

export function sample(site: Site, alternate = false): Wallet {
  const w = blank(site,alternate ? 'Sample B' : 'Sample A');
  w.demo = true;
  w.name = alternate ? 'Birch' : 'Cedar';
  w.asOf = Date.UTC(2026,4,11,12);
  w.notes = ['Synthetic data for offline exploration.'];
  if (site === 'pumpfun') {
    w.value = alternate ? 7.5 : 14.2;
    w.stats = [{label:'Exact balance (SOL)',value:String(w.value)}];
    w.notes.push('Solana wallet balance. No Pump.fun profit history.');
  } else {
    const values = alternate ? [0,14,-33,-71,-60,-21,17,45,27,-8,-24,-9,-18,-32] :
      [0,9,-12,22,-14,31,49,20,65,82,120,97,141,164];
    w.value = values[values.length-1];
    for (const [key, length] of [['all',14],['month',14],['week',8],['day',2]] as const) {
      const points = values.slice(-length);
      w.series[key] = site === 'hyperliquid' ? points.map(n => n - points[0]) : points;
    }
    w.stats = site === 'hyperliquid' ? [
      {label:'Account incl. vaults',value:alternate?'$3,074':'$5,164'},
      {label:'All-time volume',value:alternate?'$4,652':'$10,640'},
    ] : [
      {label:'Realized',value:alternate?'−$52':'$130'},
      {label:'Unrealized',value:alternate?'$20':'$34'},
      {label:'Fees paid',value:alternate?'$2.43':'$4.35'},
      {label:'Fees refunded',value:alternate?'$0.00':'$0.20'},
      {label:'Maker rebate',value:alternate?'$0.54':'$1.26'},
      {label:'Taker rebate',value:alternate?'$0.11':'$0.00'},
      {label:'Rewards',value:alternate?'$0.25':'$1.13'},
    ];
  }
  w.exact=String(w.value);
  if(site==='polymarket') w.evidence = alternate
    ? {realized:'-52',unrealized:'20',paid:'-2.43',refund:'0',maker:'0.54',taker:'0.11',reward:'0.25'}
    : {realized:'130',unrealized:'34',paid:'-4.35',refund:'0.20',maker:'1.26',taker:'0',reward:'1.13'};
  if(site==='hyperliquid') w.evidence={balance:alternate?'3074':'5164'};
  const rows = {
    polymarket:[['City transit vote','Buy · Yes','$48'],['May rain total','Sell · No','$27'],['Cup final','Redeem','$91']],
    hyperliquid:[['Close Long BTC','Closed PnL','$13'],['Open Short ETH','Closed PnL','$0'],['Close Long ETH','Closed PnL','−$11']],
    pumpfun:[['Buy · Maple','Token quantity','4500'],['Sell · Pine','Token quantity','900'],['Buy · Pine','Token quantity','1200']],
  };
  w.activity = rows[site].slice(alternate ? 1 : 0).map(([title,detail,amount],i) =>
    ({id:String(i),title,detail,amount,ms:w.asOf-3600000-i*86400000,time:'May ' + (11-i) + ', 2026'}));
  if(site==='polymarket'){
    const fill=(index:number,side:'buy'|'sell',shares:number,cents:number)=>({
      asset:String(index+1),side,shares:String(shares),price:String(cents/100),
      condition:'0x'+(index+1).toString(16).repeat(64),
    });
    if(!alternate)w.activity[0].replay=fill(0,'buy',100,48);
    w.activity[alternate?0:1].replay=fill(1,'sell',50,54);
    const markets=['City transit vote','May rain total',alternate?'June opening day':'Coastal wind total'];
    const examples=alternate?[1,2,1,0,1,1,2]:[0,1,0,2,0,2,0];
    examples.forEach((index,i)=>{
      const side=i%3===2?'sell':'buy';
      const size=(alternate?12:25)*(i+1),cents=34+i*3;
      const ms=w.asOf-((i+3)*24+(i%2===0?1:alternate?10:4))*3600000;
      w.activity.push({id:'sample-'+i,title:markets[index],detail:(side==='buy'?'Buy':'Sell')+(index===1?' No':' Yes'),
        amount:'$'+(cents*size/100).toFixed(2),time:new Date(ms).toISOString().slice(0,10),ms,
        replay:fill(alternate&&index===2?3:index,side,size,cents)});
    });
  }
  return w;
}

// Two synthetic settlements let users exercise threshold crossings offline.
export function nextExample(w:Wallet):Wallet {
  if(!w.demo || w.site!=='polymarket' || w.value===null || !w.evidence)throw Error('Choose a Polymarket sample.');
  const step=Math.round((w.asOf-Date.UTC(2026,4,11,12))/86400000)+1;
  const change=step%2===1?42:-42;
  const value=w.value+change;
  const realized=Number(w.evidence.realized)+change;
  const day=w.asOf+86400000;
  const points=[...(w.series.all??[]),value].slice(-120);
  return {...w,asOf:day,value,exact:String(value),evidence:{...w.evidence,realized:String(realized)},
    stats:w.stats.map(s=>s.label==='Realized'?{...s,value:(realized<0?'−$':'$')+Math.abs(realized)}:s),
    series:{all:points,day:points.slice(-2),week:points.slice(-8),month:points.slice(-31)},
    activity:[{id:'day-'+step,title:'Sample settlement',detail:'Realized PnL',
      amount:change>0?'+$42':'−$42',ms:day-3600000,time:new Date(day-3600000).toISOString().slice(0,10)},
      ...w.activity].slice(0,25)};
}
