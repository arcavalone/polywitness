import type {Wallet} from '../types';
export const marketUrl:string;
export type Market={id:string;title:string;outcome:string;price:number|null;move:number|null;
  hour:number|null;start:number|null;week:number|null;
  volume:number|null;liquidity:number|null;spread:number|null;end:number|null;overdue:boolean};
export type MarketBoard={at:number;rows:Market[];received:number;excluded:number};
export type MarketOrder='move'|'volume'|'spread'|'end';
export function normalizeMarkets(raw:unknown,at:number):MarketBoard;
export function orderMarkets(board:MarketBoard,opts?:{view?:MarketOrder;search?:string;minVolume?:number;favorites?:string[]}):Market[];
export function sampleMarkets():MarketBoard;
export function marketActivity(board:MarketBoard,wallets:Wallet[],demo:boolean):Map<string,{
  wallet:Wallet;at:number;side:'buy'|'sell';detail:string;size:number|null;
}[]>;
