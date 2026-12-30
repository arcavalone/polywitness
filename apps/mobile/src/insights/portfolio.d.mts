export type PortfolioOptions={
  cash:string;size:string;sizing:'fixed'|'percent';marketCap:string;orderCap:string;
  fees:'recorded'|'bps';bps?:string;delayMs?:number;minShares?:string;minBuy?:string;
  adverseCents?:string;endMs?:number;maxAgeMs?:number;includeSettlements?:boolean;
};
export type PortfolioLine={
  key:string;market:string;id:string;side:'buy'|'sell'|'settle';arrival:number;
  requested?:string;state:'filled'|'partial'|'unknown'|'skipped'|'settled';reason:string|null;
  filled:string;cash:string;cost:string;fees:string;realized:string;adverse:string|null;
};
export type DelayTotals={delayMs:number;orders:number;covered:number;filled:number;partial:number;
  skipped:number;missing:number;fees:string;endingCash:string;lower:string;upper:string;positions:number};
export type DelayTrial={end:number;settlementsAfterCutoff:number;first:DelayTotals;second:DelayTotals;bothKnown:number;bothFilled:number;
  firstOnly:number;secondOnly:number;equalFills:number;extraCost:string|null};
export type PortfolioReport={
  source:string;delayMs:number;end:number;orders:number;afterCutoff:number;settlementsAfterCutoff:number;covered:number;tied:number;
  filled:number;partial:number;skipped:number;missing:number;startingCash:string;endingCash:string;
  peakBasis:string;lowestCash:string;basis:string;fees:string;purchases:string;sales:string;settled:string;
  realized:string;benchmarked:number;adverse:string|null;positions:{key:string;shares:string;basis:string}[];
  lower:string;upper:string;lines:PortfolioLine[];scope:string[];
  sizeTrials?:{factor:'base'|'half'|'double';size:string;sizing:'fixed'|'percent';orders:number;
    filled:number;partial:number;skipped:number;missing:number;fees:string;peakBasis:string;
    capitalLimited:number;endingCash:string;positions:number;lower:string;upper:string}[];
};
export function runPortfolio(text:string,options:PortfolioOptions,compareSizes?:boolean):PortfolioReport;
export function compareDelays(first:string,second:string,options:PortfolioOptions):PortfolioReport & {delayTrial:DelayTrial};
