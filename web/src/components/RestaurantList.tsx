"use client";

import { Clock, MapPin, Search } from "lucide-react";
import Link from "next/link";
import { useEffect, useState } from "react";
import { Badge, Card, CuisineTile, Skeleton } from "@/components/ui";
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
    <section className="mx-auto w-full max-w-6xl px-4 py-8">
      <div className="mb-6 flex flex-wrap items-end justify-between gap-4">
        <div>
          <p className="text-xs font-bold uppercase tracking-wider text-[var(--accent-saffron)]">
            Catalog Explorer
          </p>
          <h2 className="font-display text-2xl font-bold tracking-tight text-[var(--text-primary)] sm:text-3xl">
            Browse 120 Restaurants Across 6 Cities
          </h2>
          <p className="mt-1 text-sm text-[var(--text-secondary)]">
            Every restaurant description is treated as untrusted text and escaped before rendering.
          </p>
        </div>
        <Link
          href="/chat"
          className="inline-flex min-h-[44px] items-center rounded-xl border border-[var(--border-strong)] bg-[var(--bg-surface)] px-4 text-sm font-semibold text-[var(--text-primary)] hover:bg-[var(--bg-elevated)]"
        >
          Ask Genie instead →
        </Link>
      </div>

      <div className="mb-5 flex flex-col gap-3 sm:flex-row">
        <div className="relative flex-1">
          <Search
            className="pointer-events-none absolute top-1/2 left-3.5 h-4 w-4 -translate-y-1/2 text-[var(--text-muted)]"
            aria-hidden="true"
          />
          <input
            type="search"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="Search name or cuisine (e.g. Dosa, Biryani)..."
            aria-label="Search restaurants"
            className="min-h-[44px] w-full rounded-2xl border border-[var(--border-strong)] bg-[var(--bg-surface)] py-2 pr-4 pl-10 text-sm text-[var(--text-primary)] placeholder:text-[var(--text-muted)]"
          />
        </div>
        <select
          value={city}
          onChange={(e) => setCity(e.target.value)}
          aria-label="Filter by city"
          className="min-h-[44px] rounded-2xl border border-[var(--border-strong)] bg-[var(--bg-surface)] px-4 py-2 text-sm font-medium text-[var(--text-primary)]"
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
          className="mb-4 rounded-2xl border border-[var(--accent-chili)]/30 bg-[var(--accent-chili-soft)] px-4 py-3 text-sm font-medium text-[var(--accent-chili)]"
        >
          {error}
        </div>
      )}

      {note && (
        <div className="mb-4 rounded-2xl border border-[var(--accent-turmeric)]/30 bg-[var(--accent-turmeric-soft)] px-4 py-3 text-sm text-[var(--text-primary)]">
          {note}
        </div>
      )}

      <div className="mb-4 text-xs font-semibold text-[var(--text-muted)]" aria-live="polite">
        {loading ? "Loading restaurants…" : `Showing ${items.length} of ${total} restaurants`}
      </div>

      {loading ? (
        <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
          {Array.from({ length: 6 }).map((_, i) => (
            <Card key={i} className="p-4">
              <Skeleton className="h-14 w-full" />
              <Skeleton className="mt-3 h-5 w-2/3" />
              <Skeleton className="mt-2 h-4 w-full" />
            </Card>
          ))}
        </div>
      ) : items.length === 0 ? (
        <Card className="p-10 text-center">
          <p className="font-display text-lg font-semibold text-[var(--text-primary)]">
            No restaurants match your filter.
          </p>
          <p className="mt-1 text-sm text-[var(--text-secondary)]">
            Try clearing your search or switching cities.
          </p>
        </Card>
      ) : (
        <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
          {items.map((r, idx) => {
            const openNow = r.is_open_now ?? r.is_open;
            return (
              <Card
                key={r.id}
                interactive
                className="animate-card-enter flex flex-col justify-between p-4"
                style={{ animationDelay: `${Math.min(idx * 25, 220)}ms` }}
              >
                <div>
                  <CuisineTile
                    cuisine={safeDisplayText(r.cuisine)}
                    rating={r.rating}
                    etaMinutes={r.estimated_eta_minutes}
                    priceBand={r.price_band}
                  />
                  <div className="mt-3 flex items-start justify-between gap-2">
                    <h3 className="font-display text-base font-bold text-[var(--text-primary)]">
                      {safeDisplayText(r.name)}
                    </h3>
                    <Badge tone={openNow ? "safe" : "neutral"}>
                      {openNow ? "Open" : "Closed"}
                    </Badge>
                  </div>
                  <p className="mt-1.5 line-clamp-2 text-xs leading-relaxed text-[var(--text-secondary)]">
                    {safeDisplayText(r.description)}
                  </p>
                </div>

                <div className="mt-3 flex flex-wrap items-center justify-between gap-2 border-t border-[var(--border-subtle)] pt-2.5 text-[11px] font-medium text-[var(--text-muted)]">
                  <span className="inline-flex items-center gap-1">
                    <MapPin className="h-3.5 w-3.5" aria-hidden="true" />
                    {safeDisplayText(r.city)}
                  </span>
                  <span className="tabular-nums inline-flex items-center gap-1">
                    <Clock className="h-3.5 w-3.5" aria-hidden="true" />
                    {r.open_hours}
                  </span>
                </div>
              </Card>
            );
          })}
        </div>
      )}
    </section>
  );
}
