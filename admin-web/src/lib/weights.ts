// Score weights of a rule version as table rows for staff (Day 9: was raw JSON).

export type WeightRow = { group: string; label: string; value: string };

const LABELS: Record<string, string> = {
  break: "Structure break with displacement",
  sweep: "Liquidity sweep",
  fvg: "Fair value gap in the move",
  ob_fresh: "Fresh order block",
  room: "Room to opposing liquidity",
  spread_session: "Spread and session",
  htf_trend: "Higher-timeframe trend",
  htf_zone: "Inside a higher-timeframe zone",
  ltf_confirm: "Lower-timeframe confirmation",
  no_conflict: "No opposing higher-timeframe zone nearby",
};

type Json = Record<string, unknown>;
const atr = (m: unknown) => `${Number(m) / 1000} ATR`;

function factorValue(code: string, v: unknown): string {
  if (typeof v === "number") return String(v);
  if (Array.isArray(v) && v.length === 2) {
    if (code === "break") return `${v[0]} strong, ${v[1]} normal`;
    if (code === "htf_trend") return `${v[0]} both agree, ${v[1]} one agrees`;
    return `${v[0]} / ${v[1]}`;
  }
  const o = (v ?? {}) as Json;
  if (code === "room") return `${o.full} at ${atr(o.full_m)}, ${o.part} at ${atr(o.part_m)}`;
  if (code === "no_conflict") return `${o.points} (none within ${atr(o.distance_m)})`;
  return JSON.stringify(v);
}

const plain = (code: string) => LABELS[code] ?? code.replace(/_/g, " ");

export function weightRows(weights: Json): WeightRow[] {
  const rows: WeightRow[] = [];
  const pct = (m: unknown) => `${Number(m) / 10}%`;
  if (weights.q_permille != null)
    rows.push({ group: "Combined", label: "Quality (Q) share", value: pct(weights.q_permille) });
  if (weights.c_permille != null)
    rows.push({ group: "Combined", label: "Context (C) share", value: pct(weights.c_permille) });
  if (weights.high_quality != null)
    rows.push({
      group: "Combined",
      label: "High quality from",
      value: String(weights.high_quality),
    });
  for (const [key, group] of [
    ["q", "Quality (Q)"],
    ["c", "Context (C)"],
  ] as const) {
    for (const [code, v] of Object.entries((weights[key] ?? {}) as Json))
      rows.push({ group, label: plain(code), value: factorValue(code, v) });
  }
  return rows;
}
