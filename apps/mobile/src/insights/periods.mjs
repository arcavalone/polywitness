// Keep alerts, watchlist filters and rankings on the exact same displayed cents.
// Intl rounds decimal ties as displayed, unlike multiplying 1.005 by 100.
const two = new Intl.NumberFormat('en-US', {maximumFractionDigits:2, useGrouping:false});
export const cents = n => n===0 ? 0 : Number(two.format(n));
export const hour = 3600000;
const day = 24 * hour;
const durations = {day,week:7*day,month:30*day};

export function covered(wallet,period,points) {
  // Never infer a common period from the saved time or sample count alone.
  // A synthetic zero at the start of a short series has no source timestamp.
  const times = wallet.seriesTimes?.[period];
  if (!Array.isArray(times) || times.length !== points) return false;
  const daily = wallet.site==='polymarket';
  let midnights = 0;
  let last = 0;
  for (const t of times) {
    if (!Number.isSafeInteger(t) || t <= last || t > wallet.asOf ||
        (last && t-last > (daily ? day : day+hour)))
      return false;
    if (daily && t%day===0)midnights++;
    last = t;
  }
  // Once a series has UTC daily samples, count every boundary in the inclusive
  // interval. A current reading at 00:15 cannot stand in for the midnight peak.
  if (midnights && midnights!==Math.floor(last/day)-Math.ceil(times[0]/day)+1)return false;
  if (wallet.asOf-last > day+hour) return false;
  if (period === 'all') return true;
  const length = durations[period];
  // Polymarket may add a current intraday reading after the UTC daily grid.
  // Require every boundary as well as the current day's partial interval.
  if (wallet.site==='polymarket' && times.length===length/day+2 &&
      times[0]%day===0 && last>times.at(-2) && last-times.at(-2)<day &&
      times.slice(0,-1).every((t,i)=>t===times[0]+i*day))return true;
  return Math.abs(last-times[0]-length) <= Math.min(day,length * 0.05);
}
