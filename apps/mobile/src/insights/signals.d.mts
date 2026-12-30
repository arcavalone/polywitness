import type { Wallet } from '../types';

export type SignalMetric = 'gain' | 'loss' | 'drop';
export type SignalPeriod = 'week' | 'month' | 'all';
export type Group = { id: number; name: string; members: string[] };
type Condition = {
  metric: SignalMetric;
  period: SignalPeriod;
  /** Positive USD magnitude, inclusive at displayed cents. */
  threshold: number;
};
export type RuleInput = Condition & (
  | { walletKey: string; groupId?: never }
  | { groupId: number; walletKey?: never }
);
export type Observation = { walletKey: string; asOf: number; lastPoint: number; value: number; source: string };
export type Rule = RuleInput & {
  id: number;
  enabled: boolean;
  demo: boolean;
  observations: Observation[];
};
export type Match = Condition & {
  ruleId: number;
  walletKey: string;
  asOf: number;
  value: number;
};
export type Alert = Match & {
  id: number;
  previousAsOf: number;
  previousValue: number;
  read: boolean;
};
export type Signals = {
  version: 1;
  nextId: number;
  groups: Group[];
  rules: Rule[];
  history: Alert[];
};

export function emptySignals(): Signals;
export function validateSignals(state: unknown, saved?: Wallet[]): Signals;
export function restoreSignals(raw: string | null, saved?: Wallet[]): Signals;
export function encodeSignals(state: Signals, saved?: Wallet[]): string;

export function createGroup(state: Signals, name: string): Signals;
export function renameGroup(state: Signals, id: number, name: string): Signals;
export function removeGroup(state: Signals, id: number): Signals;
export function toggleMember(state: Signals, id: number, walletKey: string, saved: Wallet[]): Signals;
export function addRule(state: Signals, input: RuleInput, saved: Wallet[]): Signals;
export function setRuleEnabled(state: Signals, id: number, enabled: boolean, saved: Wallet[]): Signals;
export function removeRule(state: Signals, id: number): Signals;

/** Pass the entire saved list after an accepted refresh or save/unsave. */
export function syncSignals(state: Signals, saved: Wallet[]): Signals;
/** Current matches only. Does not advance observations or record crossings. */
export function checkNow(state: Signals, saved: Wallet[]): Match[];
export type Coverage = {checked: number; missing: string[]; conflicts: string[]};
export function inspectRules(state: Signals, saved: Wallet[]): {
  matches: Match[];
  coverage: Map<number,Coverage>;
};
export function markRead(state: Signals, id?: number): Signals;
export function dismissAlert(state: Signals, id: number): Signals;
