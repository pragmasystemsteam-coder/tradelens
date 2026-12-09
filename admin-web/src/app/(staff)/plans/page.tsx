"use client";

import { useEffect, useState } from "react";

import { api, explain } from "@/lib/api";
import { money } from "@/lib/format";

type Price = {
  currency: string;
  amount_minor: number;
  interval: string;
  checkout_available: boolean;
};
type Plan = {
  code: string;
  name: string;
  is_paid: boolean;
  is_default: boolean;
  active: boolean;
  prices: Price[];
  founder: { cap: number; used: number } | null;
};

// Plans and offer (Detailed Design 5.3; design board "AdminPlans"): read-only prices per
// currency, whether checkout is live, and founder slots used.
export default function PlansPage() {
  const [plans, setPlans] = useState<Plan[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    api<{ items: Plan[] }>("/plans")
      .then((r) => setPlans(r.items))
      .catch((err) => setError(explain(err)));
  }, []);

  const founder = plans?.find((p) => p.founder);

  return (
    <>
      <div className="card__head">
        <h1>Plans and offer</h1>
        <span className="muted">
          Read-only. Prices change through config/plans.json and a redeploy.
        </span>
      </div>
      {error && <p className="banner banner--error">{error}</p>}
      {plans && (
        <div className="tiles" data-testid="plans">
          {plans.map((p) => (
            <div key={p.code} className="card plan-card">
              <h2>{p.name}</h2>
              {p.prices.length === 0 ? (
                <span>Free{p.is_default ? " · default plan" : ""}</span>
              ) : (
                p.prices.map((pr) => (
                  <span key={pr.currency}>
                    {money(pr.amount_minor, pr.currency)} / {pr.interval}
                    {pr.checkout_available ? (
                      <span className="policy-in"> · checkout live</span>
                    ) : (
                      <span className="muted"> · coming soon (no Razorpay plan ID)</span>
                    )}
                  </span>
                ))
              )}
              {!p.active && <span className="policy-out">Not offered</span>}
            </div>
          ))}
        </div>
      )}
      {founder?.founder && (
        <section className="card" aria-labelledby="founder-h">
          <div className="card__head">
            <h2 id="founder-h">Founder offer</h2>
            <span data-testid="founder-slots">
              {founder.founder.used} of {founder.founder.cap} slots used
            </span>
            <span className="muted">
              {Math.max(0, founder.founder.cap - founder.founder.used)} left
            </span>
          </div>
          <meter
            className="slots"
            min={0}
            max={founder.founder.cap}
            value={founder.founder.used}
            aria-label="Founder slots used"
          />
          <span className="hint">
            When all {founder.founder.cap} are used, the Upgrade page shows “Founder offer sold
            out”. A payment that lands after sell-out is refunded automatically.
          </span>
        </section>
      )}
    </>
  );
}
