import { createHmac } from "node:crypto";

// Test-only helpers: RFC 6238 TOTP codes for the E2E staff users and HMAC-signed Razorpay
// webhook bodies (the secrets are throwaway values made by scripts/e2e.py).

function base32(secret: string): Buffer {
  const alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567";
  let bits = "";
  for (const ch of secret.replace(/=+$/, "").toUpperCase())
    bits += alphabet.indexOf(ch).toString(2).padStart(5, "0");
  const bytes = [];
  for (let i = 0; i + 8 <= bits.length; i += 8) bytes.push(parseInt(bits.slice(i, i + 8), 2));
  return Buffer.from(bytes);
}

export function totp(secret: string, at = Date.now()): string {
  const counter = Buffer.alloc(8);
  counter.writeBigUInt64BE(BigInt(Math.floor(at / 1000 / 30)));
  const mac = createHmac("sha1", base32(secret)).update(counter).digest();
  const offset = mac[mac.length - 1] & 0xf;
  const code = (mac.readUInt32BE(offset) & 0x7fffffff) % 1_000_000;
  return code.toString().padStart(6, "0");
}

export function signedWebhook(body: object, secret: string): { data: string; signature: string } {
  const data = JSON.stringify(body);
  return { data, signature: createHmac("sha256", secret).update(data).digest("hex") };
}

/** Razorpay Checkout stand-in: the real popup is checked by hand in test mode (DD 7.7). */
export const CHECKOUT_STUB = `
window.Razorpay = function (options) {
  this.options = options;
  this.on = function () {};
  this.open = function () {
    window.__rzpOpened = options.subscription_id;
    setTimeout(function () { options.handler({ razorpay_subscription_id: options.subscription_id }); }, 50);
  };
};`;
