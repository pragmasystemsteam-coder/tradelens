"use client";

import { type FormEvent, useCallback, useEffect, useMemo, useState } from "react";

import { useMe } from "@/components/layout/AppShell";
import { ConfirmDialog } from "@/components/ui/ConfirmDialog";
import { ProLock } from "@/components/ui/ProLock";
import { api, ApiError } from "@/lib/api";
import { formatTime } from "@/lib/time";
import type {
  PresetsPayload,
  ProfileDetail,
  ProfileList,
  ProfileVersion,
  SettingValue,
  UserSettings,
} from "@/lib/types";

import { KEYS, LABELS, valueLabel } from "./labels";

type Mode = "basic" | "advanced";
type MoveAsk = { profileId: string; from: number; to: number; count: number };

function same(a: UserSettings, b: UserSettings): boolean {
  return KEYS.every((k) => a[k] === b[k]);
}

// /settings (Detailed Design 5.2 Settings; task 3.7; design board "Settings"): the four
// presets, and on Pro up to 3 custom profiles with immutable versions, a Basic/Advanced
// editor, "Reset to official" and the optional move of linked alerts to a new version.
export function SettingsPage() {
  const me = useMe();
  const pro = me.entitlements.custom_settings;
  const [presets, setPresets] = useState<PresetsPayload | null>(null);
  const [list, setList] = useState<ProfileList | null>(null);
  const [selected, setSelected] = useState<string | null>(null);
  const [detail, setDetail] = useState<ProfileDetail | null>(null);
  const [draft, setDraft] = useState<UserSettings>({});
  const [mode, setMode] = useState<Mode>("basic");
  const [error, setError] = useState<string | null>(null);
  const [note, setNote] = useState<string | null>(null);
  const [move, setMove] = useState<MoveAsk | null>(null);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [newName, setNewName] = useState("");
  const [newBase, setNewBase] = useState("default");

  const official = useMemo(
    () => presets?.presets.find((p) => p.code === "default")?.settings ?? {},
    [presets],
  );

  const loadList = useCallback(async () => {
    if (!pro) return;
    const r = await api<ProfileList>("/profiles");
    setList(r);
    setSelected((cur) => cur ?? r.items[0]?.id ?? null);
  }, [pro]);

  useEffect(() => {
    void api<PresetsPayload>("/presets").then(setPresets);
    void loadList();
  }, [loadList]);

  const loadDetail = useCallback(async (id: string) => {
    const d = await api<ProfileDetail>(`/profiles/${id}`);
    setDetail(d);
    setDraft(d.versions[0]?.settings ?? {});
  }, []);

  useEffect(() => {
    if (selected) void loadDetail(selected);
    else setDetail(null);
  }, [selected, loadDetail]);

  function fail(err: unknown) {
    if (!(err instanceof ApiError)) return setError("Something went wrong. Try again.");
    if (err.code === "profile_in_use")
      return setError("Alerts still use this profile. Move or delete them first.");
    if (err.code === "plan_limit") return setError("You have 3 profiles, the Pro maximum.");
    setError(err.message);
  }

  async function create(e: FormEvent) {
    e.preventDefault();
    setError(null);
    try {
      const made = await api<{ profile_id: string }>("/profiles", {
        method: "POST",
        body: { name: newName.trim(), base_preset: newBase, settings: {} },
      });
      setNewName("");
      await loadList();
      setSelected(made.profile_id);
      setNote("Profile created as version 1.");
    } catch (err) {
      fail(err);
    }
  }

  async function save() {
    if (!detail) return;
    setError(null);
    const latest = detail.versions[0];
    const changes = Object.fromEntries(
      KEYS.filter((k) => draft[k] !== latest.settings[k]).map((k) => [k, draft[k]]),
    );
    try {
      const made = await api<ProfileVersion & { linked_alerts: number }>(
        `/profiles/${detail.id}/versions`,
        { method: "POST", body: { settings: changes } },
      );
      await Promise.all([loadDetail(detail.id), loadList()]);
      setNote(`Saved as version ${made.version}.`);
      if (made.linked_alerts > 0)
        setMove({
          profileId: detail.id,
          from: latest.version,
          to: made.version,
          count: made.linked_alerts,
        });
    } catch (err) {
      fail(err);
    }
  }

  async function moveAlerts(ask: MoveAsk) {
    try {
      const r = await api<{ moved: number }>(
        `/profiles/${ask.profileId}/versions/${ask.to}/move-alerts`,
        { method: "POST", body: { from_version: ask.from } },
      );
      setNote(`Moved ${r.moved} ${r.moved === 1 ? "alert" : "alerts"} to version ${ask.to}.`);
      await loadDetail(ask.profileId);
    } catch (err) {
      fail(err);
    } finally {
      setMove(null);
    }
  }

  async function remove() {
    if (!detail) return;
    setError(null);
    try {
      await api(`/profiles/${detail.id}`, { method: "DELETE" });
      setSelected(null);
      setNote(`Deleted “${detail.name}”.`);
      await loadList();
    } catch (err) {
      fail(err);
    }
  }

  const latest = detail?.versions[0];
  const dirty = latest ? !same(draft, latest.settings) : false;
  const shown = KEYS.filter((k) => mode === "advanced" || presets?.schema[k]?.mode === "basic");

  return (
    <div className="settings-page">
      <div className="page-head">
        <h1>Chart settings</h1>
        <span className="muted">Rule version {presets?.rule_version ?? "…"}</span>
      </div>
      <p className="hint">
        The scanner, scores and setup alerts always use the official settings. Presets and profiles
        change only what your charts and watchlists draw.
      </p>

      <section className="table-card" aria-labelledby="presets-h">
        <h2 id="presets-h">Presets</h2>
        <div className="preset-grid">
          {presets?.presets.map((p) => (
            <div key={p.code} className="preset-card" data-testid={`preset-${p.code}`}>
              <strong>{p.name}</strong>
              <dl>
                {(["internal_pivot", "external_pivot", "displacement"] as const).map((k) => (
                  <div key={k}>
                    <dt>{LABELS[k].label}</dt>
                    <dd>{valueLabel(k, p.settings[k])}</dd>
                  </div>
                ))}
              </dl>
            </div>
          ))}
        </div>
      </section>

      {!pro ? (
        <ProLock label="Custom settings profiles are on Pro">
          Save up to 3 profiles with your own swing strengths, zone ages and more, and use them on
          charts, watchlists and zone alerts.
        </ProLock>
      ) : (
        <div className="profiles">
          <aside className="profiles__side" aria-label="Profiles">
            <h2>
              Profiles{" "}
              <span className="muted">
                {list?.limits.used ?? 0} of {list?.limits.max_profiles ?? 3}
              </span>
            </h2>
            <ul className="profiles__list">
              {list?.items.map((p) => (
                <li key={p.id}>
                  <button
                    type="button"
                    className="chip"
                    aria-current={p.id === selected ? "page" : undefined}
                    onClick={() => {
                      setNote(null);
                      setError(null);
                      setSelected(p.id);
                    }}
                  >
                    {p.name} <span className="muted">v{p.latest_version.version}</span>
                  </button>
                </li>
              ))}
            </ul>
            {(list?.limits.used ?? 0) < (list?.limits.max_profiles ?? 3) && (
              <form className="profiles__new" onSubmit={create}>
                <label className="field" htmlFor="new-profile-name">
                  New profile name
                  <input
                    id="new-profile-name"
                    name="profile_name"
                    value={newName}
                    maxLength={60}
                    required
                    onChange={(e) => setNewName(e.target.value)}
                  />
                </label>
                <label className="field">
                  Start from
                  <select
                    name="base_preset"
                    value={newBase}
                    onChange={(e) => setNewBase(e.target.value)}
                  >
                    {presets?.presets.map((p) => (
                      <option key={p.code} value={p.code}>
                        {p.name}
                      </option>
                    ))}
                  </select>
                </label>
                <button type="submit" className="button button--secondary">
                  Create profile
                </button>
              </form>
            )}
          </aside>

          <section className="profile-editor" aria-label="Profile editor">
            {note && (
              <p className="banner banner--info" role="status" data-testid="settings-note">
                {note}
              </p>
            )}
            {error && (
              <p className="banner banner--error" role="alert">
                {error}
              </p>
            )}
            {!detail || !latest || !presets ? (
              <p className="muted">
                {list && list.items.length === 0
                  ? "No profiles yet. Create one from a preset."
                  : "Loading…"}
              </p>
            ) : (
              <>
                <div className="editor-head">
                  <h2>{detail.name}</h2>
                  <span className="badge badge--custom">Custom settings</span>
                  <span className="muted">
                    version {latest.version}
                    {latest.linked_alerts
                      ? ` · ${latest.linked_alerts} linked ${latest.linked_alerts === 1 ? "alert" : "alerts"}`
                      : ""}
                  </span>
                  <span className="ws-grow" />
                  <div className="segmented" role="group" aria-label="Editor mode">
                    {(["basic", "advanced"] as const).map((m) => (
                      <button
                        key={m}
                        type="button"
                        className={mode === m ? "tab tab--on" : "tab"}
                        aria-pressed={mode === m}
                        data-testid={`mode-${m}`}
                        onClick={() => setMode(m)}
                      >
                        {m === "basic" ? "Basic" : "Advanced"}
                      </button>
                    ))}
                  </div>
                </div>
                <div className="settings-grid">
                  {shown.map((k) => (
                    <label key={k} className="field">
                      {LABELS[k].label}
                      <select
                        name={k}
                        value={JSON.stringify(draft[k] ?? null)}
                        onChange={(e) =>
                          setDraft((d) => ({
                            ...d,
                            [k]: JSON.parse(e.target.value) as SettingValue,
                          }))
                        }
                      >
                        {presets.schema[k].allowed.map((v) => (
                          <option key={JSON.stringify(v)} value={JSON.stringify(v)}>
                            {valueLabel(k, v)}
                          </option>
                        ))}
                      </select>
                      <span className="hint">
                        {LABELS[k].hint}
                        {presets.schema[k].mode === "advanced" ? " · Advanced" : ""}
                      </span>
                    </label>
                  ))}
                </div>
                <p className="hint">
                  Only listed values can be chosen. Score weights are fixed by TradeLens and cannot
                  be changed. Saving makes a new version; old versions never change.
                </p>
                <div className="row-actions">
                  <button
                    type="button"
                    className="button"
                    disabled={!dirty}
                    onClick={() => void save()}
                  >
                    Save as version {latest.version + 1}
                  </button>
                  <button
                    type="button"
                    className="button button--secondary"
                    disabled={same(draft, official)}
                    onClick={() => setDraft({ ...official })}
                  >
                    Reset to official
                  </button>
                  <button
                    type="button"
                    className="button button--ghost-danger"
                    onClick={() => setConfirmDelete(true)}
                  >
                    Delete profile
                  </button>
                </div>
                <p className="muted">
                  History:{" "}
                  {detail.versions
                    .map((v) => `v${v.version} ${formatTime(v.created_at, me.user.timezone)}`)
                    .join(" · ")}
                </p>
              </>
            )}
          </section>
        </div>
      )}

      {move && (
        <div className="dialog-backdrop">
          <div className="dialog" role="dialog" aria-modal="true" aria-labelledby="move-h">
            <h2 id="move-h">Move linked alerts to version {move.to}?</h2>
            <p className="muted">
              {move.count} {move.count === 1 ? "alert uses" : "alerts use"} version {move.from}.
              They keep version {move.from} unless you move them.
            </p>
            <div className="dialog__actions">
              <button
                type="button"
                className="button button--secondary"
                onClick={() => setMove(null)}
              >
                Keep on version {move.from}
              </button>
              <button type="button" className="button" onClick={() => void moveAlerts(move)}>
                Move {move.count} {move.count === 1 ? "alert" : "alerts"}
              </button>
            </div>
          </div>
        </div>
      )}
      <ConfirmDialog
        open={confirmDelete}
        title={`Delete “${detail?.name ?? "this profile"}”?`}
        confirmLabel="Delete profile"
        danger
        onConfirm={() => {
          setConfirmDelete(false);
          void remove();
        }}
        onCancel={() => setConfirmDelete(false)}
      >
        All its versions are removed. Charts and watchlists using it go back to the official
        settings. This cannot be undone.
      </ConfirmDialog>
    </div>
  );
}
