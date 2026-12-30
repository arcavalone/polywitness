import {parsePortable,shape,integer,decimalField} from './portable.mjs';
import {selectBook} from './fills.mjs';

const labels=['Sample','Meridian','BTC five-minute L2','PMXT quotes','PMXT top','Local recording'];
const reasons=['missing','ambiguous','clock','future','stale','crossed','empty','outside','closed',
  'top mismatch','unknown event','no snapshot','invalid price','coverage','unavailable','tick change'];
function expect(ok){
  if(!ok)throw Error('The history export has invalid or conflicting evidence.');
}
function short(value){
  return typeof value==='string'&&/^[a-zA-Z0-9_-]{1,160}$/.test(value);
}
function rows(x,max=256){
  expect(Array.isArray(x)&&x.length<=max);
  return x;
}
function positive(s){
  return Number(decimalField(s))>0;
}
export function readHistory(text){
  const x=parsePortable(text);
  shape(x,['format','source','instruments','orders','points'],['quotes','delayMs','settlements']);
  expect(x.format==='pw-history/1'&&labels.includes(x.source));
  const instruments=new Map(),outcomes=new Set();
  const points=new Map(),ids=new Set(),receipts=new Map();
  for(const item of rows(x.instruments)){
    shape(item,['key','market','outcome','asset']);
    expect(short(item.key)&&short(item.market)&&!instruments.has(item.key));
    if(x.source==='BTC five-minute L2'){
      expect(item.key==='book'&&item.asset===null&&item.outcome===null);
    }else{
      expect(item.asset===item.key&&/^[1-9]\d{0,77}$/.test(item.asset)&&short(item.outcome));
    }
    const tag=item.market+':'+item.outcome;
    expect(!outcomes.has(tag));
    instruments.set(item.key,item);outcomes.add(tag);
  }
  const delay=integer(x.delayMs??0,86400000);
  if(Object.hasOwn(x,'settlements')){
    const paid=new Set(),events=new Map();
    for(const close of rows(x.settlements)){
      shape(close,['key','t','payout']);
      const inst=instruments.get(close.key);
      expect(inst?.asset&&!paid.has(close.key)&&['0','1'].includes(close.payout));
      integer(close.t*1000);integer(close.t);
      paid.add(close.key);
      const siblings=events.get(inst.market)??[];
      expect(siblings.every(c=>c.t===close.t&&c.payout!==close.payout));
      siblings.push(close);events.set(inst.market,siblings);
    }
  }
  for(const order of rows(x.orders)){
    shape(order,['id','key','t','side','shares'],['price']);
    expect(short(order.id)&&!ids.has(order.id)&&instruments.get(order.key)?.asset);
    expect(['buy','sell'].includes(order.side)&&positive(order.shares));
    integer(order.t);integer((order.t+delay)*1000);
    if(order.price!==undefined)decimalField(order.price,1);
    ids.add(order.id);
  }
  for(const p of rows(x.points)){
    const inst=instruments.get(p.key);
    const key=p.key+':'+integer(p.at);
    expect(inst&&!points.has(key));
    integer(p.at*1000);
    points.set(key,p);
    if(p.state==='gap'){
      shape(p,['key','at','state','reason']);
      expect(reasons.includes(p.reason));continue;
    }
    expect(p.state==='ok');
    if(x.source==='Local recording'){
      shape(p,['key','at','state','journal','bids','asks']);
      expect(p.journal===true);
    }else{
      shape(p,['key','at','state','receivedUs','sourceUs','maxAgeMs','bids','asks'],['feeRate','minShares']);
      expect(integer(p.maxAgeMs,x.source==='Meridian'?3000:500)>0);
      expect(integer(p.sourceUs)<=integer(p.receivedUs)&&p.receivedUs<=p.at*1000&&
        p.at*1000-p.sourceUs<=p.maxAgeMs*1000);
    }
    if(x.source==='Meridian'||p.feeRate!==undefined||p.minShares!==undefined){
      decimalField(p.feeRate,.25);expect(positive(p.minShares));
    }
    for(const hand of [p.bids,p.asks]){
      for(const pair of rows(hand,500)){
        expect(Array.isArray(pair)&&pair.length===2&&positive(pair[1])&&
          Number(decimalField(pair[0],1))>0&&Number(pair[0])<1);
      }
    }
    expect(p.bids.length+p.asks.length>0);
    // This temporary ID validates the shape of an anonymous book. It never
    // leaves this function and cannot make that book eligible for a trade.
    const asset=inst.asset??'1';
    const book=selectBook([{asset,t:p.at,state:'ok',bids:p.bids,asks:p.asks}],asset,p.at);
    p.bids=book.bids;p.asks=book.asks;
    const signature=JSON.stringify([p.sourceUs,p.bids,p.asks,p.feeRate,p.minShares]);
    const receipt=p.key+':'+(p.journal?p.at:p.receivedUs);
    expect(!receipts.has(receipt)||receipts.get(receipt)===signature);
    receipts.set(receipt,signature);
  }
  if(x.source==='PMXT quotes'||x.source==='PMXT top'){
    expect(!x.points.length&&!x.orders.length&&!x.instruments.length&&x.delayMs===undefined);
    const q=x.quotes;
    const extra=x.source==='PMXT top'?['outcome','prints','outside']:[];
    shape(q,['market','first','last','total','usable','examples',...extra]);
    if(extra.length){
      expect(['U','D'].includes(q.outcome));
      integer(q.prints);integer(q.outside);
    }
    expect(/^0x[a-f0-9]{64}$/i.test(q.market)&&integer(q.first)<=integer(q.last)&&
      integer(q.total)>=integer(q.usable)&&q.usable>0);
    expect(rows(q.examples,8).length===Math.min(8,q.usable));
    for(const row of q.examples){
      expect(Array.isArray(row)&&row.length===3);
      const [t,b,a]=row;
      expect(integer(t)>=q.first&&t<=q.last&&Number(decimalField(b,1))>0&&
        Number(b)<Number(decimalField(a,1))&&Number(a)<1);
    }
  }else expect(!Object.hasOwn(x,'quotes')&&points.size&&instruments.size);
  return x;
}

