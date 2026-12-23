"use client";

import Link from "next/link";
import { type FormEvent, useCallback, useEffect, useMemo, useState } from "react";

import { useMe } from "@/components/layout/AppShell";
import { ConfirmDialog } from "@/components/ui/ConfirmDialog";
import { LockIcon } from "@/components/ui/Icons";
import { api, ApiError } from "@/lib/api";
import { TIMEFRAME_LABELS } from "@/lib/time";
import type {
  AlertList,
  AlertRule,
  AlertTemplate,
  Instrument,
  ProfileList,
  ProfileSummary,
} from "@/lib/types";

import {
  directionLabel,
  isZoneTemplate,
  ruleStatus,
  TEMPLATES,
  templateName,
  TF_OPTIONS,
} from "./model";

type Draft = {
  template: AlertTemplate;
  instruments: string[];
  timeframe: "15m" | "1h" | "4h";
  direction: "" | "bull" | "bear";
  min_score: number;
  cooldown_minutes: number;
  profile_version_id: string;
};

const EMPTY: Draft = {
  template: "setup_confirmed",
  instruments: [],
  timeframe: "1h",
  direction: "",
  min_score: 60,
  cooldown_minutes: 15,
  profile_version_id: "",
};

function draftOf(rule: AlertRule): Draft {
  return {
    template: rule.template,
    instruments: rule.instruments,
    timeframe: rule.timeframe,
    direction: rule.direction ?? "",
    min_score: rule.min_score,
    cooldown_minutes: rule.cooldown_minutes,
    profile_version_id: rule.profile_version_id ?? "",
  };
}

function errorText(err: unknown): string {
  if (!(err instanceof ApiError)) return "Something went wrong. Try again.";
  if (err.code === "plan_required") return "Your plan does not include this. Upgrade to Pro.";
  if (err.code === "plan_limit") return "You have reached your plan's limit of active alerts.";
  const first = (err.details.errors as { field: string; issue: string }[] | undefined)?.[0];
  if (first?.issue === "setup_alerts_use_official_settings")
    return "Setup and score alerts always use the official settings. Pick a zone alert for a profile.";
  return err.message;
}

