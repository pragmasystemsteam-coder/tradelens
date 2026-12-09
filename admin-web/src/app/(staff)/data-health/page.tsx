"use client";

import { useCallback, useEffect, useState } from "react";

import { api, explain } from "@/lib/api";
import { utc } from "@/lib/format";

type Series = {
  timeframe: string;
  status: string;
  last_candle: string | null;
  delay_seconds: number | null;
  delayed_since: string | null;
  open_gaps: number;
};
type Health = {
  timeframes: string[];
  as_of: string;
  items: { instrument: string; display_name: string; asset_class: string; series: Series[] }[];
};
type Gap = {
  id: number;
  gap_from: string;
  gap_to: string;
  detected_at: string;
  filled_at: string | null;
  minutes: number;
};
type History = {
  instrument: string;
  display_name: string;
  timeframe: string;
  status: string;
  last_candle: string | null;
  delayed_since: string | null;
  gaps: Gap[];
};

const TF_LABEL: Record<string, string> = {
  "5m": "5m",
  "15m": "15m",
  "1h": "1H",
  "4h": "4H",
  "1d": "1D",
};

function hhmm(iso: string | null): string {
  return iso ? utc(iso).slice(11, 16) : "—";
}

function cell(s: Series): { text: string; tone: string } {
  if (s.status === "ok") return { text: `OK · ${hhmm(s.last_candle)}`, tone: "ok" };
  if (s.status === "delayed")
    return { text: `Delayed ${Math.round((s.delay_seconds ?? 0) / 60)} min`, tone: "warn" };
  if (s.status === "backfilling") return { text: "Backfilling", tone: "info" };
  return { text: "No data", tone: "bad" };
}

// Data health (Detailed Design 5.3, FR-ADM-11; design board "AdminDataHealth"): the 11 x 5
// series grid with last candle and delay, and one series' gap history on click.
export default function DataHealthPage() {
  const [health, setHealth] = useState<Health | null>(null);
  const [pick, setPick] = useState<{ instrument: string; timeframe: string } | null>(null);
  const [history, setHistory] = useState<History | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      setHealth(await api<Health>("/data-health"));
    } catch (err) {
      setError(explain(err));
    }
  }, []);

  useEffect(() => {
    void load();
    const timer = setInterval(() => void load(), 60_000);
    return () => clearInterval(timer);
  }, [load]);

  useEffect(() => {
    if (!pick) return;
    setHistory(null);
    api<History>(`/data-health/${pick.instrument}/${pick.timeframe}`)
      .then(setHistory)
      .catch((err) => setError(explain(err)));
  }, [pick]);

  const all = health?.items.flatMap((i) => i.series) ?? [];
  const count = (st: string) => all.filter((s) => s.status === st).length;

  return (
    <div className="split">
      <div className="grow">
        <div className="card__head">
          <h1>Data health</h1>
          {health && (
            <span className="muted" data-testid="health-summary">
              {all.length} series · {count("ok")} OK · {count("delayed")} delayed ·{" "}
              {count("backfilling")} backfilling · checked {hhmm(health.as_of)} UTC · cell shows
              last candle close (UTC)
            </span>
          )}
        </div>
        {error && <p className="banner banner--error">{error}</p>}
        {health && (
          <div className="card table-wrap">
            <table className="health-grid" data-testid="health-grid">
              <thead>
                <tr>
                  <th scope="col">Instrument</th>
                  {health.timeframes.map((tf) => (
                    <th key={tf} scope="col">
                      {TF_LABEL[tf] ?? tf}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {health.items.map((i) => (
                  <tr key={i.instrument}>
                    <th scope="row">{i.display_name}</th>
                    {i.series.map((s) => {
                      const c = cell(s);
                      const on =
                        pick?.instrument === i.instrument && pick.timeframe === s.timeframe;
                      const tf = TF_LABEL[s.timeframe] ?? s.timeframe;
                      return (
                        <td key={s.timeframe}>
                          <button
                            type="button"
                            className={`health-cell health-cell--${c.tone}`}
                            aria-pressed={on}
                            aria-label={`${i.display_name} ${tf}: ${c.text}`}
                            onClick={() =>
                              setPick({ instrument: i.instrument, timeframe: s.timeframe })
                            }
                          >
                            {c.text}
                            {s.open_gaps > 0 && <span className="muted"> · {s.open_gaps} gap</span>}
                          </button>
                        </td>
                      );
                    })}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>

      {pick && (
        <aside className="panel" aria-label="Series detail">
          {!history ? (
            <p className="muted">Loading…</p>
          ) : (
            <>
              <h2>
                {history.display_name} · {TF_LABEL[history.timeframe] ?? history.timeframe}
              </h2>
              <span className={history.status === "ok" ? "policy-in" : "policy-out"}>
                {history.status === "delayed" && history.delayed_since
                  ? `Delayed since ${hhmm(history.delayed_since)} UTC`
                  : history.status === "ok"
                    ? "OK"
                    : history.status}
              </span>
              <span className="muted">Last candle {utc(history.last_candle)} UTC</span>
              {history.status === "delayed" && (
                <span className="hint">
                  Alerts and new setups for this series are paused while delayed.
                </span>
              )}
              <h3>Gap history</h3>
              {history.gaps.length === 0 ? (
                <p className="muted">No gaps recorded.</p>
              ) : (
                <div className="table-wrap">
                  <table data-testid="gap-history">
                    <thead>
                      <tr>
                        <th scope="col">From</th>
                        <th scope="col">To</th>
                        <th scope="col">Minutes</th>
                        <th scope="col">Filled</th>
                      </tr>
                    </thead>
                    <tbody>
                      {history.gaps.map((g) => (
                        <tr key={g.id}>
                          <td>{utc(g.gap_from)}</td>
                          <td>{utc(g.gap_to)}</td>
                          <td>{g.minutes}</td>
                          <td className={g.filled_at ? undefined : "policy-out"}>
                            {g.filled_at ? utc(g.filled_at) : "open"}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </>
          )}
        </aside>
      )}
    </div>
  );
}
