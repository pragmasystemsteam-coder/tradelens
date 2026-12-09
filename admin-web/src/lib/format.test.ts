import assert from "node:assert/strict";
import { describe, it } from "node:test";

import { money, toMinor, utc } from "./format.ts";

describe("toMinor", () => {
  it("reads rupees and dollars typed by staff", () => {
    assert.equal(toMinor("9,999.00"), 999900);
    assert.equal(toMinor("₹ 400"), 40000);
    assert.equal(toMinor("19.99"), 1999);
  });
  it("refuses zero, negatives and junk", () => {
    for (const bad of ["0", "-5", "abc", "1.234", ""]) assert.equal(toMinor(bad), null);
  });
});

describe("display", () => {
  it("shows UTC times and money", () => {
    assert.equal(utc("2026-11-18T09:12:44Z"), "2026-11-18 09:12");
    assert.equal(money(999900, "INR"), "₹9,999.00");
    assert.equal(money(null, "INR"), "—");
  });
});
