// Unit tests for the billing screens' pure logic (npm run test:unit).
import assert from "node:assert/strict";
import { describe, it } from "node:test";

import { bannerFor, cardsFor, formatMoney, perMonth, type PlanItem } from "./model.ts";

const plan = (over: Partial<PlanItem>): PlanItem => ({
  code: "x",
  name: "X",
  interval: "month",
  amount_minor: 99900,
  currency: "INR",
  highlights: [],
  offer: null,
  renews_into: null,
  checkout_available: true,
  ...over,
});

describe("formatMoney", () => {
  it("formats INR and USD with symbols and drops .00", () => {
    assert.equal(formatMoney(799900, "INR"), "₹7,999");
    assert.equal(formatMoney(1999, "USD"), "$19.99");
  });
});

describe("perMonth", () => {
  it("divides a yearly price by 12", () => {
    assert.equal(perMonth(999900, "year"), 83325);
    assert.equal(perMonth(99900, "month"), 99900);
  });
});

describe("cardsFor", () => {
  const items = [
    plan({ code: "free", amount_minor: 0, interval: null, checkout_available: false }),
    plan({ code: "m", interval: "month" }),
    plan({ code: "y", interval: "year", amount_minor: 999900 }),
    plan({
      code: "f",
      interval: "year",
      amount_minor: 799900,
      offer: { code: "f", cap: 100, slots_left: 3 },
      renews_into: { code: "y", amount_minor: 999900 },
    }),
  ];
  it("monthly shows the monthly plan only", () => {
    const cards = cardsFor(items, "month");
    assert.deepEqual(
      cards.map((c) => c.code),
      ["m"],
    );
  });
  it("annual shows the founder offer first, then the annual plan", () => {
    assert.deepEqual(
      cardsFor(items, "year").map((c) => c.code),
      ["f", "y"],
    );
  });
});

describe("bannerFor", () => {
  const tz = "UTC";
  it("names grace, cancellation, scheduled switch and trial", () => {
    assert.match(
      bannerFor({ status: "grace", grace_until: "2026-12-03T00:00:00Z" } as never, tz) ?? "",
      /Payment failed\. Pro stays until 3 December 2026/,
    );
    assert.match(
      bannerFor(
        {
          status: "active",
          cancel_at_period_end: true,
          current_period_end: "2027-01-01T00:00:00Z",
        } as never,
        tz,
      ) ?? "",
      /^Ends 1 January 2027/,
    );
    assert.match(
      bannerFor(
        {
          status: "active",
          cancel_at_period_end: false,
          pending_plan_name: "Pro monthly",
          pending_effective_at: "2027-11-16T00:00:00Z",
        } as never,
        tz,
      ) ?? "",
      /Changes to Pro monthly on 16 November 2027/,
    );
    assert.match(
      bannerFor({ status: "trialing", trial_ends_at: "2026-12-01T00:00:00Z" } as never, tz) ?? "",
      /Pro trial ends 1 December 2026/,
    );
    assert.equal(bannerFor(null, tz), null);
  });
});
