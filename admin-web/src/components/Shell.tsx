"use client";

import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { createContext, type ReactNode, useContext, useEffect, useState } from "react";

import { api, ApiError } from "@/lib/api";

export type StaffUser = { id: string; email: string; role: "support" | "admin" };

const StaffContext = createContext<StaffUser | null>(null);

export function useStaff(): StaffUser {
  const staff = useContext(StaffContext);
  if (!staff) throw new Error("useStaff outside Shell");
  return staff;
}

const NAV = [
  { href: "/customers", label: "Customers", admin: false },
  { href: "/refunds", label: "Refunds", admin: false },
  { href: "/plans", label: "Plans", admin: false },
  { href: "/rules", label: "Rules", admin: true },
  { href: "/data-health", label: "Data health", admin: false },
  { href: "/audit-log", label: "Activity log", admin: true },
];

/** Signed-in staff frame: top bar with sections, role and sign-out; /login when signed out. */
export function Shell({ children }: { children: ReactNode }) {
  const router = useRouter();
  const pathname = usePathname();
  const [staff, setStaff] = useState<StaffUser | null>(null);

  useEffect(() => {
    api<{ user: StaffUser }>("/me")
      .then((r) => setStaff(r.user))
      .catch((err) => {
        if (err instanceof ApiError && err.status === 401) router.replace("/login");
      });
  }, [router]);

  async function signOut() {
    await api("/auth/logout", { method: "POST" }).catch(() => undefined);
    router.replace("/login");
  }

  if (!staff) return <div className="loading">Loading…</div>;
  return (
    <StaffContext.Provider value={staff}>
      <header className="topbar">
        <span className="brand">
          TradeLens <span>Admin</span>
        </span>
        <nav aria-label="Sections">
          {NAV.filter((n) => !n.admin || staff.role === "admin").map((n) => (
            <Link
              key={n.href}
              href={n.href}
              aria-current={pathname.startsWith(n.href) ? "page" : undefined}
            >
              {n.label}
            </Link>
          ))}
        </nav>
        <span className="topbar__who">
          <span data-testid="staff-email">{staff.email}</span>·
          <span className="role">{staff.role === "admin" ? "Admin" : "Support"}</span>· times in UTC
          <button type="button" className="link-button" onClick={() => void signOut()}>
            Sign out
          </button>
        </span>
      </header>
      <main className="page">{children}</main>
    </StaffContext.Provider>
  );
}
