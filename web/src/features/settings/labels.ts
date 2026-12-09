// Names and value wording of the eight user settings (design board "Settings"; FR-CUST-07).

import type { SettingValue } from "@/lib/types";

export const KEYS = [
  "internal_pivot",
  "external_pivot",
  "displacement",
  "counter_trend",
  "fvg_min_m",
  "eq_tol_m",
  "zone_max_age",
  "zone_max_retests",
] as const;

export type SettingKey = (typeof KEYS)[number];

export const LABELS: Record<SettingKey, { label: string; hint: string }> = {
  internal_pivot: {
    label: "Internal swing strength",
    hint: "Candles each side for an internal pivot",
  },
  external_pivot: {
    label: "External swing strength",
    hint: "Candles each side for an external pivot",
  },
  displacement: { label: "Displacement", hint: "How big a move must be to count" },
  counter_trend: { label: "Counter-trend setups", hint: "Against the higher-timeframe trend" },
  fvg_min_m: { label: "Min FVG size", hint: "Smaller gaps are ignored" },
  eq_tol_m: { label: "EQH/EQL tolerance", hint: "How close two highs or lows must be" },
  zone_max_age: { label: "Zone max age", hint: "Candles before a zone expires" },
  zone_max_retests: { label: "Zone max retests", hint: "Touches before a zone retires" },
};

const ATR = (milli: number) => (milli === 0 ? "0" : `${milli / 1000} ATR`);

/** How a stored value reads in the editor and the preset cards. */
export function valueLabel(key: string, value: SettingValue | undefined): string {
  if (key === "internal_pivot" && (value === null || value === undefined))
    return "Auto (3; 5 on 4H/1D)";
  if (key === "displacement") return value === "strong" ? "Strong" : "Normal";
  if (key === "counter_trend") return value === "hide" ? "Hide" : "Show with a warning";
  if ((key === "fvg_min_m" || key === "eq_tol_m") && typeof value === "number") return ATR(value);
  if (key === "zone_max_age") return `${value} candles`;
  return String(value);
}
