// Razorpay Checkout (Standard Web Checkout, test mode locally). The script is Razorpay's own
// and is loaded only on the Upgrade page. The popup takes a subscription ID from our API; it
// never decides anything: only the webhook makes the account Pro (FR-SUB-03).

const SCRIPT = "https://checkout.razorpay.com/v1/checkout.js";

type Options = {
  key: string;
  subscription_id: string;
  name: string;
  description: string;
  prefill?: { email?: string; name?: string };
  theme?: { color?: string };
  handler: (response: Record<string, string>) => void;
  modal?: { ondismiss?: () => void };
};
type RazorpayInstance = { open: () => void; on: (event: string, fn: () => void) => void };
type RazorpayConstructor = new (options: Options) => RazorpayInstance;

declare global {
  interface Window {
    Razorpay?: RazorpayConstructor;
  }
}

let loading: Promise<RazorpayConstructor> | null = null;

export function loadRazorpay(): Promise<RazorpayConstructor> {
  if (typeof window !== "undefined" && window.Razorpay) return Promise.resolve(window.Razorpay);
  loading ??= new Promise((resolve, reject) => {
    const tag = document.createElement("script");
    tag.src = SCRIPT;
    tag.async = true;
    tag.onload = () =>
      window.Razorpay ? resolve(window.Razorpay) : reject(new Error("Razorpay missing"));
    tag.onerror = () => {
      loading = null;
      reject(new Error("Razorpay Checkout could not load"));
    };
    document.head.appendChild(tag);
  });
  return loading;
}

export type CheckoutResult = "paid" | "dismissed" | "failed";

/** Opens the popup; resolves when the customer pays, closes it or the payment fails. */
export async function openCheckout(
  options: Omit<Options, "handler" | "modal">,
): Promise<CheckoutResult> {
  const Razorpay = await loadRazorpay();
  return new Promise((resolve) => {
    const rzp = new Razorpay({
      ...options,
      handler: () => resolve("paid"),
      modal: { ondismiss: () => resolve("dismissed") },
    });
    rzp.on("payment.failed", () => resolve("failed"));
    rzp.open();
  });
}
