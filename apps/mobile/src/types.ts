export type Site = 'polymarket' | 'hyperliquid' | 'pumpfun';
export type Period = 'day' | 'week' | 'month' | 'all';

export const evidenceKeys = ['realized','unrealized','paid','refund','maker','taker','reward','balance'] as const;
export type Evidence = Partial<Record<typeof evidenceKeys[number],string>>;
export type ReplayRef = {asset:string; side:'buy'|'sell'; shares:string; price?:string; condition?:string};
export type Wallet = {
  site: Site;
  address: string;
  name: string;
  demo: boolean;
  asOf: number;
  /** Venue PnL cutoff in ms. asOf remains the local receipt time. */
  venueAsOf?: number;
  metric: string;
  unit: string;
  value: number | null;
  series: Partial<Record<Period, number[]>>;
  seriesTimes?: Partial<Record<Period, number[]>>;
  exact?: string;
  evidence?: Evidence;
  stats: { label: string; value: string }[];
  activity: { id: string; title: string; detail: string; amount: string; time: string; ms?: number; replay?: ReplayRef }[];
  notes: string[];
  failedParts?: string[];
  cursor?: string;
};
