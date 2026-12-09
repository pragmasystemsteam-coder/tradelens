// Admin times are shown in UTC (Detailed Design 5.3); money is minor units plus currency.

export function utc(iso: string | null | undefined): string {
  if (!iso) return "—";
  return iso
    .replace("T", " ")
    .replace(/:\d\dZ$/, "")
    .replace(/Z$/, "");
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
