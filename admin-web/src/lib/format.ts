// Admin times are shown in UTC (Detailed Design 5.3); money is minor units plus currency.

/** "2026-12-09 21:26" from any ISO time (with or without seconds, fractions or offset). */
export function utc(iso: string | null | undefined): string {
  if (!iso) return "—";
  const ms = Date.parse(iso);
  if (Number.isNaN(ms)) return iso;
  return new Date(ms).toISOString().slice(0, 16).replace("T", " ");
}

export function money(minor: number | null | undefined, currency: string | null | undefined) {
  if (minor == null || !currency) return "—";
  return new Intl.NumberFormat(currency === "INR" ? "en-IN" : "en-US", {
    style: "currency",
    currency,
    minimumFractionDigits: 2,
  }).format(minor / 100);
}

/** "9,999.00" or "9999" typed by staff -> minor units, or null when not a positive amount. */
export function toMinor(text: string): number | null {
  const clean = text.replace(/[,\s₹$]/g, "");
  if (!/^\d+(\.\d{1,2})?$/.test(clean)) return null;
  const minor = Math.round(Number(clean) * 100);
  return minor > 0 ? minor : null;
}
