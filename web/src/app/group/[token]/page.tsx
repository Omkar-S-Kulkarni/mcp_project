"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import { Suspense, useEffect, useState } from "react";
import { API_BASE } from "@/lib/api";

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
  const [error, setError] = useState<string | null>(null);
  const [statusMsg, setStatusMsg] = useState<string | null>(null);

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
    <main id="main-content" className="mx-auto flex w-full max-w-4xl flex-col gap-5 px-4 py-6">
      <header className="flex flex-wrap items-center justify-between gap-3 rounded-2xl border border-orange-200 bg-white px-4 py-4 shadow-sm dark:border-stone-800 dark:bg-stone-900">
        <div>
          <h1 className="text-xl font-bold text-stone-900 dark:text-stone-50">
            Join Group Order
          </h1>
          <p className="text-xs text-stone-600 dark:text-stone-400">
            No account needed. Your items are checked against your own diet and allergens.
          </p>
        </div>
        <Link
          href="/chat"
          className="rounded-lg border border-stone-300 px-3 py-1.5 text-sm font-medium hover:bg-stone-100 dark:border-stone-700"
        >
          ← Back to Genie
        </Link>
      </header>

      {error && (
        <div role="alert" className="rounded-md border border-red-300 bg-red-50 px-4 py-3 text-sm text-red-800">
          {error}
        </div>
      )}
      {statusMsg && (
        <div role="status" className="rounded-md border border-emerald-300 bg-emerald-50 px-4 py-3 text-sm text-emerald-900">
          {statusMsg}
        </div>
      )}

      {group && (
        <>
          <section className="rounded-xl border border-stone-200 bg-white p-4 shadow-sm dark:border-stone-800 dark:bg-stone-900">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <h2 className="text-base font-semibold">
                {group.restaurant_name ?? "Open restaurant (first item picks restaurant)"}
              </h2>
              <span className="rounded bg-stone-100 px-2 py-0.5 text-xs font-medium dark:bg-stone-800">
                {group.status} · Total {formatInr(group.total_paise)}
              </span>
            </div>
            <p className="mt-1 text-xs text-stone-500">
              Expires: {new Date(group.expires_at).toLocaleString()} · Only the host can preview and place.
            </p>
          </section>

          <form
            onSubmit={handleGuestAdd}
            className="grid gap-3 rounded-xl border border-stone-200 bg-white p-4 shadow-sm sm:grid-cols-2 dark:border-stone-800 dark:bg-stone-900"
          >
            <label className="flex flex-col gap-1 text-xs font-medium">
              Your name
              <input
                type="text"
                required
                value={guestName}
                onChange={(e) => setGuestName(e.target.value)}
                placeholder="e.g. Riya"
                className="rounded border border-stone-300 px-3 py-2 text-sm dark:border-stone-700 dark:bg-stone-950"
              />
            </label>
            <label className="flex flex-col gap-1 text-xs font-medium">
              Your diet
              <select
                value={diet}
                onChange={(e) =>
                  setDiet(e.target.value as "veg" | "jain" | "eggetarian" | "nonveg")
                }
                className="rounded border border-stone-300 px-3 py-2 text-sm dark:border-stone-700 dark:bg-stone-950"
              >
                <option value="veg">veg</option>
                <option value="jain">jain</option>
                <option value="eggetarian">eggetarian</option>
                <option value="nonveg">nonveg</option>
              </select>
            </label>
            <label className="flex flex-col gap-1 text-xs font-medium">
              Your allergens (comma-separated)
              <input
                type="text"
                value={allergensText}
                onChange={(e) => setAllergensText(e.target.value)}
                placeholder="e.g. peanut, dairy"
                className="rounded border border-stone-300 px-3 py-2 text-sm dark:border-stone-700 dark:bg-stone-950"
              />
            </label>
            <label className="flex flex-col gap-1 text-xs font-medium">
              {menuDishes.length > 0 ? "Choose dish" : "Dish ID"}
              {menuDishes.length > 0 ? (
                <select
                  value={dishId}
                  onChange={(e) => setDishId(e.target.value)}
                  className="rounded border border-stone-300 px-3 py-2 text-sm dark:border-stone-700 dark:bg-stone-950"
                >
                  {menuDishes.map((d) => (
                    <option key={d.id} value={d.id}>
                      {d.name} ({d.veg_type}) · {formatInr(d.price_paise)}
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
                  className="rounded border border-stone-300 px-3 py-2 text-sm dark:border-stone-700 dark:bg-stone-950"
                />
              )}
            </label>
            <label className="flex flex-col gap-1 text-xs font-medium">
              Quantity
              <input
                type="number"
                min={1}
                max={20}
                value={quantity}
                onChange={(e) => setQuantity(Number(e.target.value) || 1)}
                className="w-28 rounded border border-stone-300 px-3 py-2 text-sm dark:border-stone-700 dark:bg-stone-950"
              />
            </label>
            <div className="flex items-end">
              <button
                type="submit"
                disabled={busy}
                className="min-h-[40px] rounded-md bg-orange-600 px-4 py-2 text-sm font-medium text-white hover:bg-orange-500 disabled:opacity-50"
              >
                Add to Group Order
              </button>
            </div>
          </form>

          <section className="rounded-xl border border-stone-200 bg-white p-4 shadow-sm dark:border-stone-800 dark:bg-stone-900">
            <h2 className="text-sm font-semibold">Per-Person Split</h2>
            {group.per_person_split.length === 0 ? (
              <p className="mt-2 text-xs text-stone-500">No items added yet.</p>
            ) : (
              <ul className="mt-2 space-y-2 text-sm">
                {group.per_person_split.map((person) => (
                  <li
                    key={`${person.participant_role}-${person.participant_name}`}
                    className="rounded border border-stone-200 p-2.5 dark:border-stone-800"
                  >
                    <div className="flex justify-between font-medium">
                      <span>
                        {person.participant_name} ({person.participant_role})
                      </span>
                      <span className="tabular-nums">{formatInr(person.subtotal_paise)}</span>
                    </div>
                    <p className="mt-1 text-xs text-stone-600 dark:text-stone-400">
                      {person.items.map((it) => `${it.quantity}× ${it.dish_name}`).join(", ")}
                    </p>
                  </li>
                ))}
              </ul>
            )}
          </section>
        </>
      )}
    </main>
  );
}

export default function GroupJoinPage() {
  return (
    <Suspense fallback={<main className="p-6 text-sm text-stone-500">Loading group order…</main>}>
      <GroupJoinInner />
    </Suspense>
  );
}
