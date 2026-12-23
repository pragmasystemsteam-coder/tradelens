"use client";

import { type FormEvent, useCallback, useEffect, useState } from "react";

import { useStaff } from "@/components/Shell";
import { api, explain } from "@/lib/api";
import { utc } from "@/lib/format";
import { weightRows } from "@/lib/weights";

type Value = string | number | null;
type Activation = {
  id: number;
  status: "pending" | "warmed" | "done" | "failed";
  reason: string;
  requested_at: string;
  activated_at: string | null;
  error: string | null;
};
type Summary = {
  version: string;
  note: string;
  settings_hash: string;
  scoring_version: string | null;
  created_at: string;
  created_by: string | null;
  is_active: boolean;
  activation: Activation | null;
};
type Detail = {
  version: string;
  note: string;
  is_active: boolean;
  settings_hash: string;
  created_at: string;
  user: Record<string, Value>;
  weights: Record<string, unknown>;
  presets: { code: string; name: string; settings: Record<string, Value> }[];
  activations: Activation[];
};

const COLS: [string, string][] = [
  ["internal_pivot", "Int. pivot"],
  ["external_pivot", "Ext. pivot"],
  ["displacement", "Displ."],
  ["fvg_min_m", "FVG min"],
  ["eq_tol_m", "EQ tol"],
  ["zone_max_age", "Zone age"],
  ["zone_max_retests", "Retests"],
  ["counter_trend", "Counter-trend"],
];
const STATUS: Record<Activation["status"], string> = {
  pending: "Warming up",
  warmed: "Switches at next close",
  done: "Activated",
  failed: "Failed",
};
const CHANGES_HINT = `{
  "presets": { "swing": { "fvg_min_m": 500 } },
  "user": {},
  "weights": {}
}`;

function shown(v: Value | undefined): string {
  return v === null || v === undefined ? "auto" : String(v);
}

