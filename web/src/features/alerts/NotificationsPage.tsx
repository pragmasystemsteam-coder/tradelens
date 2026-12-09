"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";

import { useMe } from "@/components/layout/AppShell";
import { safeLink } from "@/components/layout/NotificationBell";
import { api } from "@/lib/api";
import { formatTime } from "@/lib/time";
import type { NotificationItem, NotificationPage } from "@/lib/types";

// /notifications (Detailed Design 5.2; task 3.7): every in-app notification, newest first,
// with unread filtering, mark one read on open, and "Mark all read".
export function NotificationsPage() {
  const me = useMe();
  const [items, setItems] = useState<NotificationItem[] | null>(null);
  const [unread, setUnread] = useState(0);
  const [onlyUnread, setOnlyUnread] = useState(false);
  const [cursor, setCursor] = useState<string | null>(null);

  const load = useCallback(
    async (from: string | null) => {
      const page = await api<NotificationPage>("/notifications", {
        query: { cursor: from, unread: onlyUnread ? 1 : undefined },
      });
      setItems((cur) => (from && cur ? [...cur, ...page.items] : page.items));
      setUnread(page.unread_count);
      setCursor(page.next_cursor);
    },
    [onlyUnread],
  );

  useEffect(() => {
    void load(null);
  }, [load]);

  async function markAll() {
    const r = await api<{ unread_count: number }>("/notifications/read-all", { method: "POST" });
    setUnread(r.unread_count);
    setItems((cur) => cur?.map((n) => ({ ...n, read: true })) ?? null);
  }

  async function markRead(n: NotificationItem) {
    if (n.read) return;
    const r = await api<{ unread_count: number }>(`/notifications/${n.id}/read`, {
      method: "POST",
    });
    setUnread(r.unread_count);
    setItems((cur) => cur?.map((x) => (x.id === n.id ? { ...x, read: true } : x)) ?? null);
  }

  return (
    <div className="alerts-main">
      <div className="page-head">
        <h1>Notifications</h1>
        <span className="muted" data-testid="unread-count">
          {unread} unread
        </span>
        <span className="ws-grow" />
        <label className="check">
          <input
            type="checkbox"
            checked={onlyUnread}
            onChange={(e) => setOnlyUnread(e.target.checked)}
          />{" "}
          Unread only
        </label>
        <button
          type="button"
          className="button button--secondary"
          disabled={unread === 0}
          onClick={() => void markAll()}
        >
          Mark all read
        </button>
      </div>
      <section className="table-card" aria-label="Notifications">
        {items === null ? (
          <p className="muted">Loading…</p>
        ) : items.length === 0 ? (
          <p className="empty">No notifications.</p>
        ) : (
          <ul className="note-list">
            {items.map((n) => {
              const link = safeLink(n.link);
              return (
                <li
                  key={n.id}
                  className={n.read ? "note" : "note note--unread"}
                  data-testid="notification"
                >
                  <div>
                    <strong>
                      {!n.read && <span className="sr-only">Unread: </span>}
                      {link ? (
                        <Link href={link} onClick={() => void markRead(n)}>
                          {n.title}
                        </Link>
                      ) : (
                        n.title
                      )}
                    </strong>
                    <p className="muted">{n.body}</p>
                  </div>
                  <span className="muted">{formatTime(n.created_at, me.user.timezone)}</span>
                  {!n.read && (
                    <button type="button" className="link-button" onClick={() => void markRead(n)}>
                      Mark read
                    </button>
                  )}
                </li>
              );
            })}
          </ul>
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
    </div>
  );
}
