"use client";

import Link from "next/link";
import { useCallback, useEffect, useRef, useState } from "react";

import { useMe, useRefreshMe } from "@/components/layout/AppShell";
import { CheckIcon } from "@/components/ui/Icons";
import { api, ApiError } from "@/lib/api";
import { openCheckout } from "@/lib/razorpay";
import { openStream } from "@/lib/sse";

import { cardsFor, formatMoney, type Interval, perMonth, type PlanItem } from "./model";

const COUNTRIES: { code: string; name: string }[] = [
  { code: "IN", name: "India (INR)" },
  { code: "US", name: "United States (USD)" },
  { code: "GB", name: "United Kingdom (USD)" },
  { code: "AE", name: "United Arab Emirates (USD)" },
  { code: "SG", name: "Singapore (USD)" },
  { code: "AU", name: "Australia (USD)" },
  { code: "CA", name: "Canada (USD)" },
];
const POLL_AFTER_MS = 60_000;
const POLL_EVERY_MS = 5_000;

type Plans = { currency: string; items: PlanItem[] };
type Checkout = {
  razorpay_subscription_id: string;
  key_id: string;
  plan_name: string;
  amount_minor: number;
  currency: string;
};
type Phase = "choose" | "opening" | "processing" | "done";

// /upgrade (Detailed Design 5.2): billing period, billing country, Pro price in INR or USD,
// the founder card with slots left, Razorpay Checkout. After paying it shows "Processing
// payment" until the webhook's plan.changed arrives over SSE; after 60 s it polls /me.
export function UpgradePage() {
  const me = useMe();
  const refreshMe = useRefreshMe();
  const isPro = me.subscription?.status !== "trialing" && me.entitlements.mtf_detail === "full";
  const [period, setPeriod] = useState<Interval>("year");
  const [country, setCountry] = useState(me.user.billing_country ?? "IN");
  const [plans, setPlans] = useState<Plans | null>(null);
  const [phase, setPhase] = useState<Phase>("choose");
  const [error, setError] = useState<string | null>(null);
  const startPlan = useRef(me.plan.code);

  useEffect(() => {
    let live = true;
    api<Plans>("/plans", { query: { country } })
      .then((p) => live && setPlans(p))
      .catch(() => live && setError("Prices could not load. Try again shortly."));
    return () => {
      live = false;
    };
  }, [country]);

  const settle = useCallback(async () => {
    await refreshMe();
  }, [refreshMe]);

  useEffect(() => {
    if (phase !== "processing") return;
    const close = openStream([], {
      onEvent: (event) => {
        if (event === "plan.changed") void settle();
      },
      onReconnect: () => void settle(),
      // The webhook can beat the stream: check once as soon as it is connected.
      onStateChange: (connected) => {
        if (connected) void settle();
      },
    });
    let timer: ReturnType<typeof setInterval> | null = null;
    const start = setTimeout(() => {
      timer = setInterval(() => void settle(), POLL_EVERY_MS);
    }, POLL_AFTER_MS);
    return () => {
      close();
      clearTimeout(start);
      if (timer) clearInterval(timer);
    };
  }, [phase, settle]);

  useEffect(() => {
    if (phase === "processing" && me.plan.code !== startPlan.current) setPhase("done");
  }, [phase, me.plan.code]);

  async function buy(item: PlanItem) {
    setError(null);
    setPhase("opening");
    try {
      const made = await api<Checkout>("/billing/checkout", {
        method: "POST",
        body: { plan_code: item.code, billing_country: country },
        headers: { "Idempotency-Key": crypto.randomUUID() },
      });
      const result = await openCheckout({
        key: made.key_id,
        subscription_id: made.razorpay_subscription_id,
        name: "TradeLens",
        description: made.plan_name,
        prefill: { email: me.user.email, name: me.user.name || undefined },
        theme: { color: "#7cb0ff" },
      });
      if (result === "paid") setPhase("processing");
      else {
        setPhase("choose");
        if (result === "failed") setError("The payment did not go through. Nothing was charged.");
      }
    } catch (err) {
      setPhase("choose");
      if (err instanceof ApiError && err.code === "offer_full")
        setError("Founder offer sold out. Pro annual is still available at the normal price.");
      else if (err instanceof ApiError && err.code === "offer_used")
        setError("The founder offer can be used once per customer.");
      else if (err instanceof ApiError && err.code === "already_subscribed")
        setError("You already have a paid plan. Change it from your subscription page.");
      else if (err instanceof ApiError && err.code === "checkout_unavailable")
        setError(err.message);
      else setError("Checkout could not start. Nothing was charged; try again shortly.");
    }
  }

  if (phase === "processing")
    return (
      <div className="upgrade-page">
        <div className="upgrade-processing" role="status" data-testid="processing">
          <span className="spinner" aria-hidden="true" />
          <h1>Processing payment…</h1>
          <p className="muted">
            This takes a few seconds. Pro starts as soon as Razorpay confirms the payment.
          </p>
        </div>
      </div>
    );

  if (phase === "done" || isPro)
    return (
      <div className="upgrade-page">
        <div className="upgrade-processing" role="status" data-testid="upgrade-done">
          <CheckIcon />
          <h1>You are on {me.plan.name}</h1>
          <p className="muted">Metals, energy and the full multi-timeframe detail are unlocked.</p>
          <div className="start-card__actions">
            <Link className="button" href="/scanner">
              Open the scanner
            </Link>
            <Link className="button button--secondary" href="/account/subscription">
              Subscription
            </Link>
          </div>
        </div>
      </div>
    );

  const cards = plans ? cardsFor(plans.items, period) : [];
  const usdSoon = plans !== null && cards.length > 0 && cards.every((c) => !c.checkout_available);

  return (
    <div className="upgrade-page">
      <div className="upgrade-head">
        <div>
          <h1>Upgrade to Pro</h1>
          <p className="muted">
            Metals and energy, full multi-timeframe detail, 2,000 candles and custom settings.
          </p>
        </div>
        <div className="upgrade-controls">
          <div className="seg-buttons" role="group" aria-label="Billing period">
            <button
              type="button"
              aria-pressed={period === "month"}
              onClick={() => setPeriod("month")}
            >
              Monthly
            </button>
            <button
              type="button"
              aria-pressed={period === "year"}
              onClick={() => setPeriod("year")}
            >
              Annual
            </button>
          </div>
          <label className="field">
            Billing country
            <select
              name="billing_country"
              value={country}
              onChange={(e) => setCountry(e.target.value)}
            >
              {COUNTRIES.map((c) => (
                <option key={c.code} value={c.code}>
                  {c.name}
                </option>
              ))}
            </select>
          </label>
        </div>
      </div>
      {error && (
        <p className="banner banner--error" role="alert">
          <span>{error}</span>
        </p>
      )}
      {usdSoon && (
        <p className="banner banner--info" data-testid="usd-soon">
          <span>
            Online payment in {plans?.currency} coming soon. Prices are shown for reference.
          </span>
        </p>
      )}
      <div className="upgrade-cards">
        {cards.map((item) => (
          <PlanCard
            key={item.code}
            item={item}
            busy={phase === "opening"}
            onBuy={() => void buy(item)}
          />
        ))}
        {plans && cards.length === 0 && <p className="muted">No plan is on sale in this period.</p>}
      </div>
      <p className="hint">
        Test mode: Razorpay Checkout opens with test keys. Pro starts only when Razorpay confirms
        the payment. Analytics only. TradeLens does not place trades or give investment advice.
      </p>
    </div>
  );
}

