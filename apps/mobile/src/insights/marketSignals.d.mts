import type {Market} from './markets.mjs';
export type Signal='hour'|'daily'|'turn'|'pace'|'wide'|'ending'|'overlap'|'price';
export type Level={cents:number;direction:'above'|'below'};
export function priceDifference(a:number|null,b:number|null):number|null;
export type Check={key:Signal;label:string;rule:string;matched:number;known:number};
export type Screened=Market&{signals:Record<Exclude<Signal,'price'>,boolean|null>&{price?:boolean|null}};
export function screenMarkets(markets:Market[],at:number,target?:Level):{rows:Screened[];checks:Check[]};
