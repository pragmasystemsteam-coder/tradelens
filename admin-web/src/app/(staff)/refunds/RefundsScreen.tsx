"use client";

import { useRouter, useSearchParams } from "next/navigation";
import { type FormEvent, useCallback, useEffect, useState } from "react";

import { useStaff } from "@/components/Shell";
import { api, explain } from "@/lib/api";
import { money, toMinor, utc } from "@/lib/format";

type Status = "requested" | "approved" | "completed" | "rejected" | "failed";
type Refund = {
  id: string;
  status: Status;
  amount_minor: number;
  currency: string | null;
  reason: string;
  within_policy: boolean;
  decision_reason: string | null;
  access_outcome: string | null;
  created_at: string;
  customer: { id: string; email: string };
  payment: {
    razorpay_payment_id: string;
    amount_minor: number;
    refunded_minor: number;
    paid_at: string;
    is_first_payment: boolean;
    plan_name: string | null;
  };
  requested_by: string | null;
  decided_by: string | null;
  razorpay_refund_id: string | null;
};
const FILTERS: { value: Status | ""; label: string }[] = [
  { value: "requested", label: "Requested" },
  { value: "approved", label: "Approved" },
  { value: "completed", label: "Completed" },
  { value: "rejected", label: "Rejected" },
  { value: "failed", label: "Failed" },
  { value: "", label: "All" },
];

