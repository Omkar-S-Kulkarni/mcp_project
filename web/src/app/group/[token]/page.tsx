"use client";

import { Check, Copy, Lock, Users } from "lucide-react";
import Link from "next/link";
import { useParams } from "next/navigation";
import { Suspense, useEffect, useState } from "react";
import { Badge, Button, Card, DietMark, Skeleton } from "@/components/ui";
import { API_BASE } from "@/lib/api";
import { safeDisplayText } from "@/lib/escape";

interface GroupItem {
  id: string;
  participant_name: string;
  participant_role: "host" | "guest";
  diet_checked: string;
  allergens_checked: string[];
  dish_id: string;
  dish_name: string;
  quantity: number;
  unit_price_paise: number;
  line_total_paise: number;
}

interface PersonSplit {
  participant_name: string;
  participant_role: "host" | "guest";
  subtotal_paise: number;
  item_count: number;
  items: GroupItem[];
}

interface GroupPublicView {
  group_id: string;
  restaurant_id: string | null;
  restaurant_name: string | null;
  status: string;
  expires_at: string;
  items: GroupItem[];
  per_person_split: PersonSplit[];
  subtotal_paise: number;
  delivery_fee_paise: number;
  total_paise: number;
}

interface MenuDish {
  id: string;
  name: string;
  price_paise: number;
  veg_type: string;
}

function formatInr(paise: number): string {
  return `₹${(paise / 100).toFixed(paise % 100 === 0 ? 0 : 2)}`;
}