export function inspectHistory(x){
  const valid=x.points.filter(p=>p.state==='ok');
  const instruments=new Map(x.instruments.map(v=>[v.key,v]));
  const usable=new Set(valid.filter(p=>instruments.get(p.key).asset).map(p=>p.key+':'+p.at));
  const reasons={};
  for(const p of x.points)if(p.state==='gap')reasons[p.reason]=(reasons[p.reason]??0)+1;
  const times=x.points.map(p=>p.at);
  const clockAges=valid.filter(p=>!p.journal).map(p=>(p.at*1000-p.sourceUs)/1000);
  const fresh=new Set(valid.filter(p=>!p.journal&&p.at*1000-p.sourceUs<=500000&&instruments.get(p.key).asset)
    .map(p=>p.key+':'+p.at));
  return {source:x.source,first:x.quotes?.first??Math.min(...times),last:x.quotes?.last??Math.max(...times),
    instruments:instruments.size,requested:x.points.length,clean:valid.length,
    identified:usable.size,gaps:reasons,orders:x.orders.length,
    coveredOrders:x.orders.filter(o=>usable.has(o.key+':'+(o.t+(x.delayMs??0)))).length,
    ordersAt500Ms:x.source==='Local recording'||!x.orders.length?null:
      x.orders.filter(o=>fresh.has(o.key+':'+(o.t+(x.delayMs??0)))).length,
    worstAgeMs:clockAges.length?Math.ceil(Math.max(...clockAges)):null,
    quotes:x.quotes??null,scope:x.quotes?.outcome?'Quotes and prints only. No sizes.':
      x.quotes?'No outcome IDs or sizes. Quotes only.':
      x.source==='BTC five-minute L2'?'Unbound depth. No verified outcome token.':
      x.source==='Local recording'?'Journal state at each arrival. Individual quote ages are unknown.':
      'Only requested arrival times are covered. No interpolation or guaranteed execution.'};
}

export function sampleHistory(){
  const delayMs=1000;
  const instruments=[{key:'1',asset:'1',market:'transit',outcome:'yes'},
    {key:'2',asset:'2',market:'harbor',outcome:'no'}];
  const make=(key,at,bids,asks)=>({key,at,state:'ok',receivedUs:at*1000-20000,
    sourceUs:at*1000-43000,maxAgeMs:500,feeRate:'0.05',minShares:'1',bids,asks});
  const points=[
    make('1',2000,[['0.46','15']],[['0.48','8'],['0.49','6']]),
    make('2',3000,[['0.39','11']],[['0.41','6']]),
    {key:'1',at:4000,state:'gap',reason:'stale'},
    make('1',5000,[['0.62','20']],[['0.64','10']]),
    make('2',6000,[['0.34','20']],[['0.36','10']]),
  ];
  const orders=points.map(({key,at},i)=>({id:'fill'+i,key,t:at-delayMs,
    side:i<3?'buy':'sell',price:['0.47','0.4','0.49','0.63','0.35'][i],shares:'10'}));
  return JSON.stringify({format:'pw-history/1',source:'Sample',instruments,points,orders,delayMs});
}

// Independent synthetic observations for the very same five sample orders.
export function laterSample(){
  const x=JSON.parse(sampleHistory());
  x.delayMs=1500;
  for(const p of x.points){
    p.at+=500;
    if(p.state==='ok'){p.sourceUs+=500000;p.receivedUs+=500000;}
  }
  x.points[0].asks=[['0.49','8'],['0.50','6']];
  x.points[1].asks=[['0.42','4']];
  x.points[3].bids=[['0.61','20']];
  x.points[4].bids=[['0.35','20']];
  return JSON.stringify(x);
}
