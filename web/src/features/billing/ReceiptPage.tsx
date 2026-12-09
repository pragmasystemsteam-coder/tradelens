"use client";

import Link from "next/link";
import { useEffect, useState } from "react";

import { useMe } from "@/components/layout/AppShell";
import { api, ApiError } from "@/lib/api";

import {
  formatDate,
  formatMoney,
  type Payment,
  PAYMENT_STATUS,
  type RefundRequest,
  REFUND_STATUS,
} from "./model";

type Receipt = Payment & {
  billed_to: { name: string; email: string };
  refunds: RefundRequest[];
};

// /account/payments/{id} (FR-SUB-06): receipt data with the Razorpay reference.
export function ReceiptPage({ id }: { id: string }) {
  const me = useMe();
  const [receipt, setReceipt] = useState<Receipt | null>(null);
  const [missing, setMissing] = useState(false);

  useEffect(() => {
    api<Receipt>(`/billing/payments/${encodeURIComponent(id)}`)
      .then(setReceipt)
      .catch((err) => setMissing(err instanceof ApiError && err.status === 404));
  }, [id]);

  if (missing)
    return (
      <div className="account-page">
        <h1>Receipt not found</h1>
        <Link href="/account/subscription">Back to subscription</Link>
      </div>
    );
  if (!receipt) return <div className="loading">Loading…</div>;
  const tz = me.user.timezone;
  return (
    <div className="account-page">
      <Link href="/account/subscription">← Subscription</Link>
      <article className="receipt" aria-labelledby="receipt-title" data-testid="receipt">
        <h1 id="receipt-title">Receipt</h1>
        <dl>
          <dt>Billed to</dt>
          <dd>
            {receipt.billed_to.name && <>{receipt.billed_to.name}, </>}
            {receipt.billed_to.email}
          </dd>
          <dt>Plan</dt>
          <dd>{receipt.plan_name ?? receipt.plan_code}</dd>
          <dt>Amount</dt>
          <dd>{formatMoney(receipt.amount_minor, receipt.currency)}</dd>
          {receipt.refunded_minor > 0 && (
            <>
              <dt>Refunded</dt>
              <dd>{formatMoney(receipt.refunded_minor, receipt.currency)}</dd>
            </>
          )}
          <dt>Date</dt>
          <dd>{formatDate(receipt.paid_at, tz)}</dd>
          <dt>Status</dt>
          <dd>{PAYMENT_STATUS[receipt.status]}</dd>
          <dt>Razorpay reference</dt>
          <dd>
            <code>{receipt.razorpay_payment_id}</code>
          </dd>
        </dl>
        {receipt.refunds.length > 0 && (
          <>
            <h2>Refund history</h2>
            <ul className="refund-list">
              {receipt.refunds.map((r) => (
                <li key={r.id}>
                  {formatDate(r.created_at, tz)}: {REFUND_STATUS[r.status]}
                  {r.decision_reason && <span className="muted"> · {r.decision_reason}</span>}
                </li>
              ))}
            </ul>
          </>
        )}
        <p className="hint">Sold by TradeLens. Paid through Razorpay.</p>
      </article>
    </div>
  );
}
