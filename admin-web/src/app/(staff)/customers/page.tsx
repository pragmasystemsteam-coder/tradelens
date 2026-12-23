"use client";

import Link from "next/link";
import { type FormEvent, useState } from "react";

import { api, explain } from "@/lib/api";
import { utc } from "@/lib/format";

type Card = {
  id: string;
  email: string;
  name: string;
  role: string;
  created_at: string;
  plan?: { code: string; name: string };
};

// Customers (Detailed Design 5.3): search by email, 3 characters or more.
export default function CustomersPage() {
  const [q, setQ] = useState("");
  const [items, setItems] = useState<Card[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  async function search(e: FormEvent) {
    e.preventDefault();
    setError(null);
    try {
      setItems((await api<{ items: Card[] }>("/customers", { query: { email: q.trim() } })).items);
    } catch (err) {
      setError(explain(err));
    }
  }

  return (
    <>
      <h1>Customers</h1>
      <form className="filters" onSubmit={search} role="search">
        <label style={{ minWidth: 320 }}>
          Search by email (3+ characters)
          <input
            name="email"
            minLength={3}
            required
            value={q}
            onChange={(e) => setQ(e.target.value)}
          />
        </label>
        <button type="submit" className="button">
          Search
        </button>
      </form>
      {error && <p className="banner banner--error">{error}</p>}
      {items && (
        <div className="card table-wrap">
          {items.length === 0 ? (
            <p className="muted">No customer matches.</p>
          ) : (
            <table data-testid="customer-results">
              <thead>
                <tr>
                  <th scope="col">Email</th>
                  <th scope="col">Name</th>
                  <th scope="col">Plan</th>
                  <th scope="col">Role</th>
                  <th scope="col">Joined (UTC)</th>
                </tr>
              </thead>
              <tbody>
                {items.map((c) => (
                  <tr key={c.id}>
                    <td>
                      <Link href={`/customers/${c.id}`}>{c.email}</Link>
                    </td>
                    <td>{c.name || "—"}</td>
                    <td data-testid="customer-plan">{c.plan?.name ?? "—"}</td>
                    <td>{c.role}</td>
                    <td>{utc(c.created_at)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </div>
      )}
    </>
  );
}
