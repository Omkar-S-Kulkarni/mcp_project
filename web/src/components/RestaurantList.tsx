"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { ServerStatusBanner } from "@/components/ServerStatusBanner";
import { API_BASE, fetchWithColdStartRetry } from "@/lib/api";
import { safeDisplayText } from "@/lib/escape";
import type { Restaurant, RestaurantListResponse } from "@/lib/types";

export function RestaurantList() {
  const [query, setQuery] = useState("");
  const [city, setCity] = useState("");
  const [items, setItems] = useState<Restaurant[]>([]);
  const [cities, setCities] = useState<string[]>([]);
  const [total, setTotal] = useState(0);
  const [note, setNote] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    const controller = new AbortController();
    const timer = setTimeout(async () => {
      setLoading(true);
      setError(null);
      try {
        const params = new URLSearchParams({ limit: "120" });
        if (query.trim()) params.set("q", query.trim());
        if (city) params.set("city", city);
        const res = await fetchWithColdStartRetry(
          `${API_BASE}/restaurants?${params.toString()}`,
          { signal: controller.signal },
          { retries: 2, baseDelayMs: 1500 },
        );
        if (!res.ok) {
          throw new Error(`API returned ${res.status}`);
        }
        const data: RestaurantListResponse = await res.json();
        setItems(data.items);
        setTotal(data.total);
        setNote(data.note ?? null);
        if (data.cities.length > 0) {
          setCities(data.cities);
        }
      } catch (err) {
        if ((err as Error).name !== "AbortError") {
          setError(
            `Could not load restaurants from ${API_BASE}. Make sure the FastAPI server is running.`,
          );
        }
      } finally {
        setLoading(false);
      }
    }, 150);

    return () => {
      clearTimeout(timer);
      controller.abort();
    };
  }, [query, city]);

  return (
    <div className="mx-auto w-full max-w-5xl px-4 py-8">
      <header className="mb-6 flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-2xl font-semibold tracking-tight text-zinc-900 dark:text-zinc-50">
            Twiggy Genie Restaurants
          </h1>
          <p className="mt-1 text-sm text-zinc-600 dark:text-zinc-400">
            Browse and filter restaurants by name, cuisine, or city.
          </p>
        </div>
        <div className="flex gap-2">
          <Link
            href="/profile"
            className="rounded-md border border-zinc-300 px-3 py-2 text-sm hover:bg-zinc-50 dark:border-zinc-700 dark:hover:bg-zinc-900"
          >
            Profile &amp; MCP
          </Link>
          <Link
            href="/chat"
            className="rounded-md bg-zinc-900 px-4 py-2 text-sm font-medium text-white hover:bg-zinc-700 dark:bg-zinc-100 dark:text-zinc-900 dark:hover:bg-zinc-300"
          >
            Genie Chat →
          </Link>
        </div>
      </header>

      <ServerStatusBanner />

      <div className="mb-6 flex flex-col gap-3 sm:flex-row">
        <input
          type="search"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          placeholder="Search name or cuisine (e.g. Dosa, Biryani)..."
          aria-label="Search restaurants"
          className="flex-1 rounded-md border border-zinc-300 bg-white px-3 py-2 text-sm text-zinc-900 placeholder:text-zinc-400 focus:border-zinc-500 focus:outline-none dark:border-zinc-700 dark:bg-zinc-900 dark:text-zinc-100"
        />
        <select
          value={city}
          onChange={(e) => setCity(e.target.value)}
          aria-label="Filter by city"
          className="rounded-md border border-zinc-300 bg-white px-3 py-2 text-sm text-zinc-900 focus:border-zinc-500 focus:outline-none dark:border-zinc-700 dark:bg-zinc-900 dark:text-zinc-100 sm:w-48"
        >
          <option value="">All cities</option>
          {cities.map((c) => (
            <option key={c} value={c}>
              {c}
            </option>
          ))}
        </select>
      </div>

      {error && (
        <div
          role="alert"
          className="mb-4 rounded-md border border-red-300 bg-red-50 px-4 py-3 text-sm text-red-800 dark:border-red-800 dark:bg-red-950 dark:text-red-200"
        >
          {error}
        </div>
      )}

      <p className="mb-3 text-sm text-zinc-600 dark:text-zinc-400">
        {loading ? "Loading restaurants..." : `Showing ${items.length} of ${total} restaurants`}
      </p>

      {!loading && !error && items.length === 0 ? (
        <p className="rounded-md border border-dashed border-zinc-300 px-4 py-8 text-center text-sm text-zinc-500 dark:border-zinc-700">
          {note ?? "No restaurants match your filters."}
        </p>
      ) : (
        <div className="overflow-x-auto rounded-lg border border-zinc-200 dark:border-zinc-800">
          <table className="w-full text-left text-sm">
            <thead className="border-b border-zinc-200 bg-zinc-50 text-xs uppercase tracking-wide text-zinc-600 dark:border-zinc-800 dark:bg-zinc-900 dark:text-zinc-400">
              <tr>
                <th className="px-4 py-3">ID</th>
                <th className="px-4 py-3">Name</th>
                <th className="px-4 py-3">City</th>
                <th className="px-4 py-3">Cuisine</th>
                <th className="px-4 py-3">Rating</th>
                <th className="px-4 py-3">Price</th>
                <th className="px-4 py-3">Hours</th>
                <th className="px-4 py-3">Status</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-zinc-200 dark:divide-zinc-800">
              {items.map((r) => (
                <tr key={r.id} className="hover:bg-zinc-50 dark:hover:bg-zinc-900/60">
                  <td className="whitespace-nowrap px-4 py-3 font-mono text-xs text-zinc-500">
                    {r.id}
                  </td>
                  <td className="px-4 py-3 font-medium text-zinc-900 dark:text-zinc-100">
                    {safeDisplayText(r.name, 160)}
                  </td>
                  <td className="whitespace-nowrap px-4 py-3 text-zinc-700 dark:text-zinc-300">
                    {r.city}
                  </td>
                  <td className="whitespace-nowrap px-4 py-3 text-zinc-700 dark:text-zinc-300">
                    {r.cuisine}
                  </td>
                  <td className="whitespace-nowrap px-4 py-3 tabular-nums text-zinc-700 dark:text-zinc-300">
                    {r.rating.toFixed(1)}
                  </td>
                  <td className="whitespace-nowrap px-4 py-3 text-zinc-700 dark:text-zinc-300">
                    {"₹".repeat(r.price_band)}
                  </td>
                  <td className="whitespace-nowrap px-4 py-3 font-mono text-xs text-zinc-600 dark:text-zinc-400">
                    {r.open_hours}
                  </td>
                  <td className="whitespace-nowrap px-4 py-3">
                    <span
                      title={r.open_status_reason ?? undefined}
                      className={`inline-block rounded-full px-2 py-0.5 text-xs font-medium ${
                        (r.is_open_now ?? r.is_open)
                          ? "bg-emerald-100 text-emerald-800 dark:bg-emerald-950 dark:text-emerald-300"
                          : "bg-zinc-200 text-zinc-700 dark:bg-zinc-800 dark:text-zinc-400"
                      }`}
                    >
                      {(r.is_open_now ?? r.is_open) ? "Open" : "Closed"}
                    </span>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}