// /alerts (Detailed Design 5.2 Alerts; task 3.7; approved design board "Main"): every rule
// with its status, pause/resume/delete, and the New alert panel.
export function AlertsPage() {
  const me = useMe();
  const isPro = me.entitlements.mtf_detail === "full";
  const [list, setList] = useState<AlertList | null>(null);
  const [instruments, setInstruments] = useState<Instrument[]>([]);
  const [profiles, setProfiles] = useState<ProfileSummary[]>([]);
  const [editing, setEditing] = useState<AlertRule | "new" | null>(null);
  const [draft, setDraft] = useState<Draft>(EMPTY);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [deleting, setDeleting] = useState<AlertRule | null>(null);

  const load = useCallback(async () => {
    setList(await api<AlertList>("/alerts"));
  }, []);

  useEffect(() => {
    void load();
    void api<{ items: Instrument[] }>("/instruments").then((r) => setInstruments(r.items));
    if (me.entitlements.custom_settings)
      api<ProfileList>("/profiles")
        .then((r) => setProfiles(r.items))
        .catch(() => setProfiles([]));
  }, [load, me.entitlements.custom_settings]);

  const names = useMemo(
    () => Object.fromEntries(instruments.map((i) => [i.code, i.display_name])),
    [instruments],
  );

  function openNew() {
    setDraft(EMPTY);
    setError(null);
    setEditing("new");
  }

  function openEdit(rule: AlertRule) {
    setDraft(draftOf(rule));
    setError(null);
    setEditing(rule);
  }

  async function act(rule: AlertRule, body: { paused: boolean } | null) {
    setError(null);
    try {
      if (body === null) await api(`/alerts/${rule.id}`, { method: "DELETE" });
      else await api(`/alerts/${rule.id}`, { method: "PATCH", body });
      await load();
    } catch (err) {
      setError(errorText(err));
    }
  }

  async function submit(e: FormEvent) {
    e.preventDefault();
    if (draft.instruments.length === 0) return setError("Pick at least one instrument.");
    setBusy(true);
    setError(null);
    const body = {
      template: draft.template,
      instruments: draft.instruments,
      timeframe: draft.timeframe,
      direction: draft.direction || null,
      min_score: draft.min_score,
      cooldown_minutes: draft.cooldown_minutes,
      profile_version_id: draft.profile_version_id || null,
    };
    try {
      if (editing === "new") await api("/alerts", { method: "POST", body });
      else if (editing) await api(`/alerts/${editing.id}`, { method: "PATCH", body });
      setEditing(null);
      await load();
    } catch (err) {
      setError(errorText(err));
    } finally {
      setBusy(false);
    }
  }

  const zone = isZoneTemplate(draft.template);
  const toggle = (code: string) =>
    setDraft((d) => ({
      ...d,
      instruments: d.instruments.includes(code)
        ? d.instruments.filter((c) => c !== code)
        : [...d.instruments, code],
    }));

  return (
    <div className="alerts-page">
      <div className="alerts-main">
        <div className="page-head">
          <h1>Alerts</h1>
          {list && (
            <span className="muted" data-testid="alert-count">
              {list.limits.active} of {list.limits.max_alert_rules} active rules ({me.plan.name})
            </span>
          )}
          <span className="ws-grow" />
          <Link href="/alerts/history">Alert history</Link>
          <button type="button" className="button" onClick={openNew}>
            New alert
          </button>
        </div>
        {error && editing === null && (
          <p className="banner banner--error" role="alert">
            {error}
          </p>
        )}
        <section className="table-card" aria-label="Alert rules">
          {list === null ? (
            <p className="muted">Loading…</p>
          ) : list.items.length === 0 ? (
            <div className="empty">
              <p>No alerts yet. Get an in-app notification and an email when a setup forms.</p>
              <button type="button" className="button" onClick={openNew}>
                Create your first alert
              </button>
            </div>
          ) : (
            <div className="table-wrap">
              <table className="data-table">
                <thead>
                  <tr>
                    <th scope="col">Alert</th>
                    <th scope="col">Instruments</th>
                    <th scope="col">TF</th>
                    <th scope="col">Min score</th>
                    <th scope="col">Status</th>
                    <th scope="col">
                      <span className="sr-only">Actions</span>
                    </th>
                  </tr>
                </thead>
                <tbody>
                  {list.items.map((rule) => {
                    const status = ruleStatus(rule, names, isPro);
                    const title = templateName(rule.template, rule.min_score);
                    const anyZone = isZoneTemplate(rule.template) && rule.min_score === 0;
                    return (
                      <tr
                        key={rule.id}
                        className={rule.paused || rule.inactive_reason ? "row--quiet" : undefined}
                        data-testid="alert-row"
                      >
                        <td>
                          <strong>{title}</strong>
                          <span className="cell-sub">
                            {directionLabel(rule.direction)}
                            {rule.profile
                              ? ` · profile “${rule.profile.name}” v${rule.profile.version}`
                              : ""}
                            {` · cooldown ${rule.cooldown_minutes} min`}
                          </span>
                        </td>
                        <td>{rule.instruments.map((c) => names[c] ?? c).join(", ")}</td>
                        <td>{TIMEFRAME_LABELS[rule.timeframe]}</td>
                        <td>{anyZone ? "Any" : `${rule.min_score}+`}</td>
                        <td className={`status status--${status.tone}`}>{status.text}</td>
                        <td>
                          <span className="row-actions">
                            {status.upgrade ? (
                              <Link href="/upgrade" className="pro-link">
                                <LockIcon size={14} /> Upgrade to resume
                              </Link>
                            ) : (
                              <>
                                <button
                                  type="button"
                                  className="button button--secondary button--small"
                                  onClick={() => openEdit(rule)}
                                >
                                  Edit
                                </button>
                                <button
                                  type="button"
                                  className="button button--secondary button--small"
                                  onClick={() => void act(rule, { paused: !rule.paused })}
                                >
                                  {rule.paused ? "Resume" : "Pause"}
                                </button>
                              </>
                            )}
                            <button
                              type="button"
                              className="button button--ghost-danger button--small"
                              aria-label={`Delete alert: ${title}`}
                              onClick={() => setDeleting(rule)}
                            >
                              Delete
                            </button>
                          </span>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          )}
        </section>
        <p className="hint">
          Only active rules count toward your limit (Free 3, Pro 20). After a downgrade nothing is
          deleted: extra rules show why they stopped. One alert per event per rule; a second event
          inside the cooldown is not sent.
        </p>
      </div>

      {editing !== null && (
        <aside className="alert-panel" aria-label={editing === "new" ? "New alert" : "Edit alert"}>
          <form onSubmit={submit} className="alert-form">
            <h2>{editing === "new" ? "New alert" : "Edit alert"}</h2>
            <label className="field">
              Alert when
              <select
                name="template"
                value={draft.template}
                onChange={(e) => {
                  const template = e.target.value as AlertTemplate;
                  setDraft((d) => ({
                    ...d,
                    template,
                    profile_version_id: isZoneTemplate(template) ? d.profile_version_id : "",
                  }));
                }}
              >
                {TEMPLATES.map((t) => (
                  <option key={t.value} value={t.value}>
                    {t.option}
                  </option>
                ))}
              </select>
            </label>
            <fieldset className="field">
              <legend>Instruments (1–11)</legend>
              <div className="chip-grid">
                {instruments.map((i) => (
                  <button
                    key={i.code}
                    type="button"
                    className="chip"
                    aria-pressed={draft.instruments.includes(i.code)}
                    disabled={!i.available}
                    title={i.available ? undefined : "Metals and energy are on Pro"}
                    data-testid={`alert-instrument-${i.code}`}
                    onClick={() => toggle(i.code)}
                  >
                    {!i.available && <LockIcon size={12} />} {i.display_name}
                  </button>
                ))}
              </div>
            </fieldset>
            <div className="form-grid">
              <label className="field">
                Timeframe
                <select
                  name="timeframe"
                  value={draft.timeframe}
                  onChange={(e) =>
                    setDraft((d) => ({ ...d, timeframe: e.target.value as Draft["timeframe"] }))
                  }
                >
                  {TF_OPTIONS.map((t) => (
                    <option key={t.value} value={t.value}>
                      {t.label}
                    </option>
                  ))}
                </select>
              </label>
              <label className="field">
                Direction
                <select
                  name="direction"
                  value={draft.direction}
                  onChange={(e) =>
                    setDraft((d) => ({ ...d, direction: e.target.value as Draft["direction"] }))
                  }
                >
                  <option value="">Both</option>
                  <option value="bull">Bullish</option>
                  <option value="bear">Bearish</option>
                </select>
              </label>
              <label className="field">
                Minimum score
                <input
                  name="min_score"
                  type="number"
                  min={0}
                  max={100}
                  value={draft.min_score}
                  onChange={(e) => setDraft((d) => ({ ...d, min_score: Number(e.target.value) }))}
                />
              </label>
              <label className="field">
                Cooldown (minutes)
                <input
                  name="cooldown_minutes"
                  type="number"
                  min={0}
                  max={1440}
                  value={draft.cooldown_minutes}
                  onChange={(e) =>
                    setDraft((d) => ({ ...d, cooldown_minutes: Number(e.target.value) }))
                  }
                />
              </label>
            </div>
            <label className="field">
              Settings
              <select
                name="profile_version_id"
                value={draft.profile_version_id}
                disabled={!zone || profiles.length === 0}
                onChange={(e) => setDraft((d) => ({ ...d, profile_version_id: e.target.value }))}
              >
                <option value="">Official settings</option>
                {editing !== "new" &&
                  editing.profile &&
                  !profiles.some((p) => p.latest_version.id === editing.profile_version_id) && (
                    <option value={editing.profile_version_id ?? ""}>
                      {editing.profile.name} (v{editing.profile.version})
                    </option>
                  )}
                {profiles.map((p) => (
                  <option key={p.id} value={p.latest_version.id}>
                    {p.name} (v{p.latest_version.version})
                  </option>
                ))}
              </select>
              <span className="hint">
                {zone
                  ? "Sent in the app and by email. A profile alert stays on the version you pick until you move it."
                  : "Setup and score alerts always use the official settings. Sent in the app and by email."}
              </span>
            </label>
            {error && (
              <p className="error" role="alert">
                {error}
              </p>
            )}
            <div className="row-actions">
              <button type="submit" className="button" disabled={busy}>
                {editing === "new" ? "Create alert" : "Save changes"}
              </button>
              <button
                type="button"
                className="button button--secondary"
                onClick={() => setEditing(null)}
              >
                Cancel
              </button>
            </div>
          </form>
        </aside>
      )}
      <ConfirmDialog
        open={deleting !== null}
        title="Delete this alert?"
        confirmLabel="Delete alert"
        danger
        onConfirm={() => {
          const rule = deleting;
          setDeleting(null);
          if (rule) void act(rule, null);
        }}
        onCancel={() => setDeleting(null)}
      >
        {deleting ? templateName(deleting.template, deleting.min_score) : ""}. Its history stays in
        Alert history. This cannot be undone.
      </ConfirmDialog>
    </div>
  );
}
