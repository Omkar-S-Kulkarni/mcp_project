"use client";

import Link from "next/link";
import { useCallback, useState } from "react";
import { ServerStatusBanner } from "@/components/ServerStatusBanner";
import { API_BASE, fetchWithColdStartRetry } from "@/lib/api";
import type {
  CartState,
  ChatResponse,
  OrderPreview,
  PlacedOrder,
  ToolTraceEntry,
} from "@/lib/types";

interface ChatMessage {
  role: "user" | "assistant";
  content: string;
}

const EMPTY_CART: CartState = {
  restaurant_id: null,
  restaurant_name: null,
  items: [],
  item_count: 0,
  subtotal_paise: 0,
};

function formatInr(paise: number): string {
  return `₹${(paise / 100).toFixed(paise % 100 === 0 ? 0 : 2)}`;
}

export function GenieChat() {
  const [diet, setDiet] = useState<"veg" | "jain" | "eggetarian" | "nonveg">("veg");
  const [city, setCity] = useState("Hyderabad");
  const [allergensText, setAllergensText] = useState("");
  const [budget, setBudget] = useState(500);
  const [token, setToken] = useState<string | null>(null);
  const [sessionId, setSessionId] = useState<string | null>(null);

  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [input, setInput] = useState("");
  const [toolTrace, setToolTrace] = useState<ToolTraceEntry[]>([]);
  const [cart, setCart] = useState<CartState>(EMPTY_CART);
  const [pendingPreview, setPendingPreview] = useState<OrderPreview | null>(null);
  const [placedOrder, setPlacedOrder] = useState<PlacedOrder | null>(null);
  const [hvAck, setHvAck] = useState(false);

  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const refreshCart = useCallback(async (activeToken: string) => {
    const res = await fetch(`${API_BASE}/cart`, {
      headers: { Authorization: `Bearer ${activeToken}` },
    });
    if (res.ok) {
      const data: CartState = await res.json();
      setCart(data);
    }
  }, []);

  const ensureToken = useCallback(async (): Promise<string> => {
    if (token) return token;
    const allergens = allergensText
      .split(",")
      .map((s) => s.trim())
      .filter(Boolean);
    const res = await fetchWithColdStartRetry(
      `${API_BASE}/api/eval/token`,
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ diet, allergens, city, budget }),
      },
      { retries: 2, baseDelayMs: 1500 },
    );
    if (!res.ok) {
      const body = await res.json().catch(() => ({}));
      throw new Error(body?.detail?.message ?? body?.message ?? `Token error (${res.status})`);
    }
    const data: { token: string } = await res.json();
    setToken(data.token);
    setSessionId(null);
    await refreshCart(data.token);
    return data.token;
  }, [token, diet, allergensText, city, budget, refreshCart]);

  const startFreshProfile = async () => {
    setError(null);
    setBusy(true);
    try {
      const allergens = allergensText
        .split(",")
        .map((s) => s.trim())
        .filter(Boolean);
      const res = await fetch(`${API_BASE}/api/eval/token`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ diet, allergens, city, budget }),
      });
      if (!res.ok) {
        throw new Error(`Could not create demo profile (${res.status})`);
      }
      const data: { token: string } = await res.json();
      setToken(data.token);
      setSessionId(null);
      setMessages([]);
      setToolTrace([]);
      setPendingPreview(null);
      setPlacedOrder(null);
      setCart(EMPTY_CART);
      setHvAck(false);
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const applyChatResponse = (data: ChatResponse) => {
    setSessionId(data.session_id);
    setMessages((prev) => [...prev, { role: "assistant", content: data.reply }]);
    setToolTrace(data.tool_trace);
    setCart(data.cart);
    setPendingPreview(data.pending_preview);
    setHvAck(false);
    if (data.order) {
      setPlacedOrder(data.order);
    }
  };

  const sendMessage = async (textOverride?: string) => {
    const text = (textOverride ?? input).trim();
    if (!text || busy) return;
    setError(null);
    setBusy(true);
    setInput("");
    setMessages((prev) => [...prev, { role: "user", content: text }]);
    try {
      const activeToken = await ensureToken();
      const res = await fetch(`${API_BASE}/chat`, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          Authorization: `Bearer ${activeToken}`,
        },
        body: JSON.stringify({ message: text, session_id: sessionId }),
      });
      const body = await res.json().catch(() => ({}));
      if (!res.ok) {
        throw new Error(body?.message ?? body?.detail?.message ?? `Chat failed (${res.status})`);
      }
      applyChatResponse(body as ChatResponse);
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const handleConfirm = async (confirmed: boolean) => {
    if (!token || !sessionId || !pendingPreview || busy) return;
    setError(null);
    setBusy(true);
    try {
      const res = await fetch(`${API_BASE}/chat/confirm`, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          Authorization: `Bearer ${token}`,
        },
        body: JSON.stringify({
          session_id: sessionId,
          confirmed,
          confirm_high_value: pendingPreview.requires_high_value_confirm ? hvAck : false,
        }),
      });
      const body = await res.json().catch(() => ({}));
      if (!res.ok) {
        throw new Error(body?.message ?? body?.detail?.message ?? `Confirm failed (${res.status})`);
      }
      applyChatResponse(body as ChatResponse);
      await refreshCart(token);
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const canConfirm =
    pendingPreview !== null && (!pendingPreview.requires_high_value_confirm || hvAck);

  return (
    <div className="mx-auto flex w-full max-w-6xl flex-col gap-6 px-4 py-6">
      <header className="flex flex-wrap items-center justify-between gap-3 border-b border-zinc-200 pb-4 dark:border-zinc-800">
        <div>
          <h1 className="text-2xl font-semibold tracking-tight">Twiggy Genie Chat</h1>
          <p className="text-sm text-zinc-600 dark:text-zinc-400">
            LangGraph agent calling FastMCP tools. Only the Confirm button unlocks{" "}
            <code className="rounded bg-zinc-100 px-1 dark:bg-zinc-800">place_order</code>.
          </p>
        </div>
        <Link
          href="/"
          className="rounded-md border border-zinc-300 px-3 py-1.5 text-sm hover:bg-zinc-50 dark:border-zinc-700 dark:hover:bg-zinc-900"
        >
          ← Restaurants
        </Link>
      </header>

      <ServerStatusBanner />

      <section className="flex flex-wrap items-end gap-3 rounded-lg border border-zinc-200 bg-zinc-50 p-4 dark:border-zinc-800 dark:bg-zinc-900/50">
        <label className="flex flex-col gap-1 text-xs font-medium text-zinc-600 dark:text-zinc-400">
          Diet
          <select
            value={diet}
            onChange={(e) => setDiet(e.target.value as typeof diet)}
            className="rounded border border-zinc-300 bg-white px-2.5 py-1.5 text-sm text-zinc-900 dark:border-zinc-700 dark:bg-zinc-900 dark:text-zinc-100"
          >
            <option value="veg">veg</option>
            <option value="jain">jain</option>
            <option value="eggetarian">eggetarian</option>
            <option value="nonveg">nonveg</option>
          </select>
        </label>
        <label className="flex flex-col gap-1 text-xs font-medium text-zinc-600 dark:text-zinc-400">
          City
          <select
            value={city}
            onChange={(e) => setCity(e.target.value)}
            className="rounded border border-zinc-300 bg-white px-2.5 py-1.5 text-sm text-zinc-900 dark:border-zinc-700 dark:bg-zinc-900 dark:text-zinc-100"
          >
            <option value="Bengaluru">Bengaluru</option>
            <option value="Chennai">Chennai</option>
            <option value="Delhi">Delhi</option>
            <option value="Hyderabad">Hyderabad</option>
            <option value="Mumbai">Mumbai</option>
            <option value="Pune">Pune</option>
          </select>
        </label>
        <label className="flex flex-col gap-1 text-xs font-medium text-zinc-600 dark:text-zinc-400">
          Allergens (comma-separated)
          <input
            type="text"
            value={allergensText}
            onChange={(e) => setAllergensText(e.target.value)}
            placeholder="e.g. peanut, dairy"
            className="w-44 rounded border border-zinc-300 bg-white px-2.5 py-1.5 text-sm text-zinc-900 dark:border-zinc-700 dark:bg-zinc-900 dark:text-zinc-100"
          />
        </label>
        <label className="flex flex-col gap-1 text-xs font-medium text-zinc-600 dark:text-zinc-400">
          Budget (₹)
          <input
            type="number"
            min={50}
            value={budget}
            onChange={(e) => setBudget(Number(e.target.value) || 500)}
            className="w-24 rounded border border-zinc-300 bg-white px-2.5 py-1.5 text-sm text-zinc-900 dark:border-zinc-700 dark:bg-zinc-900 dark:text-zinc-100"
          />
        </label>
        <button
          type="button"
          onClick={startFreshProfile}
          disabled={busy}
          className="rounded-md bg-zinc-900 px-3 py-1.5 text-sm font-medium text-white hover:bg-zinc-700 disabled:opacity-50 dark:bg-zinc-100 dark:text-zinc-900"
        >
          {token ? "New profile session" : "Start session"}
        </button>
        {token && (
          <span className="text-xs text-emerald-700 dark:text-emerald-400">
            Session active ({diet}, {city})
          </span>
        )}
      </section>

      {error && (
        <div
          role="alert"
          className="rounded-md border border-red-300 bg-red-50 px-4 py-3 text-sm text-red-800 dark:border-red-800 dark:bg-red-950 dark:text-red-200"
        >
          {error}
        </div>
      )}

      <div className="grid gap-6 lg:grid-cols-3">
        <div className="flex flex-col gap-4 lg:col-span-2">
          <div className="flex min-h-[340px] flex-col gap-3 rounded-lg border border-zinc-200 p-4 dark:border-zinc-800">
            {messages.length === 0 ? (
              <div className="my-auto text-center text-sm text-zinc-500">
                <p>Ask Genie what you want to eat.</p>
                <button
                  type="button"
                  onClick={() => sendMessage("veg biryani under ₹300")}
                  className="mt-3 rounded-full border border-zinc-300 px-3 py-1 text-xs hover:bg-zinc-100 dark:border-zinc-700 dark:hover:bg-zinc-800"
                >
                  Try: &ldquo;veg biryani under ₹300&rdquo;
                </button>
              </div>
            ) : (
              messages.map((msg, idx) => (
                <div
                  key={idx}
                  className={`max-w-[85%] rounded-lg px-3.5 py-2 text-sm whitespace-pre-wrap ${
                    msg.role === "user"
                      ? "self-end bg-zinc-900 text-white dark:bg-zinc-100 dark:text-zinc-900"
                      : "self-start bg-zinc-100 text-zinc-900 dark:bg-zinc-800 dark:text-zinc-100"
                  }`}
                >
                  {msg.content}
                </div>
              ))
            )}
            {busy && <p className="text-xs text-zinc-500">Working via MCP tools…</p>}
          </div>

          {pendingPreview && (
            <section
              aria-label="Order preview"
              className="rounded-lg border-2 border-amber-400 bg-amber-50 p-4 dark:border-amber-600 dark:bg-amber-950/30"
            >
              <div className="flex items-center justify-between">
                <h2 className="text-base font-semibold">Order Preview — Confirmation Required</h2>
                <span className="text-xs text-zinc-600 dark:text-zinc-400">
                  ETA {pendingPreview.eta_minutes} min
                </span>
              </div>
              <p className="mt-1 text-sm text-zinc-700 dark:text-zinc-300">
                {pendingPreview.restaurant_name} ({pendingPreview.restaurant_id}) ·{" "}
                {pendingPreview.delivery_address}
              </p>
              {pendingPreview.eta_breakdown && (
                <p className="mt-1 text-xs text-zinc-600 dark:text-zinc-400">
                  ETA breakdown: {pendingPreview.eta_breakdown.summary}
                </p>
              )}
              <ul className="mt-3 space-y-1 text-sm">
                {pendingPreview.items.map((item) => (
                  <li key={item.dish_id} className="flex justify-between">
                    <span>
                      {item.quantity} × {item.name}
                    </span>
                    <span className="tabular-nums">{formatInr(item.line_total_paise)}</span>
                  </li>
                ))}
              </ul>
              <div className="mt-3 flex justify-between border-t border-amber-300 pt-2 text-sm font-semibold dark:border-amber-700">
                <span>Total</span>
                <span className="tabular-nums">{formatInr(pendingPreview.total_paise)}</span>
              </div>
              <p className="mt-2 text-xs text-emerald-800 dark:text-emerald-300">
                Safety receipt: {pendingPreview.safety_receipt.checks_passed.join(" · ")}
              </p>
              {pendingPreview.warnings.length > 0 && (
                <ul className="mt-2 list-disc pl-5 text-xs text-amber-900 dark:text-amber-200">
                  {pendingPreview.warnings.map((w, i) => (
                    <li key={i}>{w}</li>
                  ))}
                </ul>
              )}
              {pendingPreview.requires_high_value_confirm && (
                <label className="mt-3 flex items-center gap-2 text-xs font-medium">
                  <input
                    type="checkbox"
                    checked={hvAck}
                    onChange={(e) => setHvAck(e.target.checked)}
                  />
                  I explicitly confirm placing this high-value order (over ₹2,000).
                </label>
              )}
              <div className="mt-4 flex gap-3">
                <button
                  type="button"
                  disabled={!canConfirm || busy}
                  onClick={() => handleConfirm(true)}
                  className="rounded-md bg-emerald-700 px-4 py-2 text-sm font-medium text-white hover:bg-emerald-600 disabled:opacity-50"
                >
                  Confirm &amp; Place Order
                </button>
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => handleConfirm(false)}
                  className="rounded-md border border-zinc-400 px-4 py-2 text-sm hover:bg-white/60 dark:border-zinc-600"
                >
                  Cancel
                </button>
              </div>
            </section>
          )}

          {placedOrder && (
            <section className="rounded-lg border border-emerald-400 bg-emerald-50 p-4 text-sm dark:border-emerald-700 dark:bg-emerald-950/30">
              <p className="font-semibold text-emerald-900 dark:text-emerald-200">
                Order placed — {placedOrder.status}
              </p>
              <p className="mt-1 font-mono text-xs">{placedOrder.order_id}</p>
              <p className="mt-1">
                {placedOrder.restaurant_name} · {formatInr(placedOrder.total_paise)} · ETA{" "}
                {placedOrder.eta_minutes} min
              </p>
            </section>
          )}

          <form
            onSubmit={(e) => {
              e.preventDefault();
              void sendMessage();
            }}
            className="flex gap-2"
          >
            <input
              type="text"
              value={input}
              onChange={(e) => setInput(e.target.value)}
              placeholder='e.g. "veg biryani under ₹300"'
              aria-label="Message Genie"
              className="flex-1 rounded-md border border-zinc-300 bg-white px-3 py-2 text-sm dark:border-zinc-700 dark:bg-zinc-900"
            />
            <button
              type="submit"
              disabled={busy || !input.trim()}
              className="rounded-md bg-zinc-900 px-4 py-2 text-sm font-medium text-white hover:bg-zinc-700 disabled:opacity-50 dark:bg-zinc-100 dark:text-zinc-900"
            >
              Send
            </button>
          </form>

          <section className="rounded-lg border border-zinc-200 p-4 dark:border-zinc-800">
            <h2 className="text-sm font-semibold">Tool Calls (via MCP)</h2>
            {toolTrace.length === 0 ? (
              <p className="mt-2 text-xs text-zinc-500">No tool calls yet.</p>
            ) : (
              <ol className="mt-2 space-y-2 text-xs">
                {toolTrace.map((step, i) => (
                  <li
                    key={i}
                    className="rounded border border-zinc-200 bg-zinc-50 p-2 dark:border-zinc-800 dark:bg-zinc-900/60"
                  >
                    <div className="flex items-center justify-between gap-2">
                      <span className="font-mono font-semibold">{step.name}</span>
                      <span className="text-zinc-500">
                        {step.status} · {step.duration_ms.toFixed(1)} ms
                      </span>
                    </div>
                    <p className="mt-1 text-zinc-700 dark:text-zinc-300">{step.summary}</p>
                    <p className="mt-0.5 truncate font-mono text-[11px] text-zinc-500">
                      args: {JSON.stringify(step.args)}
                    </p>
                  </li>
                ))}
              </ol>
            )}
          </section>
        </div>

        <aside className="flex flex-col gap-4">
          <section className="rounded-lg border border-zinc-200 p-4 dark:border-zinc-800">
            <h2 className="text-sm font-semibold">Live Cart (Server State)</h2>
            {cart.items.length === 0 ? (
              <p className="mt-2 text-xs text-zinc-500">Cart is empty.</p>
            ) : (
              <>
                <p className="mt-1 text-xs text-zinc-600 dark:text-zinc-400">
                  {cart.restaurant_name} ({cart.restaurant_id})
                </p>
                <ul className="mt-3 space-y-2 text-sm">
                  {cart.items.map((item) => (
                    <li key={item.dish_id} className="flex justify-between gap-2">
                      <span>
                        {item.quantity} × {item.name}
                      </span>
                      <span className="tabular-nums">{formatInr(item.line_total_paise)}</span>
                    </li>
                  ))}
                </ul>
                <div className="mt-3 flex justify-between border-t border-zinc-200 pt-2 text-sm font-semibold dark:border-zinc-800">
                  <span>Subtotal</span>
                  <span className="tabular-nums">{formatInr(cart.subtotal_paise)}</span>
                </div>
              </>
            )}
          </section>
        </aside>
      </div>
    </div>
  );
}
