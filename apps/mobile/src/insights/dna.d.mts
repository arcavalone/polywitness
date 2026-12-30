/** A normalized Polymarket fill. Use strings for exact prices and quantities. */
export type TradeRow = {
  ms: number;
  asset: string;
  side: string;
  shares: string | number;
  price?: string | number | null;
  condition?: string | null;
  title?: string | null;
  tx?: string | null;
  role?: string | null;
};

/** Inclusive UTC milliseconds. */
export type TradeWindow = {startMs?: number; endMs?: number};

export type TradeProfile = {
  startMs: number | null;
  endMs: number | null;
  input: number;
  excluded: number;
  count: number;
  buys: number;
  sells: number;
  maker: number;
  taker: number;
  unknownRole: number;
  /** Unsigned, before fees. Never a wallet balance or a PnL estimate. */
  notionalUsd: string | null;
  medianUsd: string | null;
  /** Half up to 12 places. */
  meanUsd: string | null;
  medianShares: string | null;
  /** Most samples in a UTC hour of day. Earliest hour wins a tie. */
  peakUtcHour: number | null;
  peakHourCount: number;
  hourlyUtc: number[];
  marketCount: number;
  unknownMarket: number;
  topMarket: {condition: string; title: string; count: number} | null;
  outcomeCount: number;
  topOutcome: {asset: string; count: number} | null;
  /** Number of distinct assets with both buys and sells in the sample. */
  bothSides: number;
  activity: {
    activeDays:number;medianGapMs:number|null;sameTimeGaps:number;
    buyUsd:string|null;sellUsd:string|null;largestFillUsd:string|null;largestFillPct:number|null;
    priceCounts:{below20:number;from20to80:number;above80:number};
    identifiedVolumePct:number|null;topThreePct:number|null;
    topByVolume:{condition:string;title:string;count:number;volumeUsd:string;pct:number}[];
  };
  notes: string[];
};

export type TradeComparison = {
  startMs: number;
  endMs: number;
  left: TradeProfile;
  right: TradeProfile;
  commonMarketCount: number;
  /** Up to 20 shared condition IDs ordered by combined row count. */
  commonMarkets: {condition: string; title: string; leftCount: number; rightCount: number}[];
  notes: string[];
};

export function tradePrice(value: unknown): string | undefined;
/** null indicates an interior price rounded to a boundary. */
export function savedPrice(value: unknown): string | undefined | null;
export function profileTrades(rows: readonly TradeRow[], window?: TradeWindow): TradeProfile;
/** Returns null if either sample has no valid fills in the overlap. */
export function compareTrades(leftRows: readonly TradeRow[], rightRows: readonly TradeRow[], window?: TradeWindow): TradeComparison | null;
