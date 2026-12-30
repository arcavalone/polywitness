import type { Wallet } from '../types';

export type Row = Record<string, unknown>;
export function row(x: unknown): Row {
  if (!x || typeof x !== 'object' || Array.isArray(x)) throw Error('Invalid public record.');
  return x as Row;
}
export function list(x: unknown, limit: number): unknown[] {
  if (!Array.isArray(x) || x.length > limit) throw Error('Invalid public list.');
  return x;
}
export function words(x: unknown): string {
  return typeof x === 'string' ? x.trim().slice(0, 120) : '';
}
export function amount(x: unknown): number | null {
  if (typeof x !== 'number' && (typeof x !== 'string' || x.length > 90 ||
      !/^[+-]?\d+(?:\.\d+)?(?:e[+-]?\d+)?$/i.test(x))) return null;
  const n = Number(x);
  if (n === 0 && /[1-9]/.test(String(x).split(/e/i)[0])) return null;
  return Math.abs(n) <= 1e15 ? n : null;
}
export function usd(x: unknown) {
  const n = amount(x);
  return n === null ? '—' : (n < 0 ? '−' : '') + '$' +
    (Math.abs(n) < 0.01 && n ? Math.abs(n).toPrecision(2) : Math.abs(n).toFixed(2));
}
export function timestamp(x: unknown) {
  const n = amount(x);
  if (!n || n < 0 || !Number.isInteger(n)) throw Error('Invalid event time.');
  return n;
}
export function date(ms: number) {
  return new Date(ms).toISOString().slice(0,16).replace('T',' ') + ' UTC';
}
export function short(key: string) {
  return key.slice(0,6) + '…' + key.slice(-4);
}
export function check(signal?: AbortSignal) {
  if (signal?.aborted) throw Object.assign(Error('Cancelled.'), { name: 'AbortError' });
}
// Preserve numeric wire tokens even on Hermes builds without JSON reviver context.
// Strings (including escaped quotes) must remain intact. Validate syntax first.
export function parseReply(text: string): unknown {
  JSON.parse(text);
  return JSON.parse(text.replace(/"(?:[^"\\]|\\.)*"|-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?/g,
    token => token.startsWith('"') ? token : '"' + token + '"'));
}
let transport: typeof fetch | undefined;
export function setNativeFetch(fn: typeof fetch) {
  transport = fn;
}
const paused = new Map<string, number>();
const next = new Map<string, number>();
export function refuse(host: string) {
  paused.set(host, Date.now() + 60000);
  throw Error('Public access limited. Wait one minute before retrying.');
}

// Reserve spacing synchronously across lookups, including rapid wallet switches.
export async function read(url: string, signal?: AbortSignal, body?: Row, spacing = 0): Promise<unknown> {
  const host = url.split('/')[2];
  check(signal);
  const wait = Math.max(0, (next.get(host) ?? 0) - Date.now());
  if (wait > 8000) throw Error('Too many requests. Try again shortly.');
  next.set(host, Date.now() + wait + spacing);
  if (wait) await new Promise<void>(resolve => setTimeout(resolve, wait));
  check(signal);
  if ((paused.get(host) ?? 0) > Date.now()) throw Error('Public access paused. Wait one minute.');
  const controller = new AbortController();
  const abort = () => controller.abort();
  signal?.addEventListener('abort', abort);
  const timer = setTimeout(abort, 10000);
  try {
    if (!transport) throw Error('Public reads disabled.');
    const response = await transport(url, {
      signal: controller.signal, credentials: 'omit', redirect: 'error', cache: 'no-store',
      ...(body ? { method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body) } : {}),
    });
    if (response.redirected || (response.url && response.url !== url)) throw Error('Unexpected redirect.');
    if ([429, 403].includes(response.status)) refuse(host);
    if (!response.ok) throw Error('Public service unavailable.');
    const reader = response.body?.getReader();
    if (!reader) throw Error('Missing response stream.');
    const limit = body?.method === 'getTransaction' ? 524288 : 4000000;
    const chunks: Uint8Array[] = [];
    let size = 0;
    while (true) {
      const {done, value} = await reader.read();
      check(controller.signal);
      if (done) break;
      size += value.byteLength;
      if (size > limit) {
        controller.abort();
        throw Error('Public reply too large.');
      }
      chunks.push(value);
    }
    const bytes = new Uint8Array(size);
    let offset = 0;
    for (const chunk of chunks) {
      bytes.set(chunk, offset);
      offset += chunk.byteLength;
    }
    return parseReply(new TextDecoder().decode(bytes));
  } finally {
    clearTimeout(timer);
    signal?.removeEventListener('abort', abort);
  }
}

export async function part(wallet: Wallet, label: string, signal: AbortSignal | undefined, fn: () => Promise<void>) {
  try {
    await fn();
    check(signal);
    return true;
  } catch {
    check(signal);
    (wallet.failedParts ??= []).push(label);
    wallet.notes.push(label + ' unavailable.');
    return false;
  }
}