function GroupJoinInner() {
  const params = useParams<{ token: string }>();
  const token = params?.token ?? "";

  const [group, setGroup] = useState<GroupPublicView | null>(null);
  const [menuDishes, setMenuDishes] = useState<MenuDish[]>([]);
  const [guestName, setGuestName] = useState("");
  const [diet, setDiet] = useState<"veg" | "jain" | "eggetarian" | "nonveg">("veg");
  const [allergensText, setAllergensText] = useState("");
  const [dishId, setDishId] = useState("");
  const [quantity, setQuantity] = useState(1);
  const [busy, setBusy] = useState(false);
  const [copiedLink, setCopiedLink] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [statusMsg, setStatusMsg] = useState<string | null>(null);

  const handleCopyLink = async () => {
    if (typeof window === "undefined") return;
    await navigator.clipboard.writeText(window.location.href);
    setCopiedLink(true);
    setTimeout(() => setCopiedLink(false), 1800);
  };

  useEffect(() => {
    if (!token) return;
    let active = true;
    (async () => {
      try {
        const res = await fetch(`${API_BASE}/api/group-orders/join/${encodeURIComponent(token)}`);
        const data = await res.json().catch(() => ({}));
        if (!active) return;
        if (!res.ok) {
          setError(data?.message ?? data?.detail?.message ?? `Could not load group (${res.status})`);
          setGroup(null);
          return;
        }
        const g = data as GroupPublicView;
        setGroup(g);
        setError(null);
        if (g.restaurant_id) {
          const mRes = await fetch(
            `${API_BASE}/restaurants/${encodeURIComponent(g.restaurant_id)}/menu`,
          );
          if (mRes.ok && active) {
            const mData = (await mRes.json()) as { dishes?: MenuDish[] };
            const list = mData.dishes ?? [];
            setMenuDishes(list);
            if (list.length > 0) {
              setDishId((prev) => prev || list[0].id);
            }
          }
        }
      } catch {
        if (active) setError("Could not load group order.");
      }
    })();
    return () => {
      active = false;
    };
  }, [token]);

  const handleGuestAdd = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!token || !guestName.trim() || !dishId.trim() || busy) return;
    setBusy(true);
    setError(null);
    setStatusMsg(null);
    try {
      const allergens = allergensText
        .split(",")
        .map((s) => s.trim())
        .filter(Boolean);
      const res = await fetch(
        `${API_BASE}/api/group-orders/join/${encodeURIComponent(token)}/items`,
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            guest_name: guestName.trim(),
            diet,
            allergens,
            dish_id: dishId.trim(),
            quantity,
          }),
        },
      );
      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        throw new Error(data?.message ?? data?.detail?.message ?? `Could not add item (${res.status})`);
      }
      setGroup(data as GroupPublicView);
      setStatusMsg("Added! Only the host can preview and place the final group order.");
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <main className="mx-auto flex w-full max-w-4xl flex-col gap-5 px-4 py-8">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <Badge tone="saffron" className="mb-2">
            <Users className="h-3.5 w-3.5" aria-hidden="true" />
            Shared Group Order
          </Badge>
          <h1 className="font-display text-2xl font-bold tracking-tight text-[var(--text-primary)] sm:text-3xl">
            Add Your Meal Safely
          </h1>
          <p className="text-xs text-[var(--text-secondary)]">
            No account needed. Your items are checked against your own diet &amp; allergens.
          </p>
        </div>
        <div className="flex flex-wrap gap-2">
          <Button variant="secondary" size="sm" onClick={() => void handleCopyLink()}>
            {copiedLink ? <Check className="h-4 w-4 text-[var(--accent-leaf)]" /> : <Copy className="h-4 w-4" />}
            {copiedLink ? "Link Copied" : "Copy Share Link"}
          </Button>
          <Link
            href="/chat"
            className="inline-flex min-h-[44px] items-center rounded-xl border border-[var(--border-strong)] bg-[var(--bg-surface)] px-3.5 text-xs font-semibold text-[var(--text-primary)] hover:bg-[var(--bg-elevated)]"
          >
            ← Back to Genie
          </Link>
        </div>
      </div>

      {error && (
        <div
          role="alert"
          className="rounded-2xl border border-[var(--accent-chili)]/35 bg-[var(--accent-chili-soft)] px-4 py-3 text-sm font-medium text-[var(--accent-chili)]"
        >
          {error}
        </div>
      )}
      {statusMsg && (
        <div
          role="status"
          className="rounded-2xl border border-[var(--accent-leaf)]/35 bg-[var(--accent-leaf-soft)] px-4 py-3 text-sm font-medium text-[var(--accent-leaf)]"
        >
          {statusMsg}
        </div>
      )}

      {!group && !error && (
        <Card className="p-5">
          <Skeleton className="h-6 w-1/2" />
          <Skeleton className="mt-3 h-24 w-full" />
        </Card>
      )}

      {group && (
        <>
          <Card className="p-5">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <h2 className="font-display text-lg font-bold text-[var(--text-primary)]">
                {group.restaurant_name
                  ? safeDisplayText(group.restaurant_name)
                  : "Open restaurant (first item picks restaurant)"}
              </h2>
              <Badge tone="neutral">
                <span className="tabular-nums">
                  {group.status} · Total {formatInr(group.total_paise)}
                </span>
              </Badge>
            </div>
            <p className="mt-1.5 flex items-center gap-1.5 text-xs text-[var(--text-secondary)]">
              <Lock className="h-3.5 w-3.5 text-[var(--accent-saffron)]" aria-hidden="true" />
              Expires {new Date(group.expires_at).toLocaleString()} · Only the host can preview and
              place this order.
            </p>
          </Card>

          <Card className="p-5">
            <form onSubmit={handleGuestAdd} className="grid gap-3 sm:grid-cols-2">
              <label className="flex flex-col gap-1 text-xs font-semibold text-[var(--text-secondary)]">
                Your name
                <input
                  type="text"
                  required
                  value={guestName}
                  onChange={(e) => setGuestName(e.target.value)}
                  placeholder="e.g. Riya"
                  className="min-h-[44px] rounded-xl border border-[var(--border-strong)] bg-[var(--bg-surface)] px-3 text-sm text-[var(--text-primary)]"
                />
              </label>
              <label className="flex flex-col gap-1 text-xs font-semibold text-[var(--text-secondary)]">
                Your diet
                <select
                  value={diet}
                  onChange={(e) =>
                    setDiet(e.target.value as "veg" | "jain" | "eggetarian" | "nonveg")
                  }
                  className="min-h-[44px] rounded-xl border border-[var(--border-strong)] bg-[var(--bg-surface)] px-3 text-sm text-[var(--text-primary)]"
                >
                  <option value="veg">veg</option>
                  <option value="jain">jain</option>
                  <option value="eggetarian">eggetarian</option>
                  <option value="nonveg">nonveg</option>
                </select>
              </label>
              <label className="flex flex-col gap-1 text-xs font-semibold text-[var(--text-secondary)]">
                Your allergens (comma-separated)
                <input
                  type="text"
                  value={allergensText}
                  onChange={(e) => setAllergensText(e.target.value)}
                  placeholder="e.g. peanut, dairy"
                  className="min-h-[44px] rounded-xl border border-[var(--border-strong)] bg-[var(--bg-surface)] px-3 text-sm text-[var(--text-primary)]"
                />
              </label>
              <label className="flex flex-col gap-1 text-xs font-semibold text-[var(--text-secondary)]">
                {menuDishes.length > 0 ? "Choose dish" : "Dish ID"}
                {menuDishes.length > 0 ? (
                  <select
                    value={dishId}
                    onChange={(e) => setDishId(e.target.value)}
                    className="min-h-[44px] rounded-xl border border-[var(--border-strong)] bg-[var(--bg-surface)] px-3 text-sm text-[var(--text-primary)]"
                  >
                    {menuDishes.map((d) => (
                      <option key={d.id} value={d.id}>
                        {safeDisplayText(d.name)} ({d.veg_type}) · {formatInr(d.price_paise)}
                      </option>
                    ))}
                  </select>
                ) : (
                  <input
                    type="text"
                    required
                    value={dishId}
                    onChange={(e) => setDishId(e.target.value)}
                    placeholder="e.g. D0001"
                    className="min-h-[44px] rounded-xl border border-[var(--border-strong)] bg-[var(--bg-surface)] px-3 text-sm text-[var(--text-primary)]"
                  />
                )}
              </label>
              <label className="flex flex-col gap-1 text-xs font-semibold text-[var(--text-secondary)]">
                Quantity
                <input
                  type="number"
                  min={1}
                  max={20}
                  value={quantity}
                  onChange={(e) => setQuantity(Number(e.target.value) || 1)}
                  className="tabular-nums min-h-[44px] w-28 rounded-xl border border-[var(--border-strong)] bg-[var(--bg-surface)] px-3 text-sm text-[var(--text-primary)]"
                />
              </label>
              <div className="flex items-end">
                <Button type="submit" disabled={busy} loading={busy}>
                  Add to Group Order
                </Button>
              </div>
            </form>
          </Card>

          <Card className="p-5">
            <h2 className="font-display text-base font-bold text-[var(--text-primary)]">
              Per-Person Split
            </h2>
            {group.per_person_split.length === 0 ? (
              <p className="mt-2 text-xs text-[var(--text-muted)]">No items added yet.</p>
            ) : (
              <ul className="mt-3 space-y-2.5 text-sm">
                {group.per_person_split.map((person) => {
                  const initials = safeDisplayText(person.participant_name)
                    .slice(0, 2)
                    .toUpperCase();
                  return (
                    <li
                      key={`${person.participant_role}-${person.participant_name}`}
                      className="rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)]/40 p-3.5"
                    >
                      <div className="flex items-center justify-between gap-2">
                        <div className="flex items-center gap-2.5">
                          <span className="flex h-8 w-8 items-center justify-center rounded-full bg-[var(--accent-saffron-soft)] text-xs font-bold text-[var(--accent-saffron)]">
                            {initials || "G"}
                          </span>
                          <p className="font-bold text-[var(--text-primary)]">
                            {safeDisplayText(person.participant_name)}{" "}
                            <span className="text-xs font-medium text-[var(--text-muted)]">
                              ({person.participant_role})
                            </span>
                          </p>
                        </div>
                        <span className="tabular-nums font-bold text-[var(--text-primary)]">
                          {formatInr(person.subtotal_paise)}
                        </span>
                      </div>
                      <ul className="mt-2 space-y-1 pl-10 text-xs text-[var(--text-secondary)]">
                        {person.items.map((it) => (
                          <li key={it.id} className="flex items-center gap-1.5">
                            <DietMark diet={it.diet_checked} />
                            <span>
                              {it.quantity}× {safeDisplayText(it.dish_name)}
                            </span>
                          </li>
                        ))}
                      </ul>
                    </li>
                  );
                })}
              </ul>
            )}
          </Card>
        </>
      )}
    </main>
  );
}

export default function GroupJoinPage() {
  return (
    <Suspense fallback={<main className="p-6 text-sm text-[var(--text-muted)]">Loading group order…</main>}>
      <GroupJoinInner />
    </Suspense>
  );
}