// Official rules (Detailed Design 5.3, FR-ADM-10; design board "AdminRules"): versions, their
// settings, weights and presets, "New from active" and activation with a reason. Admin only.
export default function RulesPage() {
  const staff = useStaff();
  const [items, setItems] = useState<Summary[]>([]);
  const [selected, setSelected] = useState<string | null>(null);
  const [detail, setDetail] = useState<Detail | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [ok, setOk] = useState<string | null>(null);
  const [creating, setCreating] = useState(false);
  const [version, setVersion] = useState("");
  const [note, setNote] = useState("");
  const [changes, setChanges] = useState("{}");
  const [reason, setReason] = useState("");

  const load = useCallback(async () => {
    const r = await api<{ items: Summary[] }>("/rule-versions");
    setItems(r.items);
    setSelected((cur) => cur ?? r.items.find((v) => v.is_active)?.version ?? null);
  }, []);

  useEffect(() => {
    if (staff.role === "admin") load().catch((err) => setError(explain(err)));
  }, [staff.role, load]);

  useEffect(() => {
    if (!selected) return;
    setDetail(null);
    api<Detail>(`/rule-versions/${encodeURIComponent(selected)}`)
      .then(setDetail)
      .catch((err) => setError(explain(err)));
  }, [selected]);

  if (staff.role !== "admin")
    return <p className="banner banner--error">Only an Admin can see the official rules.</p>;

  async function create(e: FormEvent) {
    e.preventDefault();
    setError(null);
    setOk(null);
    let parsed: { presets?: unknown; user?: unknown; weights?: unknown };
    try {
      parsed = JSON.parse(changes || "{}") as typeof parsed;
    } catch {
      return setError("Changes must be valid JSON.");
    }
    try {
      await api("/rule-versions", {
        method: "POST",
        body: {
          version: version.trim(),
          note: note.trim(),
          user: parsed.user ?? null,
          weights: parsed.weights ?? null,
          presets: parsed.presets ?? null,
        },
      });
      setCreating(false);
      setOk(`Created ${version.trim()} (not active).`);
      setSelected(version.trim());
      setVersion("");
      setNote("");
      setChanges("{}");
      await load();
    } catch (err) {
      setError(explain(err));
    }
  }

  async function activate(e: FormEvent) {
    e.preventDefault();
    if (!detail) return;
    setError(null);
    setOk(null);
    try {
      await api(`/rule-versions/${encodeURIComponent(detail.version)}/activate`, {
        method: "POST",
        body: { reason: reason.trim() },
      });
      setReason("");
      setOk(`${detail.version} is warming up. It goes live at the next candle close.`);
      await load();
      setDetail(await api<Detail>(`/rule-versions/${encodeURIComponent(detail.version)}`));
    } catch (err) {
      setError(explain(err));
    }
  }

  const open = items.some(
    (v) => v.activation && ["pending", "warmed"].includes(v.activation.status),
  );

  return (
    <div className="split">
      <div className="grow">
        <div className="card__head">
          <h1>Official rules</h1>
          <button type="button" className="button" onClick={() => setCreating((c) => !c)}>
            New from active
          </button>
        </div>
        {error && <p className="banner banner--error">{error}</p>}
        {ok && <p className="banner banner--ok">{ok}</p>}
        {creating && (
          <form className="card" onSubmit={create} aria-label="New rule version">
            <label className="field">
              Version (for example r1.1)
              <input
                name="version"
                value={version}
                required
                pattern="r\d{1,3}\.\d{1,3}"
                onChange={(e) => setVersion(e.target.value)}
              />
            </label>
            <label className="field">
              Note
              <input name="note" value={note} required onChange={(e) => setNote(e.target.value)} />
            </label>
            <label className="field">
              Changes from the active version (JSON; only listed values are accepted)
              <textarea
                name="changes"
                rows={6}
                value={changes}
                placeholder={CHANGES_HINT}
                onChange={(e) => setChanges(e.target.value)}
              />
            </label>
            <div className="actions">
              <button type="submit" className="button">
                Create version
              </button>
              <button
                type="button"
                className="button button--secondary"
                onClick={() => setCreating(false)}
              >
                Cancel
              </button>
            </div>
          </form>
        )}
        <section className="card version-list" aria-label="Rule versions">
          {items.map((v) => (
            <button
              key={v.version}
              type="button"
              className="version-row"
              aria-current={v.version === selected ? "true" : undefined}
              data-testid="rule-version"
              onClick={() => setSelected(v.version)}
            >
              <span>
                <strong>{v.version}</strong>{" "}
                <span className="muted">
                  ·{" "}
                  {v.is_active
                    ? "active"
                    : v.activation
                      ? STATUS[v.activation.status].toLowerCase()
                      : "draft, not active"}
                </span>
              </span>
              <span className="muted">
                {utc(v.created_at)} UTC · {v.created_by ?? "seed"} · “{v.note}”
              </span>
            </button>
          ))}
        </section>
        <p className="hint">Versions never change once saved. Support cannot see this page.</p>
      </div>

      <section className="panel" aria-label="Rule version detail">
        {!detail ? (
          <p className="muted">{selected ? "Loading…" : "Pick a version."}</p>
        ) : (
          <>
            <div className="card__head">
              <h2>{detail.version}</h2>
              <span className={detail.is_active ? "policy-in" : "muted"}>
                {detail.is_active ? "Active" : "Not active"}
              </span>
              <code className="muted">hash {detail.settings_hash.slice(0, 12)}…</code>
            </div>
            <div className="table-wrap">
              <table data-testid="rule-presets" className="table--compact">
                <thead>
                  <tr>
                    <th scope="col">Preset</th>
                    {COLS.map(([, label]) => (
                      <th key={label} scope="col">
                        {label}
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {detail.presets.map((p) => (
                    <tr key={p.code}>
                      <td>{p.code === "default" ? `${p.name} (scanner)` : p.name}</td>
                      {COLS.map(([k]) => (
                        <td key={k}>{shown(p.settings[k])}</td>
                      ))}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <details>
              <summary>Score weights</summary>
              <div className="table-wrap">
                <table data-testid="rule-weights" className="table--compact">
                  <thead>
                    <tr>
                      <th scope="col">Part</th>
                      <th scope="col">Weight</th>
                      <th scope="col">Points</th>
                    </tr>
                  </thead>
                  <tbody>
                    {weightRows(detail.weights).map((r) => (
                      <tr key={`${r.group}:${r.label}`}>
                        <td className="muted">{r.group}</td>
                        <td>{r.label}</td>
                        <td>{r.value}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </details>
            {detail.activations.length > 0 && (
              <div className="table-wrap">
                <table>
                  <thead>
                    <tr>
                      <th scope="col">Requested (UTC)</th>
                      <th scope="col">Status</th>
                      <th scope="col">Reason</th>
                    </tr>
                  </thead>
                  <tbody>
                    {detail.activations.map((a) => (
                      <tr key={a.id}>
                        <td>{utc(a.requested_at)}</td>
                        <td className={a.status === "failed" ? "policy-out" : undefined}>
                          {STATUS[a.status]}
                          {a.error ? ` · ${a.error}` : ""}
                        </td>
                        <td>{a.reason}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
            {!detail.is_active && (
              <form className="card" onSubmit={activate} aria-label={`Activate ${detail.version}`}>
                <strong>Activate {detail.version}</strong>
                <label className="field">
                  Reason (required, written to the activity log)
                  <input
                    name="reason"
                    value={reason}
                    minLength={3}
                    required
                    placeholder="Why this version goes live"
                    onChange={(e) => setReason(e.target.value)}
                  />
                </label>
                <button type="submit" className="button button--pro" disabled={open}>
                  Activate
                </button>
                <span className="hint">
                  {open
                    ? "Another activation is in progress."
                    : "The worker warms up the new settings first (no setups or alerts from history), then switches at the next candle close."}
                </span>
              </form>
            )}
          </>
        )}
      </section>
    </div>
  );
}
