// Score weights as a readable table, not raw JSON (client report issue 16).
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { describe, it } from "node:test";

import { weightRows } from "./weights.ts";

const rule = JSON.parse(
  readFileSync(new URL("../../../config/rules/r1.0.json", import.meta.url), "utf8"),
);

describe("weightRows", () => {
  it("lists every weight of r1.0 with a plain name", () => {
    const rows = weightRows(rule.weights);
    const text = rows.map((r) => `${r.group}|${r.label}|${r.value}`).join("\n");
    assert.match(text, /Combined\|Quality \(Q\) share\|60%/);
    assert.match(text, /Combined\|Context \(C\) share\|40%/);
    assert.match(text, /Combined\|High quality from\|60/);
    assert.match(text, /Quality \(Q\)\|Structure break with displacement\|25 strong, 15 normal/);
    assert.match(text, /Quality \(Q\)\|Room to opposing liquidity\|15 at 2 ATR, 8 at 1 ATR/);
    assert.match(text, /Context \(C\)\|Higher-timeframe trend\|40 both agree, 20 one agrees/);
    assert.match(text, /Context \(C\)\|Lower-timeframe confirmation\|20/);
    assert.match(
      text,
      /Context \(C\)\|No opposing higher-timeframe zone nearby\|10 \(none within 1 ATR\)/,
    );
    assert.ok(!text.includes("_"), text);
  });
});
