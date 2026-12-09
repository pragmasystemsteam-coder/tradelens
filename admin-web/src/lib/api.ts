// Admin API client (Detailed Design 4.1, 4.7): same-origin `/api/admin/v1`, the admin session
// cookie, the admin CSRF header on unsafe methods and the DD 4.1 error body.

const BASE = "/api/admin/v1";
const CSRF_COOKIE = "__Host-tl_admin_csrf";
const UNSAFE = new Set(["POST", "PUT", "PATCH", "DELETE"]);

export class ApiError extends Error {
  constructor(
    readonly status: number,
    readonly code: string,
    message: string,
  ) {
    super(message);
  }
}

function csrfToken(): string | null {
  if (typeof document === "undefined") return null;
  const hit = document.cookie.split("; ").find((c) => c.startsWith(`${CSRF_COOKIE}=`));
  return hit ? decodeURIComponent(hit.slice(CSRF_COOKIE.length + 1)) : null;
}

export async function api<T>(
  path: string,
  options: {
    method?: string;
    query?: Record<string, string | undefined>;
    body?: unknown;
    idempotent?: boolean;
  } = {},
): Promise<T> {
  const method = options.method ?? "GET";
  const headers: Record<string, string> = { Accept: "application/json" };
  if (options.body !== undefined) headers["Content-Type"] = "application/json";
  if (UNSAFE.has(method)) {
    const token = csrfToken();
    if (token) headers["X-CSRF-Token"] = token;
  }
  if (options.idempotent) headers["Idempotency-Key"] = crypto.randomUUID();
  const params = new URLSearchParams();
  for (const [k, v] of Object.entries(options.query ?? {})) if (v) params.append(k, v);
  const qs = params.toString() ? `?${params}` : "";
  const res = await fetch(`${BASE}${path}${qs}`, {
    method,
    headers,
    credentials: "same-origin",
    body: options.body === undefined ? undefined : JSON.stringify(options.body),
  });
  if (res.status === 204) return undefined as T;
  const data = await res.json().catch(() => null);
  if (!res.ok) {
    const err = data?.error ?? {};
    throw new ApiError(res.status, err.code ?? "http_error", err.message ?? res.statusText);
  }
  return data as T;
}

/** A user-facing sentence for an API failure. */
export function explain(err: unknown): string {
  if (err instanceof ApiError) {
    if (err.code === "forbidden") return "Only an Admin can do this.";
    if (err.code === "provider_error")
      return "Razorpay could not complete this. Nothing was changed; try again.";
    if (err.code === "validation_error") return "Check the fields and try again.";
    return err.message;
  }
  return "Something went wrong. Try again shortly.";
}
