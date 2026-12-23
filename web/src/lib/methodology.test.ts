// The Methodology page must state the weights of the active rule set (client report issue 4).
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { describe, it } from "node:test";

import { FACTOR_LABELS, METHODOLOGY } from "./methodology.ts";

const rule = JSON.parse(
  readFileSync(new URL("../../../config/rules/r1.0.json", import.meta.url), "utf8"),
);
const text = (id: string) => METHODOLOGY.find((m) => m.id === id)?.text ?? "";

describe("methodology weights match rules r1.0", () => {
  it("context score", () => {
    const c = rule.weights.c;
    const t = text("context-score");
    assert.match(t, new RegExp(`trend \\(${c.htf_trend[0]} when both agree, ${c.htf_trend[1]}`));
    assert.match(t, new RegExp(`higher-timeframe zone \\(${c.htf_zone}\\)`));
    assert.match(t, new RegExp(`confirmation after the zone is touched \\(${c.ltf_confirm}\\)`));
    assert.match(
      t,
      new RegExp(`no opposing higher-timeframe zone nearby \\(${c.no_conflict.points}\\)`),
    );
  });

  it("quality score", () => {
    const q = rule.weights.q;
    const t = text("quality-score");
    for (const n of [q.break[0], q.sweep, q.fvg, q.ob_fresh, q.room.full, q.spread_session])
      assert.match(t, new RegExp(`\\(${n}`));
  });

  it("every factor has a plain label", () => {
    for (const code of [...Object.keys(rule.weights.q), ...Object.keys(rule.weights.c)])
      assert.ok(FACTOR_LABELS[code] && !FACTOR_LABELS[code].includes("_"), code);
    assert.equal(FACTOR_LABELS.no_conflict, "No opposing higher-timeframe zone nearby");
  });
});
