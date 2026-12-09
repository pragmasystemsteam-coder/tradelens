"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";

import { useMe } from "@/components/layout/AppShell";
import { api } from "@/lib/api";
import { formatTime } from "@/lib/time";
import type { AlertHistoryItem } from "@/lib/types";

import { HISTORY_STATUS, templateName } from "./model";

type HistoryPage = {
  items: AlertHistoryItem[];
  retention_days: number;
  next_cursor: string | null;
};

const CHANNEL: Record<string, string> = { in_app: "In app", email: "Email" };

function eventLink(item: AlertHistoryItem): string | null {
  const e = item.event;
  if (!e.instrument || !e.timeframe) return null;
  return `/chart/${e.instrument}/${e.timeframe}${e.setup_id ? `?setup=${e.setup_id}` : ""}`;
}

// /alerts/history (Detailed Design 5.2 Alerts; FR-ALERT-06; design board "History"): every
// delivery of the last 90 days, kept after the rule is deleted.
export function AlertHistoryPage() {
  const me = useMe();
  const tz = me.user.timezone;
  const [items, setItems] = useState<AlertHistoryItem[] | null>(null);
  const [cursor, setCursor] = useState<string | null>(null);
  const [days, setDays] = useState(90);

  const load = useCallback(async (from: string | null) => {
    const page = await api<HistoryPage>("/alerts/history", { query: { cursor: from } });
    setItems((cur) => (from && cur ? [...cur, ...page.items] : page.items));
    setCursor(page.next_cursor);
    setDays(page.retention_days);
  }, []);

  useEffect(() => {
    void load(null);
  }, [load]);

  return (
    <div className="alerts-main">
      <div className="page-head">
        <Link href="/alerts">Alerts</Link>
        <span className="muted" aria-hidden="true">
          /
        </span>
        <h1>Alert history</h1>
        <span className="ws-grow" />
        <span className="muted">
          Last {days} days · times in {tz}
        </span>
      </div>
      <section className="table-card" aria-label="Alert history">
        {items === null ? (
          <p className="muted">Loading…</p>
        ) : items.length === 0 ? (
          <p className="empty">Nothing sent yet. Alerts you receive appear here for {days} days.</p>
        ) : (
          <div className="table-wrap">
            <table className="data-table">
              <thead>
                <tr>
                  <th scope="col">Time</th>
                  <th scope="col">Rule</th>
                  <th scope="col">Event</th>
                  <th scope="col">Channel</th>
                  <th scope="col">Status</th>
                </tr>
              </thead>
              <tbody>
                {items.map((item) => {
                  const status = HISTORY_STATUS[item.status] ?? {
                    text: item.status,
                    tone: "muted",
                  };
                  const link = eventLink(item);
                  const rule = templateName(item.rule.template);
                  return (
                    <tr key={item.id} data-testid="history-row">
                      <td>{formatTime(item.sent_at, tz)}</td>
                      <td className={item.rule.deleted ? "muted" : undefined}>
                        {item.rule.deleted ? `Deleted rule (${rule})` : rule}
                      </td>
                      <td>
                        <span
                          className={`dir dir--${item.event.direction ?? "none"}`}
                          aria-hidden="true"
                        >
                          {item.event.direction === "bear"
                            ? "▼"
                            : item.event.direction === "bull"
                              ? "▲"
                              : ""}
                        </span>{" "}
                        {link ? <Link href={link}>{item.event.summary}</Link> : item.event.summary}
                      </td>
                      <td>{CHANNEL[item.channel] ?? item.channel}</td>
                      <td className={`status status--${status.tone}`}>
                        {status.text}
                        {item.reason ? ` · ${item.reason}` : ""}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
        {cursor && (
          <button
            type="button"
            className="button button--secondary"
            onClick={() => void load(cursor)}
          >
            Load older
          </button>
        )}
      </section>
      <p className="hint">
        History is kept for {days} days and stays after a rule is deleted. Scores rank setups by
        fixed rules. They are not a probability of profit.
      </p>
    </div>
  );
}
