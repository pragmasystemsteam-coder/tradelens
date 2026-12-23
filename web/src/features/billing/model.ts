// Pure logic of the billing screens (Detailed Design 5.2 Upgrade and Account): no React, so
// it runs under Node's test runner. Plan codes are never compared with literals (FR-SUB-01):
// the founder card is the plan with an `offer`, monthly/annual come from `interval`.

export type Interval = "month" | "year";

export interface PlanItem {
  code: string;
  name: string;
  interval: Interval | null;
  amount_minor: number;
  currency: string;
  highlights: string[];
  offer: { code: string; cap: number; slots_left: number } | null;
  renews_into: { code: string; amount_minor: number } | null;
  checkout_available: boolean;
}

export interface Subscription {
  id: string;
  status: string;
  source: string;
  plan_code: string;
  plan_name: string | null;
  currency: string | null;
  interval: Interval | null;
  amount_minor: number | null;
  is_founder: boolean;
  trial_ends_at: string | null;
  current_period_end: string | null;
  cancel_at_period_end: boolean;
  grace_until: string | null;
  pending_plan_code: string | null;
  pending_plan_name: string | null;
  pending_effective_at: string | null;
  grants_access: boolean;
}

export interface SubscriptionView {
  plan: { code: string; name: string };
  subscription: Subscription | null;
  checkout_open: boolean;
}

export interface Payment {
  id: string;
  plan_code: string | null;
  plan_name: string | null;
  amount_minor: number;
  refunded_minor: number;
  currency: string;
  status: "captured" | "failed" | "refunded" | "partially_refunded";
  razorpay_payment_id: string;
  paid_at: string;
  is_first_payment: boolean;
  refund: { within_policy: boolean; can_request: boolean; status: string | null };
}

export interface RefundRequest {
  id: string;
  payment_id: string;
  status: "requested" | "approved" | "rejected" | "completed" | "failed";
  amount_minor: number;
  currency: string | null;
  reason: string;
  within_policy: boolean;
  decision_reason: string | null;
  access_outcome: string | null;
  created_at: string;
  decided_at: string | null;
  completed_at: string | null;
}

export function formatMoney(minor: number, currency: string): string {
  return new Intl.NumberFormat(currency === "INR" ? "en-IN" : "en-US", {
    style: "currency",
    currency,
    minimumFractionDigits: minor % 100 ? 2 : 0,
    maximumFractionDigits: 2,
  }).format(minor / 100);
}

/** The monthly equivalent of a price, in minor units (rounded down). */
export function perMonth(minor: number, interval: Interval): number {
  return interval === "year" ? Math.floor(minor / 12) : minor;
}

/** Plan cards for one billing period: the founder offer first, then the regular plans. */
export function cardsFor(items: PlanItem[], interval: Interval): PlanItem[] {
  const paid = items.filter((p) => p.interval === interval && p.amount_minor > 0);
  return [...paid.filter((p) => p.offer), ...paid.filter((p) => !p.offer)];
}

export function formatDate(iso: string, timeZone: string): string {
  return new Intl.DateTimeFormat("en-GB", { dateStyle: "long", timeZone }).format(new Date(iso));
}

/** Day 9 (client report issue 6): a plan set by staff has no Razorpay controls to show. */
export function manualPlanNote(sub: Subscription | null, timeZone: string): string | null {
  if (!sub || sub.source !== "manual") return null;
  const end = sub.current_period_end
    ? `ends ${formatDate(sub.current_period_end, timeZone)}`
    : "no end date";
  return `Plan set by the TradeLens team · ${end}`;
}

const STATUS_LABELS: Record<string, string> = {
  active: "Active",
  grace: "Payment failed",
  cancelled: "Cancelled",
  trialing: "Trial",
};

/** "Pro monthly · Active"; just "Free" without a subscription (was "Free · Free"). */
export function planEyebrow(planName: string, sub: Subscription | null): string {
  if (!sub) return planName;
  return `${planName} · ${STATUS_LABELS[sub.status] ?? "Ended"}`;
}

/** The banner of Account › Subscription (DD 5.2), or null. */
export function bannerFor(sub: Subscription | null, timeZone: string): string | null {
  if (!sub) return null;
  if (sub.status === "grace" && sub.grace_until)
    return `Payment failed. Pro stays until ${formatDate(sub.grace_until, timeZone)}. Update your payment method in the Razorpay email.`;
  if ((sub.status === "cancelled" || sub.cancel_at_period_end) && sub.current_period_end)
    return `Ends ${formatDate(sub.current_period_end, timeZone)}. Your account then moves to Free; your data is kept.`;
  if (sub.pending_plan_name && sub.pending_effective_at)
    return `Changes to ${sub.pending_plan_name} on ${formatDate(sub.pending_effective_at, timeZone)}.`;
  if (sub.status === "trialing" && sub.trial_ends_at)
    return `Pro trial ends ${formatDate(sub.trial_ends_at, timeZone)}. Nothing is charged.`;
  return null;
}

export const PAYMENT_STATUS: Record<Payment["status"], string> = {
  captured: "Paid",
  failed: "Failed",
  refunded: "Refunded",
  partially_refunded: "Partly refunded",
};

export const REFUND_STATUS: Record<RefundRequest["status"], string> = {
  requested: "Refund requested",
  approved: "Refund approved",
  rejected: "Refund declined",
  completed: "Refunded",
  failed: "Refund failed",
};
