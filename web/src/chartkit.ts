import {
  BarSeries, CandlestickSeries, LineSeries, TickMarkType,
  type IChartApi, type ISeriesApi, type SeriesType, type Time, type UTCTimestamp,
} from "lightweight-charts";
import type { Bar } from "./api";

export type ChartType = "candles" | "heikin" | "bars" | "line";
export const CHART_TYPES: [ChartType, string, string][] = [
  ["candles", "Candles", "▮"], ["heikin", "Heikin Ashi", "▯"], ["bars", "Bars", "┤"], ["line", "Line", "∿"],
];

const UP = "#089981", DOWN = "#f23645";

export function addMainSeries(chart: IChartApi, type: ChartType): ISeriesApi<SeriesType> {
  if (type === "line") return chart.addSeries(LineSeries, { color: "#2962ff", lineWidth: 2 });
  if (type === "bars") return chart.addSeries(BarSeries, { upColor: UP, downColor: DOWN, thinBars: false });
  return chart.addSeries(CandlestickSeries, {
    upColor: UP, downColor: DOWN, borderVisible: false, wickUpColor: UP, wickDownColor: DOWN,
  });
}

export function heikinAshi(bars: Bar[]): Bar[] {
  const out: Bar[] = [];
  for (let i = 0; i < bars.length; i++) {
    const b = bars[i];
    const close = (b.open + b.high + b.low + b.close) / 4;
    const open = i === 0 ? (b.open + b.close) / 2 : (out[i - 1].open + out[i - 1].close) / 2;
    out.push({ time: b.time, open, close, high: Math.max(b.high, open, close), low: Math.min(b.low, open, close), volume: b.volume });
  }
  return out;
}

/** Bars -> data for the main series of the given type. */
export function mainData(bars: Bar[], type: ChartType) {
  const src = type === "heikin" ? heikinAshi(bars) : bars;
  if (type === "line") return src.map((b) => ({ time: b.time as UTCTimestamp, value: b.close }));
  return src.map((b) => ({ time: b.time as UTCTimestamp, open: b.open, high: b.high, low: b.low, close: b.close }));
}

// ---------------------------------------------------------------- timezone
export const TIMEZONES: [string, string][] = [
  ["exchange", "Exchange"], ["America/New_York", "New York"], ["America/Chicago", "Chicago"],
  ["Asia/Ho_Chi_Minh", "Vietnam"], ["UTC", "UTC"], ["local", "Local"],
];

export function resolveTz(tz: string, exchangeTz?: string) {
  if (tz === "exchange") return exchangeTz || "America/New_York";
  if (tz === "local") return Intl.DateTimeFormat().resolvedOptions().timeZone;
  return tz;
}

const fmtCache = new Map<string, Intl.DateTimeFormat>();
function fmt(tz: string, opts: Intl.DateTimeFormatOptions) {
  const key = tz + JSON.stringify(opts);
  let f = fmtCache.get(key);
  if (!f) { f = new Intl.DateTimeFormat("en-GB", { timeZone: tz, ...opts }); fmtCache.set(key, f); }
  return f;
}

export function applyTimezone(chart: IChartApi, tz: string, intraday: boolean) {
  chart.applyOptions({
    localization: {
      timeFormatter: (t: Time) => {
        const d = new Date((t as number) * 1000);
        return intraday
          ? fmt(tz, { weekday: "short", day: "2-digit", month: "short", year: "2-digit", hour: "2-digit", minute: "2-digit", hour12: false }).format(d)
          : fmt(tz, { weekday: "short", day: "2-digit", month: "short", year: "numeric" }).format(d);
      },
    },
    timeScale: {
      tickMarkFormatter: (t: Time, type: TickMarkType) => {
        const d = new Date((t as number) * 1000);
        switch (type) {
          case TickMarkType.Year: return fmt(tz, { year: "numeric" }).format(d);
          case TickMarkType.Month: return fmt(tz, { month: "short" }).format(d);
          case TickMarkType.DayOfMonth: return fmt(tz, { day: "numeric" }).format(d);
          case TickMarkType.TimeWithSeconds: return fmt(tz, { hour: "2-digit", minute: "2-digit", second: "2-digit", hour12: false }).format(d);
          default: return fmt(tz, { hour: "2-digit", minute: "2-digit", hour12: false }).format(d);
        }
      },
    },
  });
}

// ---------------------------------------------------------------- bar countdown
export function intervalSeconds(interval: string): number | null {
  if (/^\d+$/.test(interval)) return +interval * 60;
  if (interval === "1D") return 86400;
  return null; // weekly / monthly: not shown
}

export function countdown(lastBarTime: number, interval: string, now = Date.now() / 1000): string | null {
  const step = intervalSeconds(interval);
  if (!step) return null;
  let left = lastBarTime + step - now;
  if (left < 0 || left > step) return null; // market closed / stale bar
  left = Math.floor(left);
  const h = Math.floor(left / 3600), m = Math.floor((left % 3600) / 60), s = left % 60;
  const p = (n: number) => n.toString().padStart(2, "0");
  return h ? `${h}:${p(m)}:${p(s)}` : `${p(m)}:${p(s)}`;
}
