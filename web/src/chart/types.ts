import type { ChartType } from "../chartkit";
import type { StudyRef } from "../api";

export type Ind = { ema20: boolean; ema50: boolean; vwap: boolean; bb: boolean; volume: boolean; rsi: boolean };
export const IND_DEFAULT: Ind = { ema20: true, ema50: true, vwap: false, bb: false, volume: true, rsi: false };
export const IND_LABEL: Record<keyof Ind, string> = {
  ema20: "EMA 20", ema50: "EMA 50", vwap: "VWAP", bb: "Bollinger 20,2", volume: "Volume", rsi: "RSI 14",
};
export const IND_COLORS = { ema20: "#f7a600", ema50: "#2962ff", vwap: "#e040fb", bb: "#26a69a", rsi: "#7e57c2" };
export const PALETTE = ["#2962ff", "#f23645", "#089981", "#ff9800", "#e040fb", "#d1d4dc"];
export const ALERT_COLOR = "#f7a600";

export type PaneConfig = { id: string; symbol: string; interval: string; chartType: ChartType; ind: Ind; studies?: StudyRef[] };

export const INTERVALS = ["1", "3", "5", "15", "30", "60", "240", "1D", "1W", "1M"];
export const ivLabel = (i: string) => (/^\d+$/.test(i) ? (+i >= 60 && +i % 60 === 0 ? `${+i / 60}h` : `${i}m`) : i);

export type Layout = "1" | "2h" | "2v" | "3" | "4";
export const LAYOUTS: [Layout, number, string][] = [
  ["1", 1, "▣"], ["2h", 2, "◫"], ["2v", 2, "⊟"], ["3", 3, "⊞"], ["4", 4, "⊞"],
];
export const layoutCount = (l: Layout) => LAYOUTS.find((x) => x[0] === l)![1];