// Refunds (Detailed Design 5.3; FR-ADM-05..08): the queue oldest first with the policy flag;
// Support records requests, Admin approves (full or partial) or rejects with a reason.
export function RefundsScreen() {
  const staff = useStaff();
  const router = useRouter();
  const params = useSearchParams();
  const selected = params.get("id");
  const [status, setStatus] = useState<Status | "">("requested");
  const [items, setItems] = useState<Refund[]>([]);
  const [detail, setDetail] = useState<Refund | null>(null);
  const [recording, setRecording] = useState(false);
  const [note, setNote] = useState<string | null>(null);

  const load = useCallback(async () => {
    const r = await api<{ items: Refund[] }>("/refunds", {
      query: { status: status || undefined },
    });
    setItems(r.items);
  }, [status]);

  useEffect(() => {
    void load().catch((err) => setNote(explain(err)));
  }, [load]);

  useEffect(() => {
    if (!selected) return setDetail(null);
    api<Refund>(`/refunds/${encodeURIComponent(selected)}`)
      .then(setDetail)
      .catch((err) => setNote(explain(err)));
  }, [selected]);

  const select = (id: string) => router.replace(`/refunds?id=${id}`);
  const refresh = async (id?: string) => {
    await load();
    if (id) setDetail(await api<Refund>(`/refunds/${id}`));
  };

  return (
    <>
      <h1>Refunds</h1>
      <div className="chips" role="group" aria-label="Status">
        {FILTERS.map((f) => (
          <button
            key={f.label}
            type="button"
            className="chip"
            aria-pressed={status === f.value}
            onClick={() => setStatus(f.value)}
          >
            {f.label}
          </button>
        ))}
        <button
          type="button"
          className="button button--secondary push"
          onClick={() => setRecording(true)}
        >
          Record a request
        </button>
      </div>
      {note && <p className="banner banner--error">{note}</p>}
      <div className="split">
        <div className="grow card table-wrap">
          {items.length === 0 ? (
            <p className="muted">Nothing in this list.</p>
          ) : (
            <table data-testid="refund-queue">
              <thead>
                <tr>
                  <th scope="col">Requested (UTC)</th>
                  <th scope="col">Customer</th>
                  <th scope="col">Amount</th>
                  <th scope="col">Policy</th>
                  <th scope="col">Status</th>
                  <th scope="col">By</th>
                </tr>
              </thead>
              <tbody>
                {items.map((r) => (
                  <tr
                    key={r.id}
                    className={r.id === selected ? "is-selected clickable" : "clickable"}
                    onClick={() => select(r.id)}
                  >
                    <td>
                      <button type="button" className="link-button" onClick={() => select(r.id)}>
                        {utc(r.created_at)}
                      </button>
                    </td>
                    <td>{r.customer.email}</td>
                    <td>{money(r.amount_minor, r.currency)}</td>
                    <td className={r.within_policy ? "policy-in" : "policy-out"}>
                      {r.within_policy
                        ? "Within 7 days"
                        : r.payment.is_first_payment
                          ? "Outside policy · late"
                          : "Outside policy · renewal"}
                    </td>
                    <td>{r.status}</td>
                    <td>{r.requested_by === r.customer.email ? "customer" : r.requested_by}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </div>
        {detail && (
          <Decision
            key={detail.id}
            refund={detail}
            isAdmin={staff.role === "admin"}
            onChanged={() => refresh(detail.id)}
          />
        )}
      </div>
      {recording && (
        <RecordDialog
          onClose={() => setRecording(false)}
          onDone={async (id) => {
            setRecording(false);
            setStatus("requested");
            await load();
            select(id);
          }}
        />
      )}
    </>
  );
}

function Decision({
  refund,
  isAdmin,
  onChanged,
}: {
  refund: Refund;
  isAdmin: boolean;
  onChanged: () => Promise<void>;
}) {
  const remaining = refund.payment.amount_minor - refund.payment.refunded_minor;
  const [amount, setAmount] = useState((Math.min(refund.amount_minor, remaining) / 100).toFixed(2));
  const [reason, setReason] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [done, setDone] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const open = refund.status === "requested";

  async function decide(kind: "approve" | "reject") {
    setError(null);
    const minor = toMinor(amount);
    if (kind === "approve" && (minor === null || minor > remaining))
      return setError(`Enter an amount between 0.01 and ${money(remaining, refund.currency)}.`);
    if (kind === "reject" && reason.trim().length < 3)
      return setError("A reason is required to reject.");
    setBusy(true);
    try {
      await api(`/refunds/${refund.id}/${kind}`, {
        method: "POST",
        idempotent: true,
        body:
          kind === "approve"
            ? { amount_minor: minor, reason: reason.trim() || null }
            : { reason: reason.trim() },
      });
      setDone(
        kind === "approve"
          ? "Approved. Razorpay is sending the refund."
          : "Rejected. The customer was emailed.",
      );
      await onChanged();
    } catch (err) {
      setError(explain(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <aside className="panel" aria-labelledby="decision-title" data-testid="refund-detail">
      <h2 id="decision-title">Refund request</h2>
      <div className="hint" style={{ fontSize: "0.9rem", display: "grid", gap: 4 }}>
        <span>
          {refund.customer.email} · {refund.payment.plan_name ?? "—"}
        </span>
        <span>
          Payment <code>{refund.payment.razorpay_payment_id}</code> ·{" "}
          {money(refund.payment.amount_minor, refund.currency)} ·{" "}
          {refund.payment.is_first_payment ? "first payment" : "renewal"} · paid{" "}
          {utc(refund.payment.paid_at)}
        </span>
        <span>
          Status <strong data-testid="refund-status">{refund.status}</strong>
          {refund.decided_by && ` · decided by ${refund.decided_by}`}
          {refund.razorpay_refund_id && (
            <>
              {" "}
              · <code>{refund.razorpay_refund_id}</code>
            </>
          )}
        </span>
      </div>
      <p className="quote">“{refund.reason}”</p>
      {refund.decision_reason && <p className="muted">Decision: {refund.decision_reason}</p>}
      {done && (
        <p className="banner banner--ok" role="status">
          {done}
        </p>
      )}
      {open && (
        <>
          <label>
            Amount to refund ({refund.currency})
            <input
              name="amount"
              inputMode="decimal"
              value={amount}
              onChange={(e) => setAmount(e.target.value)}
              disabled={!isAdmin}
            />
          </label>
          <span className="hint">
            Full: Pro ends now. Partial: Pro stays until the period end, then Free.
          </span>
          <label>
            Reason (required to reject)
            <input
              name="decision_reason"
              value={reason}
              onChange={(e) => setReason(e.target.value)}
              placeholder="Optional for approval"
              disabled={!isAdmin}
            />
          </label>
          {error && (
            <p className="error" role="alert">
              {error}
            </p>
          )}
          <div className="actions">
            <button
              type="button"
              className="button button--ok"
              disabled={!isAdmin || busy}
              onClick={() => void decide("approve")}
            >
              Approve refund
            </button>
            <button
              type="button"
              className="button button--danger"
              disabled={!isAdmin || busy}
              onClick={() => void decide("reject")}
            >
              Reject
            </button>
          </div>
          {!isAdmin && <span className="hint">Only an Admin can decide.</span>}
        </>
      )}
    </aside>
  );
}

type Card = { id: string; email: string };
type Payment = {
  id: string;
  amount_minor: number;
  refunded_minor: number;
  currency: string;
  paid_at: string;
  razorpay_payment_id: string;
};

function RecordDialog({
  onClose,
  onDone,
}: {
  onClose: () => void;
  onDone: (id: string) => Promise<void>;
}) {
  const [email, setEmail] = useState("");
  const [customers, setCustomers] = useState<Card[]>([]);
  const [payments, setPayments] = useState<Payment[]>([]);
  const [paymentId, setPaymentId] = useState("");
  const [amount, setAmount] = useState("");
  const [reason, setReason] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function find() {
    setError(null);
    try {
      setCustomers(
        (await api<{ items: Card[] }>("/customers", { query: { email: email.trim() } })).items,
      );
    } catch (err) {
      setError(explain(err));
    }
  }

  async function pick(id: string) {
    const d = await api<{ payments: Payment[] }>(`/customers/${id}`);
    setPayments(d.payments);
    setPaymentId(d.payments[0]?.id ?? "");
  }

  async function submit(e: FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    const minor = amount.trim() ? toMinor(amount) : null;
    if (amount.trim() && minor === null) {
      setBusy(false);
      return setError(
        "Enter the amount as a number, e.g. 400.00, or leave it empty for the full payment.",
      );
    }
    try {
      const made = await api<{ id: string }>("/refunds", {
        method: "POST",
        idempotent: true,
        body: {
          payment_id: paymentId,
          reason: reason.trim(),
          ...(minor ? { amount_minor: minor } : {}),
        },
      });
      await onDone(made.id);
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
        aria-labelledby="record-title"
        onSubmit={submit}
      >
        <h2 id="record-title">Record a refund request</h2>
        <div className="filters">
          <label style={{ flex: 1 }}>
            Customer email
            <input name="customer_email" value={email} onChange={(e) => setEmail(e.target.value)} />
          </label>
          <button
            type="button"
            className="button button--secondary"
            onClick={() => void find()}
            disabled={email.trim().length < 3}
          >
            Find
          </button>
        </div>
        {customers.length > 0 && (
          <label>
            Customer
            <select name="customer" defaultValue="" onChange={(e) => void pick(e.target.value)}>
              <option value="" disabled>
                Choose…
              </option>
              {customers.map((c) => (
                <option key={c.id} value={c.id}>
                  {c.email}
                </option>
              ))}
            </select>
          </label>
        )}
        {payments.length > 0 && (
          <label>
            Payment
            <select name="payment" value={paymentId} onChange={(e) => setPaymentId(e.target.value)}>
              {payments.map((p) => (
                <option key={p.id} value={p.id}>
                  {utc(p.paid_at)} · {money(p.amount_minor - p.refunded_minor, p.currency)} ·{" "}
                  {p.razorpay_payment_id}
                </option>
              ))}
            </select>
          </label>
        )}
        <label>
          Amount (leave empty for the full payment)
          <input
            name="amount"
            inputMode="decimal"
            value={amount}
            onChange={(e) => setAmount(e.target.value)}
          />
        </label>
        <label>
          Reason the customer gave (10 to 1,000 characters)
          <textarea
            name="reason"
            minLength={10}
            maxLength={1000}
            required
            value={reason}
            onChange={(e) => setReason(e.target.value)}
          />
        </label>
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
            className="button"
            disabled={busy || !paymentId || reason.trim().length < 10}
          >
            Record request
          </button>
        </div>
      </form>
    </div>
  );
}
