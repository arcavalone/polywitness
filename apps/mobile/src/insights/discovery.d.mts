import type { Period, Site, Wallet } from '../types';

export const categories: readonly ['overall', 'sports', 'politics', 'crypto', 'esports', 'combos'];
export type LeaderboardQuery = {
  period: Period;
  category: typeof categories[number];
  sort: 'pnl' | 'volume';
  limit: number;
};
export type Trader = {
  address: string;
  name: string;
  rank: number;
  /** USDC. Marked change net of flows for finite periods, realized PnL for all. */
  pnl: number;
  /** Both sides traded, in shares. Omitted for combos. */
  volume?: number;
};
export type Leaderboard = {
  query: LeaderboardQuery;
  demo: boolean;
  rows: Trader[];
  received: number;
  excluded: number;
  filtered: number;
  hasMore: boolean;
  partial: boolean;
};
export type LeaderboardFilters = {search?: string; minVolume?: number; maxVolume?:number; minPnl?:number; wallet?: string};
export function leaderboardUrl(query: LeaderboardQuery): string;
export function normalizeLeaderboard(reply: unknown, query: LeaderboardQuery): Leaderboard;
export function sampleLeaderboard(query: LeaderboardQuery): Leaderboard;
export function filterLeaderboard(board: Leaderboard, filters?: LeaderboardFilters): Leaderboard;

export type WatchlistQuery = {
  site: Site;
  demo: boolean;
  period: Period;
  sort: 'change' | 'drawdown' | 'withoutBest';
  minUp?: number;
  withoutBest?: boolean;
  search?: string;
  minChange?: number;
  maxDrawdown?: number;
};
export type RankedWallet = {
  wallet: Wallet;
  rank: number;
  change: number;
  /** Largest observed peak-to-subsequent-trough drop in USD, expressed as a positive magnitude. */
  drawdown: number;
  points: number;
  up:number;down:number;flat:number;best:number;worst:number;withoutBest:number;belowPeak:number;
  from:number;to:number;recoveredAt:number|null;
};
export function performanceReport(wallet:Wallet,period:Period):Omit<RankedWallet,'rank'>|null;
export type WatchlistRanking = {
  rows: RankedWallet[];
  /** Saved wallets matching site and source, before eligibility checks. */
  received: number;
  excluded: number;
  filtered: number;
  reason: string;
};
export function rankWatchlist(wallets: readonly Wallet[], query: WatchlistQuery): WatchlistRanking;
