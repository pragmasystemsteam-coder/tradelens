"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useId, useRef, useState } from "react";

import { BellIcon } from "@/components/ui/Icons";
import { api } from "@/lib/api";
import { openStream } from "@/lib/sse";
import { formatTime } from "@/lib/time";
import type { NotificationItem, NotificationPage } from "@/lib/types";

const SHOWN = 5;
const TOAST_MS = 6000;

type Toast = { id: number; title: string; link: string | null };

/** Only same-site relative links are followed (the API also refuses anything else). */
export function safeLink(link: string | null | undefined): string | null {
  return link && /^\/(?![/\\])[^\\\x00-\x1f\x7f]*$/.test(link) ? link : null;
}

// Top-bar bell (Detailed Design 5.2, task 3.7): unread count from `/me`, kept live by the
// `notification` SSE message on the user's channel; the dropdown shows the newest five with
// "Mark all read" and a link to every notification. A new alert also shows a short toast.
export function NotificationBell({
  initialUnread,
  timeZone,
}: {
  initialUnread: number;
  timeZone: string;
}) {
  const router = useRouter();
  const [unread, setUnread] = useState(initialUnread);
  const [open, setOpen] = useState(false);
  const [items, setItems] = useState<NotificationItem[] | null>(null);
  const [toast, setToast] = useState<Toast | null>(null);
  const rootRef = useRef<HTMLDivElement | null>(null);
  const panelId = useId();

  const load = useCallback(async () => {
    const page = await api<NotificationPage>("/notifications");
    setItems(page.items.slice(0, SHOWN));
    setUnread(page.unread_count);
  }, []);

  useEffect(
    () =>
      openStream([], {
        onEvent: (event, data) => {
          if (event !== "notification") return;
          setUnread(Number(data.unread_count ?? 0));
          setToast({
            id: Number(data.id),
            title: String(data.title ?? "New alert"),
            link: safeLink(data.link as string | null),
          });
          setItems(null); // refetch on the next open
        },
        onReconnect: () => void load().catch(() => undefined),
      }),
    [load],
  );

  useEffect(() => {
    if (!toast) return;
    const t = setTimeout(() => setToast(null), TOAST_MS);
    return () => clearTimeout(t);
  }, [toast]);

  useEffect(() => {
    if (!open) return;
    if (items === null) void load().catch(() => setItems([]));
    const onDown = (e: MouseEvent) => {
      if (rootRef.current && !rootRef.current.contains(e.target as Node)) setOpen(false);
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") setOpen(false);
    };
    document.addEventListener("mousedown", onDown);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("mousedown", onDown);
      document.removeEventListener("keydown", onKey);
    };
  }, [open, items, load]);

  async function markAll() {
    const r = await api<{ unread_count: number }>("/notifications/read-all", { method: "POST" });
    setUnread(r.unread_count);
    setItems((cur) => cur?.map((n) => ({ ...n, read: true })) ?? null);
  }

  async function follow(n: NotificationItem) {
    if (!n.read) {
      const r = await api<{ unread_count: number }>(`/notifications/${n.id}/read`, {
        method: "POST",
      }).catch(() => null);
      if (r) setUnread(r.unread_count);
    }
    setOpen(false);
    const to = safeLink(n.link);
    if (to) router.push(to);
  }

  const label = unread > 0 ? `Notifications, ${unread} unread` : "Notifications";
  return (
    <div className="bell" ref={rootRef}>
      <button
        type="button"
        className="bell__button"
        aria-label={label}
        aria-expanded={open}
        aria-controls={panelId}
        data-testid="bell"
        onClick={() => setOpen((o) => !o)}
      >
        <BellIcon size={20} />
        {unread > 0 && (
          <span className="bell__count" data-testid="bell-count" aria-hidden="true">
            {unread > 99 ? "99+" : unread}
          </span>
        )}
      </button>
      {open && (
        <div className="bell__panel" id={panelId} role="dialog" aria-label="Notifications">
          <div className="bell__head">
            <strong>Notifications</strong>
            <button
              type="button"
              className="link-button"
              onClick={() => void markAll()}
              disabled={unread === 0}
            >
              Mark all read
            </button>
          </div>
          {items === null ? (
            <p className="bell__empty muted">Loading…</p>
          ) : items.length === 0 ? (
            <p className="bell__empty muted">No notifications yet.</p>
          ) : (
            <ul className="bell__list">
              {items.map((n) => (
                <li key={n.id}>
                  <button
                    type="button"
                    className={n.read ? "bell__item" : "bell__item bell__item--unread"}
                    onClick={() => void follow(n)}
                  >
                    <strong>
                      {!n.read && <span className="sr-only">Unread: </span>}
                      {n.title}
                    </strong>
                    <span className="muted">{formatTime(n.created_at, timeZone)}</span>
                  </button>
                </li>
              ))}
            </ul>
          )}
          <Link className="bell__all" href="/notifications" onClick={() => setOpen(false)}>
            See all notifications
          </Link>
        </div>
      )}
      <div className="toast-region" aria-live="polite">
        {toast && (
          <div className="toast" data-testid="toast">
            <BellIcon size={16} />
            <span>{toast.title}</span>
            {toast.link && (
              <Link href={toast.link} onClick={() => setToast(null)}>
                Open
              </Link>
            )}
            <button
              type="button"
              className="toast__close"
              aria-label="Dismiss"
              onClick={() => setToast(null)}
            >
              ×
            </button>
          </div>
        )}
      </div>
    </div>
  );
}
