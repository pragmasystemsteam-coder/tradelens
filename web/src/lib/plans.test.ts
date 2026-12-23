// Landing prices say "coming soon" for currencies without online payment (report issue 8).
import assert from "node:assert/strict";
import { describe, it } from "node:test";

import { loadPublicPlans } from "./plans.ts";

describe("loadPublicPlans", () => {
  it("lists the currencies that can be paid online (a Razorpay plan exists)", () => {
    const plans = loadPublicPlans();
    assert.ok(plans.payableCurrencies.includes("INR"));
    assert.ok(!plans.payableCurrencies.includes("USD"));
  });
});
