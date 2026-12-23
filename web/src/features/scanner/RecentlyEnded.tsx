"use client";

import Link from "next/link";

import { formatTime } from "@/lib/time";
import type { EndedSetup } from "@/lib/types";

export const ENDED_LABELS: Record<EndedSetup["status"], { label: string; title: string }> = {
  target_reached: {
    label: "Target reached",
    title: "Price reached the opposing level before coming back to the zone",
  },
  aged_out: {
    label: "Too old",
    title: "Older than the limit for its timeframe: 12 hours (15m), 2 days (1H), 7 days (4H)",
  },
};

// Day 9 (client report issue 3): setups that played out or aged out leave the ranked list and
// show here for 3 days, with why they ended.
export function RecentlyEnded({ rows, timeZone }: { rows: EndedSetup[]; timeZone: string }) {
  if (rows.length === 0) return null;
  return (
    <details className="ended" data-testid="recently-ended">
      <summary>
        Recently ended <span className="muted">({rows.length}, last 3 days)</span>
      </summary>
      <ul className="ended__list">
        {rows.map((r) => {
          const why = ENDED_LABELS[r.status];
          return (
            <li key={r.id} data-testid="ended-row">
              <Link
                className="ended__row"
                href={`/chart/${r.instrument}/${r.timeframe}?setup=${r.id}`}
                aria-label={`${r.display_name} ${r.direction === "bull" ? "bullish" : "bearish"} ${r.timeframe.toUpperCase()} setup, score ${r.combined}, ${why.label}, ended ${formatTime(r.ended_at, timeZone)}`}
              >
                <span className="ended__score">{r.combined}</span>
                <strong>{r.display_name}</strong>
                <span className={`dir dir--${r.direction}`}>
                  <span aria-hidden="true">{r.direction === "bull" ? "▲" : "▼"}</span>
                  {r.direction === "bull" ? "Bullish" : "Bearish"}
                </span>
                <span className="badge">{r.timeframe.toUpperCase()}</span>
                <span className="badge badge--ended" title={why.title} data-testid="ended-label">
                  {why.label}
                </span>
                <span className="muted ended__time">ended {formatTime(r.ended_at, timeZone)}</span>
              </Link>
            </li>
          );
        })}
      </ul>
    </details>
  );
}
