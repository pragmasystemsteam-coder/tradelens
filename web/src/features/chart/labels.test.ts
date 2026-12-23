// Plain chart labels and fewer overlaps (client report issue 12).
import assert from "node:assert/strict";
import { describe, it } from "node:test";

import { liquidityLabel, placeLabels } from "./labels.ts";

describe("liquidityLabel", () => {
  it("gives every engine kind a plain name", () => {
    const expected: Record<string, string> = {
      swing_high: "Swing high",
      swing_low: "Swing low",
      eqh: "Equal highs",
      eql: "Equal lows",
      pdh: "Prev. day high",
      pdl: "Prev. day low",
      pwh: "Prev. week high",
      pwl: "Prev. week low",
      asian_high: "Asian high",
      asian_low: "Asian low",
      london_high: "London high",
      london_low: "London low",
      ny_high: "New York high",
      ny_low: "New York low",
    };
    for (const [k, v] of Object.entries(expected)) assert.equal(liquidityLabel([k]), v);
  });
  it("joins two kinds at one price and never shows a code", () => {
    assert.equal(liquidityLabel(["pdh", "swing_high"]), "Prev. day high + 1");
    assert.equal(liquidityLabel(["mystery_kind"]), "Mystery kind");
  });
});

describe("placeLabels", () => {
  it("drops a label that would overlap one already placed", () => {
    const kept = placeLabels([
      { x: 10, y: 100, width: 60 },
      { x: 30, y: 104, width: 60 }, // overlaps the first
      { x: 10, y: 130, width: 60 }, // clear of it
      { x: 200, y: 101, width: 40 }, // same height, far to the right
    ]);
    assert.deepEqual(kept, [true, false, true, true]);
  });
});
