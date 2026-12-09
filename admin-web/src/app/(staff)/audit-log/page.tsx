"use client";

import { type FormEvent, useCallback, useEffect, useState } from "react";

import { useStaff } from "@/components/Shell";
import { api, explain } from "@/lib/api";
import { utc } from "@/lib/format";

type Entry = {
  id: number;
  actor: string;
  action: string;
  target_type: string;
  target_id: string;
  customer: { id: string; email: string } | null;
  reason: string | null;
  at: string;
};
const ACTIONS = [
  "",
  "admin.login",
  "admin.logout",
  "plan.change",
  "refund.record",
  "refund.approve",
  "refund.reject",
  "rules.create",
  "rules.activate",
];

// Activity log (Detailed Design 5.3, FR-ADM-09): every staff action, read-only, Admin only.
export default function AuditLogPage() {
  const staff = useStaff();
  const [actor, setActor] = useState("");
  const [action, setAction] = useState("");
  const [target, setTarget] = useState("");
  const [items, setItems] = useState<Entry[]>([]);
  const [cursor, setCursor] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(
    async (after?: string) => {
      setError(null);
      try {
        const r = await api<{ items: Entry[]; next_cursor: string | null }>("/audit-log", {
          query: {
            actor: actor.trim() || undefined,
            action: action || undefined,
            target: target.trim() || undefined,
            cursor: after,
          },
        });
        setItems((cur) => (after ? [...cur, ...r.items] : r.items));
        setCursor(r.next_cursor);
      } catch (err) {
        setError(explain(err));
      }
    },
    [actor, action, target],
  );

  useEffect(() => {
    if (staff.role === "admin") void load();
    // filters apply on submit only
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [staff.role]);

  if (staff.role !== "admin")
    return <p className="banner banner--error">Only an Admin can see the activity log.</p>;

  function submit(e: FormEvent) {
    e.preventDefault();
    void load();
  }

  return (
    <>
      <h1>Activity log</h1>
      <form className="filters" onSubmit={submit}>
        <label>
          Staff email
          <input name="actor" value={actor} onChange={(e) => setActor(e.target.value)} />
        </label>
        <label>
          Action
          <select name="action" value={action} onChange={(e) => setAction(e.target.value)}>
            {ACTIONS.map((a) => (
              <option key={a} value={a}>
                {a || "Any"}
              </option>
            ))}
          </select>
        </label>
        <label>
          Target or customer ID
          <input name="target" value={target} onChange={(e) => setTarget(e.target.value)} />
        </label>
        <button type="submit" className="button">
          Filter
        </button>
      </form>
      {error && <p className="banner banner--error">{error}</p>}
      <div className="card table-wrap">
        <table data-testid="audit-log">
          <thead>
            <tr>
              <th scope="col">When (UTC)</th>
              <th scope="col">Staff</th>
              <th scope="col">Action</th>
              <th scope="col">Customer</th>
              <th scope="col">Target</th>
              <th scope="col">Reason</th>
            </tr>
          </thead>
          <tbody>
            {items.map((e) => (
              <tr key={e.id}>
                <td>{utc(e.at)}</td>
                <td>{e.actor}</td>
                <td>{e.action}</td>
                <td>{e.customer?.email ?? "—"}</td>
                <td>
                  {e.target_type} <code>{e.target_id.slice(0, 8)}</code>
                </td>
                <td>{e.reason ?? "—"}</td>
              </tr>
            ))}
          </tbody>
        </table>
        {items.length === 0 && <p className="muted">No entries.</p>}
        {cursor && (
          <button
            type="button"
            className="button button--secondary"
            onClick={() => void load(cursor)}
          >
            Load more
          </button>
        )}
      </div>
    </>
  );
}
