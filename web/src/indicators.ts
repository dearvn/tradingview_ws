import type { Bar } from "./api";

export type Point = { time: number; value: number };

export function ema(bars: Bar[], n: number): Point[] {
  const k = 2 / (n + 1);
  let prev: number | undefined;
  return bars.map((b) => {
    prev = prev === undefined ? b.close : b.close * k + prev * (1 - k);
    return { time: b.time, value: prev };
  });
}

export function rsi(bars: Bar[], n = 14): Point[] {
  const out: Point[] = [];
  let gain = 0, loss = 0;
  for (let i = 1; i < bars.length; i++) {
    const d = bars[i].close - bars[i - 1].close;
    const g = Math.max(d, 0), l = Math.max(-d, 0);
    if (i <= n) {
      gain += g / n; loss += l / n;
      if (i < n) continue;
    } else {
      gain = (gain * (n - 1) + g) / n;
      loss = (loss * (n - 1) + l) / n;
    }
    out.push({ time: bars[i].time, value: loss === 0 ? 100 : 100 - 100 / (1 + gain / loss) });
  }
  return out;
}

/** Session VWAP reset at each UTC day. */
export function vwap(bars: Bar[]): Point[] {
  let day = -1, pv = 0, vol = 0;
  return bars.map((b) => {
    const d = Math.floor(b.time / 86400);
    if (d !== day) { day = d; pv = 0; vol = 0; }
    const tp = (b.high + b.low + b.close) / 3;
    pv += tp * b.volume; vol += b.volume;
    return { time: b.time, value: vol ? pv / vol : tp };
  });
}

export function bollinger(bars: Bar[], n = 20, k = 2) {
  const up: Point[] = [], mid: Point[] = [], low: Point[] = [];
  for (let i = n - 1; i < bars.length; i++) {
    let s = 0;
    for (let j = i - n + 1; j <= i; j++) s += bars[j].close;
    const m = s / n;
    let v = 0;
    for (let j = i - n + 1; j <= i; j++) v += (bars[j].close - m) ** 2;
    const sd = Math.sqrt(v / (n - 1));
    const t = bars[i].time;
    up.push({ time: t, value: m + k * sd }); mid.push({ time: t, value: m }); low.push({ time: t, value: m - k * sd });
  }
  return { up, mid, low };
}

/** Expected move from ATM IV: price * iv * sqrt(days/365). */
export function expectedMove(price: number, iv: number, days: number) {
  return price * iv * Math.sqrt(Math.max(days, 0.5) / 365);
}
