"use client";

import Link from "next/link";
import { type FormEvent, useCallback, useEffect, useState } from "react";

import { AccountTabs } from "@/components/layout/AccountTabs";
import { useMe, useRefreshMe } from "@/components/layout/AppShell";
import { api, ApiError } from "@/lib/api";

import {
  bannerFor,
  formatDate,
  formatMoney,
  type Payment,
  PAYMENT_STATUS,
  type RefundRequest,
  REFUND_STATUS,
  type SubscriptionView,
} from "./model";

type PlanList = {
  items: { code: string; name: string; interval: string | null; offer: unknown }[];
};

// /account/subscription (Detailed Design 5.2 Account): plan, status, renewal or trial end,
// switch monthly/annual, cancel at period end, payments with receipts and "Request a refund".
export function SubscriptionPage() {
  const me = useMe();
  const refreshMe = useRefreshMe();
  const tz = me.user.timezone;
  const [view, setView] = useState<SubscriptionView | null>(null);
  const [payments, setPayments] = useState<Payment[]>([]);
  const [refunds, setRefunds] = useState<RefundRequest[]>([]);
  const [plans, setPlans] = useState<PlanList["items"]>([]);
  const [note, setNote] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [refundFor, setRefundFor] = useState<Payment | null>(null);

  const load = useCallback(async () => {
    const [v, p, r] = await Promise.all([
      api<SubscriptionView>("/billing/subscription"),
      api<{ items: Payment[] }>("/billing/payments"),
      api<{ items: RefundRequest[] }>("/billing/refund-requests"),
    ]);
    setView(v);
    setPayments(p.items);
    setRefunds(r.items);
    const cur = v.subscription?.currency;
    if (cur) setPlans((await api<PlanList>("/plans", { query: { currency: cur } })).items);
  }, []);

  useEffect(() => {
    void load().catch(() => setNote("Your subscription could not load. Try again shortly."));
  }, [load]);

  const sub = view?.subscription ?? null;
  const paid =
    sub && sub.source === "razorpay" && (sub.status === "active" || sub.status === "grace");
  const other = paid
    ? plans.find((p) => !p.offer && p.interval && p.interval !== sub.interval)
    : undefined;
  const banner = bannerFor(sub, tz);

  async function act(path: string, body?: unknown) {
    setBusy(true);
    setNote(null);
    try {
      await api(path, {
        method: "POST",
        body,
        headers: body ? { "Idempotency-Key": crypto.randomUUID() } : undefined,
      });
      await Promise.all([load(), refreshMe()]);
    } catch (err) {
      setNote(
        err instanceof ApiError && err.code === "provider_error"
          ? "Razorpay could not complete this. Nothing was changed; try again shortly."
          : err instanceof ApiError
            ? err.message
            : "Something went wrong. Try again shortly.",
      );
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="account-page account-page--wide">
      <AccountTabs current="subscription" />
      <h1>Subscription</h1>
      {banner && (
        <p
          className={sub?.status === "grace" ? "banner banner--warn" : "banner banner--info"}
          data-testid="subscription-banner"
        >
          <span>{banner}</span>
        </p>
      )}
      {note && (
        <p className="banner banner--error" role="alert">
          <span>{note}</span>
        </p>
      )}
      <section className="sub-card" aria-labelledby="sub-plan" data-testid="subscription-card">
        <div className="sub-card__main">
          <span className="sub-card__eyebrow" id="sub-plan">
            {view ? `${view.plan.name} · ${statusLabel(sub?.status)}` : "Loading…"}
          </span>
          {sub?.amount_minor != null && sub.currency && (
            <strong className="sub-card__price">
              {formatMoney(sub.amount_minor, sub.currency)} /{" "}
              {sub.interval === "year" ? "year" : "month"}
            </strong>
          )}
          {sub?.current_period_end && paid && !sub.cancel_at_period_end && (
            <span className="muted">
              Renews on {formatDate(sub.current_period_end, tz)} · paid in {sub.currency}
            </span>
          )}
          {!sub && view && <span className="muted">You are on the free plan.</span>}
        </div>
        <div className="sub-card__actions">
          {paid && other && !sub.cancel_at_period_end && !sub.pending_plan_code && (
            <button
              type="button"
              className="button button--secondary"
              disabled={busy}
              onClick={() => void act("/billing/change-plan", { plan_code: other.code })}
            >
              {other.interval === "year" ? "Switch to annual now" : "Switch to monthly at renewal"}
            </button>
          )}
          {paid && !sub.cancel_at_period_end && (
            <button
              type="button"
              className="button button--ghost-danger"
              disabled={busy}
              onClick={() => {
                if (window.confirm("Cancel at the end of the period? Pro stays until then."))
                  void act("/billing/cancel");
              }}
            >
              Cancel at period end
            </button>
          )}
          {(!sub || !sub.grants_access || sub.status === "trialing") && (
            <Link className="button button--pro" href="/upgrade">
              Upgrade to Pro
            </Link>
          )}
        </div>
      </section>
      <section className="table-card" aria-labelledby="payments-title">
        <h2 id="payments-title">Payments</h2>
        {payments.length === 0 ? (
          <p className="muted">No payments yet.</p>
        ) : (
          <div className="table-wrap">
            <table className="data-table" data-testid="payments">
              <thead>
                <tr>
                  <th scope="col">Date</th>
                  <th scope="col">Plan</th>
                  <th scope="col">Amount</th>
                  <th scope="col">Status</th>
                  <th scope="col">Actions</th>
                </tr>
              </thead>
              <tbody>
                {payments.map((p) => (
                  <tr key={p.id}>
                    <td>{formatDate(p.paid_at, tz)}</td>
                    <td>{p.plan_name ?? "Pro"}</td>
                    <td>{formatMoney(p.amount_minor, p.currency)}</td>
                    <td>
                      {p.refund.status && p.refund.status !== "rejected"
                        ? REFUND_STATUS[p.refund.status as RefundRequest["status"]]
                        : PAYMENT_STATUS[p.status]}
                    </td>
                    <td className="row-actions">
                      <Link href={`/account/payments/${p.id}`}>Receipt</Link>
                      {p.refund.can_request && (
                        <button
                          type="button"
                          className="link-button"
                          onClick={() => setRefundFor(p)}
                        >
                          Request a refund
                        </button>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        {refunds.length > 0 && (
          <ul className="refund-list" aria-label="Refund requests">
            {refunds.map((r) => (
              <li key={r.id}>
                {formatDate(r.created_at, tz)}: {REFUND_STATUS[r.status]},{" "}
                {r.currency ? formatMoney(r.amount_minor, r.currency) : r.amount_minor}
                {r.decision_reason && <span className="muted"> · {r.decision_reason}</span>}
              </li>
            ))}
          </ul>
        )}
        <p className="hint">
          Refunds: your first payment within 7 days is within our policy. Later requests are still
          reviewed.
        </p>
      </section>
      {refundFor && (
        <RefundDialog
          payment={refundFor}
          timeZone={tz}
          onClose={() => setRefundFor(null)}
          onSent={async () => {
            setRefundFor(null);
            setNote(null);
            await load();
          }}
        />
      )}
    </div>
  );
}

function statusLabel(status: string | undefined): string {
  switch (status) {
    case "active":
      return "Active";
    case "grace":
      return "Payment failed";
    case "cancelled":
      return "Cancelled";
    case "trialing":
      return "Trial";
    default:
      return "Free";
  }
}

function RefundDialog({
  payment,
  timeZone,
  onClose,
  onSent,
}: {
  payment: Payment;
  timeZone: string;
  onClose: () => void;
  onSent: () => Promise<void>;
}) {
  const [reason, setReason] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [done, setDone] = useState(false);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [onClose]);

  async function submit(e: FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await api("/billing/refund-requests", {
        method: "POST",
        body: { payment_id: payment.id, reason: reason.trim() },
        headers: { "Idempotency-Key": crypto.randomUUID() },
      });
      setDone(true);
    } catch (err) {
      setError(
        err instanceof ApiError && err.code === "refund_not_eligible"
          ? err.message
          : err instanceof ApiError && err.code === "validation_error"
            ? "Tell us why in 10 to 1,000 characters."
            : "The request could not be sent. Try again shortly.",
      );
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="dialog-backdrop">
      <section className="dialog" role="dialog" aria-modal="true" aria-labelledby="refund-title">
        <h2 id="refund-title">Request a refund</h2>
        {done ? (
          <>
            <p role="status">Request sent. Our team reviews it and emails you the decision.</p>
            <div className="dialog__actions">
              <button type="button" className="button" onClick={() => void onSent()}>
                Done
              </button>
            </div>
          </>
        ) : (
          <form onSubmit={submit} className="login-form">
            <p className="muted">
              {payment.plan_name ?? "Pro"} ·{" "}
              {formatMoney(payment.amount_minor - payment.refunded_minor, payment.currency)} · paid{" "}
              {formatDate(payment.paid_at, timeZone)}.{" "}
              {payment.refund.within_policy
                ? "This is your first payment and within 7 days, so it is within our refund policy."
                : "This is outside our 7-day first-payment policy; we still review every request."}
            </p>
            <label>
              Why do you want a refund?
              <textarea
                name="reason"
                rows={4}
                minLength={10}
                maxLength={1000}
                required
                value={reason}
                onChange={(e) => setReason(e.target.value)}
              />
              <span className="hint">10 to 1,000 characters.</span>
            </label>
            {error && (
              <p className="error" role="alert">
                {error}
              </p>
            )}
            <div className="dialog__actions">
              <button type="button" className="button button--ghost" onClick={onClose}>
                Keep my plan
              </button>
              <button type="submit" className="button" disabled={busy || reason.trim().length < 10}>
                Send request
              </button>
            </div>
          </form>
        )}
      </section>
    </div>
  );
}
