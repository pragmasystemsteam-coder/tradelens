"use client";

import Link from "next/link";
import { type FormEvent, use, useCallback, useEffect, useState } from "react";

import { useStaff } from "@/components/Shell";
import { api, explain } from "@/lib/api";
import { money, utc } from "@/lib/format";

type Sub = {
  id: string;
  plan_code: string;
  source: string;
  status: string;
  currency: string | null;
  trial_ends_at: string | null;
  current_period_end: string | null;
  cancel_at_period_end: boolean;
  razorpay_subscription_id: string | null;
  created_at: string;
};
type Payment = {
  id: string;
  plan_name: string | null;
  amount_minor: number;
  refunded_minor: number;
  currency: string;
  status: string;
  paid_at: string;
  razorpay_payment_id: string;
  refund: { within_policy: boolean; can_request: boolean };
};
type Refund = {
  id: string;
  status: string;
  amount_minor: number;
  currency: string | null;
  created_at: string;
  reason: string;
};
type Detail = {
  customer: {
    id: string;
    email: string;
    name: string;
    billing_country: string | null;
    created_at: string;
  };
  plan: { code: string; name: string };
  subscriptions: Sub[];
  payments: Payment[];
  refunds: Refund[];
  /** Staff actions on this customer from the audit log; null for Support (Admin only). */
  activity: Activity[] | null;
};
type Activity = { id: number; actor: string; action: string; reason: string | null; at: string };
type Plan = { code: string; name: string; active: boolean };

