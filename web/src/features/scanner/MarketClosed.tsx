"use client";

import { useEffect, useState } from "react";

import { formatCountdown, isMarketClosed, nextOpenMs } from "@/lib/market";

// GAP-05: at the weekend the scanner says the market is closed, like the chart does.
export function MarketClosed() {
  const [now, setNow] = useState<number | null>(null);
  useEffect(() => {
    setNow(Date.now());
    const t = setInterval(() => setNow(Date.now()), 30_000);
    return () => clearInterval(t);
  }, []);
  if (now === null || !isMarketClosed(now)) return null;
  return (
    <div className="banner banner--info" data-testid="scanner-market-closed" role="status">
      <span>
        <strong>Market closed</strong> · opens in {formatCountdown(nextOpenMs(now) - now)}. The list
        shows setups as of the last close.
      </span>
    </div>
  );
}
