// Screen a single observed page. Missing evidence is a third state, never a
// negative finding. Price rules share one family when checking co-occurrence.
const day=86_400_000;
const standard=[
  ['hour','Hourly move','At least 3¢ in either direction over one hour.'],
  ['daily','Daily move','At least 5¢ in either direction over 24 hours.'],
  ['turn','Change of direction','The last hour and the preceding 23 hours moved at least 3¢ each in opposite directions.'],
  ['pace','Volume pace','24h volume is at least twice the seven-day daily mean, including today.'],
  ['wide','Wide spread','The quoted gap is at least 3¢.'],
  ['ending','Ending soon','Scheduled end in the next 24 hours.'],
  ['overlap','Multiple signals','At least two of price movement, volume, spread and scheduled end.'],
];
// Align the decimal values of the normalized fields before subtraction.
// Binary multiplication drops some exact 2x boundaries (0.70 * 7 vs
// 2.45 * 2). Rounding first would admit values just below a threshold.
function parts(value){
  const [digits,power='0']=String(value).split('e');
  const [whole,fraction='']=digits.split('.');
  return [BigInt(whole+fraction),Number(power)-fraction.length];
}
function difference(a,b,left=1n,right=1n){
  const [x,px]=parts(a),[y,py]=parts(b);
  const p=Math.min(px,py);
  const units=x*left*10n**BigInt(px-p)-y*right*10n**BigInt(py-p);
  return Number(String(units)+'e'+p);
}
export function priceDifference(a,b){
  return a===null||b===null?null:difference(a,b);
}
function matches(m,at,target){
  const hour=m.hour===null?null:Math.abs(m.hour)>=.03;
  const daily=m.move===null?null:Math.abs(m.move)>=.05;
  const before=priceDifference(m.move,m.hour);
  const turn=before===null?null:hour&&Math.abs(before)>=.03&&Math.sign(before)!==Math.sign(m.hour);
  // A new listing has no full-week reference period. Withhold inconsistent
  // totals too. Compare without rounding the seven-day denominator.
  const pace=m.start===null||m.start>at-7*day||m.week===null||m.week<=0||
    m.volume===null||m.volume>m.week?null:difference(m.volume,m.week,7n,2n)>=0;
  const wide=m.spread===null?null:m.spread>=.03;
  const ending=m.end===null?null:m.end>at&&m.end-at<=day;
  const movement=hour||daily?true:(hour===null||daily===null?null:false);
  const families=[movement,pace,wide,ending];
  const confirmed=families.filter(x=>x===true).length;
  const possible=families.filter(x=>x!==false).length;
  const overlap=confirmed>=2?true:possible<2?false:null;
  const signals={hour,daily,turn,pace,wide,ending,overlap};
  if(target)signals.price=m.price===null?null:target.direction==='above'?
    m.price>=target.cents/100:m.price<=target.cents/100;
  return signals;
}

export function screenMarkets(markets,at,target){
  if(!Array.isArray(markets)||markets.length>50||!Number.isSafeInteger(at)||at<=0||at>8640000000000000)
    throw Error('Invalid market screen.');
  if(target!==undefined&&(!Number.isInteger(target?.cents)||target.cents<1||target.cents>99||
    !['above','below'].includes(target.direction)))throw Error('Enter a price from 1 to 99 cents and choose a direction.');
  const rules=standard.slice();
  if(target)rules.push(['price','Price level',
    'First outcome at or '+target.direction+' '+target.cents+'¢.']);
  const rows=markets.map(m=>({...m,signals:matches(m,at,target)}));
  const checks=rules.map(([key,label,rule])=>({
    key,label,rule,matched:rows.filter(m=>m.signals[key]===true).length,
    known:rows.filter(m=>m.signals[key]!==null).length,
  }));
  return {rows,checks};
}
