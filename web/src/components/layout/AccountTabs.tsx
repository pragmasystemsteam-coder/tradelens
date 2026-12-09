import Link from "next/link";

/** Profile / Subscription tabs of the account pages (Detailed Design 5.2 Account). */
export function AccountTabs({ current }: { current: "profile" | "subscription" }) {
  return (
    <nav className="account-tabs" aria-label="Account">
      <Link href="/account/profile" aria-current={current === "profile" ? "page" : undefined}>
        Profile
      </Link>
      <Link
        href="/account/subscription"
        aria-current={current === "subscription" ? "page" : undefined}
      >
        Subscription
      </Link>
    </nav>
  );
}
