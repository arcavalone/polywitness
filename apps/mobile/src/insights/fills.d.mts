type Decimal = string | number;
type Level = readonly [price: Decimal, size: Decimal];

export interface BookFrame {
  readonly asset: string;
  readonly t: number;
  readonly state: string;
  readonly bids?: readonly Level[];
  readonly asks?: readonly Level[];
  readonly reasons?: readonly string[];
  readonly reason?: string | null;
}

export interface Snapshot extends BookFrame {
  readonly state: 'ok';
  readonly bids: readonly (readonly [string, string])[];
  readonly asks: readonly (readonly [string, string])[];
}

export interface FillRequest {
  asset: string;
  /** Local receive time in integer milliseconds. */
  t: number;
  delayMs?: number;
  side: 'buy' | 'sell';
  shares: Decimal;
  /** Blank or omitted for no limit. */
  limit?: Decimal | null;
  /** Required even when zero. Applied to filled notional. */
  feeBps: Decimal;
}

export interface FillResult {
  asset: string;
  side: 'buy' | 'sell';
  t: number;
  arrivalMs: number;
  bookMs: number;
  status: 'full' | 'partial' | 'none';
  reason: 'limit' | 'depth' | null;
  shares: string;
  filled: string;
  remaining: string;
  limit: string | null;
  feeBps: string;
  best: string | null;
  spread: string | null;
  /** VWAP and adverse slippage per share are rounded half up to 12 decimal places. */
  vwap: string | null;
  slippage: string | null;
  notional: string;
  fee: string;
  /** Signed after fees. Positive indicates a cash inflow. */
  cash: string;
  levels: {price: string; shares: string; notional: string}[];
  assumptions: string[];
}

export const demoRecording: readonly BookFrame[];
export type Scenario=Pick<FillResult,'shares'|'filled'|'status'|'reason'|'vwap'|'fee'|'cash'|'bookMs'|'arrivalMs'>&{
  adverseUsd:string|null;
  match:'insufficient'|'no_reference'|'at_or_better'|'worse';
};
export function compareSizes(recording:readonly BookFrame[],request:FillRequest,reference?:Decimal|null):Scenario[];
export function parseSnapshot(text: string): Snapshot;
export function serializeSnapshot(book: BookFrame): string;
/** The latest clean frame must cover t. A single snapshot covers its own timestamp only. */
export function selectBook(recording: readonly BookFrame[], asset: string, t: number): Snapshot;
export function simulateFill(recording: readonly BookFrame[], request: FillRequest): FillResult;