function PlanCard({ item, busy, onBuy }: { item: PlanItem; busy: boolean; onBuy: () => void }) {
  const founder = item.offer !== null;
  const soldOut = founder && item.offer!.slots_left <= 0;
  const price = formatMoney(item.amount_minor, item.currency);
  const sub =
    item.interval === "year"
      ? founder && item.renews_into
        ? `first year, then ${formatMoney(item.renews_into.amount_minor, item.currency)} / year`
        : `per year · ${formatMoney(perMonth(item.amount_minor, "year"), item.currency)} / month`
      : "per month";
  return (
    <section
      className={founder ? "plan-card plan-card--founder" : "plan-card"}
      aria-labelledby={`plan-${item.code}`}
      data-testid={founder ? "founder-card" : "plan-card"}
    >
      <div className="plan-card__top">
        <h2 id={`plan-${item.code}`} className="plan-card__name">
          {founder ? "Founder offer · first customers" : item.name}
        </h2>
        {founder && (
          <span className="plan-card__slots">
            {soldOut
              ? "Founder offer sold out"
              : `${item.offer!.slots_left} of ${item.offer!.cap} left`}
          </span>
        )}
      </div>
      <div className="plan-card__price">
        <strong>{price}</strong> <span className="muted">{sub}</span>
      </div>
      <ul className="plan-card__list">
        {founder && <li>Slot held for 30 minutes while you pay</li>}
        {item.highlights.map((h) => (
          <li key={h}>{h}</li>
        ))}
      </ul>
      {item.checkout_available ? (
        <button
          type="button"
          className={founder ? "button button--pro" : "button"}
          disabled={busy}
          onClick={onBuy}
        >
          {founder ? "Claim a founder slot" : `Pay ${price} with Razorpay`}
        </button>
      ) : (
        <button type="button" className="button button--secondary" disabled>
          {soldOut ? "Founder offer sold out" : `Online payment in ${item.currency} coming soon`}
        </button>
      )}
    </section>
  );
}