// Customer detail (Detailed Design 5.3, FR-ADM-03/04): plan, trial, status, currency, payments,
// refund history; Admin changes the plan with a required reason.
export default function CustomerPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = use(params);
  const staff = useStaff();
  const [detail, setDetail] = useState<Detail | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [changing, setChanging] = useState(false);

  const load = useCallback(async () => {
    try {
      setDetail(await api<Detail>(`/customers/${encodeURIComponent(id)}`));
    } catch (err) {
      setError(explain(err));
    }
  }, [id]);

  useEffect(() => {
    void load();
  }, [load]);

  if (error && !detail) return <p className="banner banner--error">{error}</p>;
  if (!detail) return <div className="loading">Loading…</div>;
  const live = detail.subscriptions.find((s) =>
    ["active", "grace", "trialing", "cancelled"].includes(s.status),
  );
  const trial = detail.subscriptions.find((s) => s.source === "trial");

  return (
    <>
      <Link href="/customers">← Customers</Link>
      <section className="card" aria-labelledby="customer-email">
        <div className="card__head">
          <div>
            <h1 id="customer-email" style={{ fontSize: "1.3rem" }}>
              {detail.customer.email}
            </h1>
            <span className="muted">
              Joined {utc(detail.customer.created_at)} · country{" "}
              {detail.customer.billing_country ?? "—"} · currency {live?.currency ?? "—"}
            </span>
          </div>
          {staff.role === "admin" ? (
            <button type="button" className="button button--pro" onClick={() => setChanging(true)}>
              Change plan
            </button>
          ) : (
            <span className="hint">Only an Admin can change plans.</span>
          )}
        </div>
        <div className="tiles">
          <div className="tile">
            <span>Plan</span>
            <strong data-testid="customer-plan">{detail.plan.name}</strong>
          </div>
          <div className="tile">
            <span>Status</span>
            <strong>{live ? `${live.status} · ${live.source}` : "Free"}</strong>
          </div>
          <div className="tile">
            <span>Period ends (UTC)</span>
            <strong>{utc(live?.current_period_end)}</strong>
          </div>
          <div className="tile">
            <span>Trial</span>
            <strong>{trial ? `${trial.status}, ends ${utc(trial.trial_ends_at)}` : "None"}</strong>
          </div>
        </div>
      </section>
      <section className="card table-wrap" aria-labelledby="payments-h">
        <h2 id="payments-h">Payments</h2>
        {detail.payments.length === 0 ? (
          <p className="muted">No payments.</p>
        ) : (
          <table>
            <thead>
              <tr>
                <th scope="col">Paid (UTC)</th>
                <th scope="col">Plan</th>
                <th scope="col">Amount</th>
                <th scope="col">Refunded</th>
                <th scope="col">Status</th>
                <th scope="col">Razorpay</th>
                <th scope="col">Policy</th>
              </tr>
            </thead>
            <tbody>
              {detail.payments.map((p) => (
                <tr key={p.id}>
                  <td>{utc(p.paid_at)}</td>
                  <td>{p.plan_name ?? "—"}</td>
                  <td>{money(p.amount_minor, p.currency)}</td>
                  <td>{money(p.refunded_minor, p.currency)}</td>
                  <td>{p.status}</td>
                  <td>
                    <code>{p.razorpay_payment_id}</code>
                  </td>
                  <td className={p.refund.within_policy ? "policy-in" : "policy-out"}>
                    {p.refund.within_policy ? "Within 7 days" : "Outside policy"}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </section>
      <section className="card table-wrap" aria-labelledby="refunds-h">
        <h2 id="refunds-h">Refund history</h2>
        {detail.refunds.length === 0 ? (
          <p className="muted">No refund requests.</p>
        ) : (
          <table>
            <thead>
              <tr>
                <th scope="col">Requested (UTC)</th>
                <th scope="col">Amount</th>
                <th scope="col">Status</th>
                <th scope="col">Reason</th>
              </tr>
            </thead>
            <tbody>
              {detail.refunds.map((r) => (
                <tr key={r.id}>
                  <td>
                    <Link href={`/refunds?id=${r.id}`}>{utc(r.created_at)}</Link>
                  </td>
                  <td>{money(r.amount_minor, r.currency)}</td>
                  <td>{r.status}</td>
                  <td>{r.reason}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </section>
      <section className="card table-wrap" aria-labelledby="subs-h">
        <h2 id="subs-h">Subscriptions</h2>
        <table>
          <thead>
            <tr>
              <th scope="col">Created (UTC)</th>
              <th scope="col">Plan</th>
              <th scope="col">Source</th>
              <th scope="col">Status</th>
              <th scope="col">Period end</th>
            </tr>
          </thead>
          <tbody>
            {detail.subscriptions.map((s) => (
              <tr key={s.id}>
                <td>{utc(s.created_at)}</td>
                <td>{s.plan_code}</td>
                <td>{s.source}</td>
                <td>{s.status}</td>
                <td>{utc(s.current_period_end)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </section>
      <section className="card table-wrap" aria-labelledby="activity-h">
        <h2 id="activity-h">Activity</h2>
        {detail.activity === null ? (
          <p className="muted">Staff activity is shown to Admins.</p>
        ) : detail.activity.length === 0 ? (
          <p className="muted">No staff actions on this customer yet.</p>
        ) : (
          <table data-testid="customer-activity">
            <thead>
              <tr>
                <th scope="col">When (UTC)</th>
                <th scope="col">Staff</th>
                <th scope="col">Action</th>
                <th scope="col">Reason</th>
              </tr>
            </thead>
            <tbody>
              {detail.activity.map((a) => (
                <tr key={a.id}>
                  <td>{utc(a.at)}</td>
                  <td>{a.actor}</td>
                  <td>{a.action}</td>
                  <td>{a.reason || "—"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </section>
      {changing && (
        <PlanDialog
          customerId={detail.customer.id}
          paysOnline={
            !!live?.razorpay_subscription_id &&
            ["active", "grace", "cancelled"].includes(live.status)
          }
          onClose={() => setChanging(false)}
          onDone={async () => {
            setChanging(false);
            await load();
          }}
        />
      )}
    </>
  );
}

function PlanDialog({
  customerId,
  paysOnline,
  onClose,
  onDone,
}: {
  customerId: string;
  paysOnline: boolean;
  onClose: () => void;
  onDone: () => Promise<void>;
}) {
  const [plans, setPlans] = useState<Plan[]>([]);
  const [plan, setPlan] = useState("");
  const [reason, setReason] = useState("");
  const [cancelRzp, setCancelRzp] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    api<{ items: Plan[] }>("/plans").then((r) => {
      const active = r.items.filter((p) => p.active);
      setPlans(active);
      setPlan(active[0]?.code ?? "");
    });
  }, []);

  async function submit(e: FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await api(`/customers/${customerId}/plan`, {
        method: "POST",
        idempotent: true,
        body: { plan_code: plan, reason: reason.trim(), cancel_razorpay: cancelRzp },
      });
      await onDone();
    } catch (err) {
      setError(explain(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="backdrop">
      <form
        className="dialog"
        role="dialog"
        aria-modal="true"
        aria-labelledby="plan-title"
        onSubmit={submit}
      >
        <h2 id="plan-title">Change plan</h2>
        <label>
          New plan
          <select name="plan_code" value={plan} onChange={(e) => setPlan(e.target.value)}>
            {plans.map((p) => (
              <option key={p.code} value={p.code}>
                {p.name}
              </option>
            ))}
          </select>
        </label>
        <label>
          Reason (required, written to the activity log)
          <input
            name="reason"
            required
            minLength={3}
            maxLength={500}
            value={reason}
            onChange={(e) => setReason(e.target.value)}
          />
        </label>
        {paysOnline && (
          <label className="check">
            <input
              type="checkbox"
              checked={cancelRzp}
              onChange={(e) => setCancelRzp(e.target.checked)}
            />
            Cancel the Razorpay subscription now (required while one is live; no refund)
          </label>
        )}
        {error && (
          <p className="error" role="alert">
            {error}
          </p>
        )}
        <div className="actions">
          <button type="button" className="button button--secondary" onClick={onClose}>
            Cancel
          </button>
          <button
            type="submit"
            className="button button--pro"
            disabled={busy || reason.trim().length < 3 || (paysOnline && !cancelRzp)}
          >
            Change plan
          </button>
        </div>
      </form>
    </div>
  );
}
