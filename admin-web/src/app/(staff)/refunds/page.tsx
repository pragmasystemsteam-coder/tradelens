"use client";

import { Suspense } from "react";

import { RefundsScreen } from "./RefundsScreen";

export default function RefundsPage() {
  return (
    <Suspense fallback={<div className="loading">Loading…</div>}>
      <RefundsScreen />
    </Suspense>
  );
}
