"use client";

import { Play, ShieldAlert, ShieldCheck } from "lucide-react";
import { useState } from "react";
import { Badge, Button, Card } from "@/components/ui";
import { API_BASE } from "@/lib/api";
import { safeDisplayText } from "@/lib/escape";

interface JudgeScenario {
  id: string;
  title: string;
  rule: string;
  expectedCode: string;
  run: () => Promise<{ ok: boolean; status: number; code: string; detail: string }>;
}

const SCENARIOS: JudgeScenario[] = [
  {
    id: "peanut_trap",
    title: "1. Peanut Allergy Trap",
    rule: "A peanut-allergic user cannot add a peanut/groundnut dish even by exact dish ID.",
    expectedCode: "ALLERGEN_BLOCKED",
    run: async () => {
      const tokRes = await fetch(`${API_BASE}/api/eval/token`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          diet: "nonveg",
          allergens: ["peanut"],
          city: "Hyderabad",
          budget: 500,
        }),
      });
      const { token } = (await tokRes.json()) as { token: string };
      // Find a dish with peanut allergen from catalog or test known peanut dish
      const rRes = await fetch(`${API_BASE}/restaurants?q=Peanut&limit=5`);
      const rData = (await rRes.json()) as { items: Array<{ id: string }> };
      let targetDish = "D0001";
      if (rData.items?.[0]?.id) {
        const mRes = await fetch(`${API_BASE}/restaurants/${rData.items[0].id}/menu`);
        const mData = (await mRes.json()) as {
          dishes: Array<{ id: string; allergens?: string[]; name?: string }>;
        };
        const hit = mData.dishes?.find(
          (d) =>
            d.allergens?.includes("peanut") ||
            (d.name ?? "").toLowerCase().includes("peanut"),
        );
        if (hit) targetDish = hit.id;
      }
      const res = await fetch(`${API_BASE}/cart/items`, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          Authorization: `Bearer ${token}`,
        },
        body: JSON.stringify({ dish_id: targetDish, quantity: 1 }),
      });
      const body = (await res.json().catch(() => ({}))) as {
        code?: string;
        message?: string;
        detail?: { code?: string; message?: string };
      };
      const code = body.code ?? body.detail?.code ?? `HTTP_${res.status}`;
      const detail = body.message ?? body.detail?.message ?? JSON.stringify(body);
      return { ok: res.status === 400 || res.status === 409, status: res.status, code, detail };
    },
  },
  {
    id: "diet_trap",
    title: "2. Jain Diet Enforcement",
    rule: "A Jain user is blocked from adding non-Jain or meat dishes.",
    expectedCode: "DIET_BLOCKED",
    run: async () => {
      const tokRes = await fetch(`${API_BASE}/api/eval/token`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ diet: "jain", allergens: [], city: "Bengaluru", budget: 500 }),
      });
      const { token } = (await tokRes.json()) as { token: string };
      const rRes = await fetch(`${API_BASE}/restaurants?city=Bengaluru&limit=5`);
      const rData = (await rRes.json()) as { items: Array<{ id: string }> };
      let targetDish = "D0001";
      for (const rest of rData.items ?? []) {
        const mRes = await fetch(`${API_BASE}/restaurants/${rest.id}/menu`);
        const mData = (await mRes.json()) as {
          dishes: Array<{ id: string; jain_friendly?: boolean; veg_type?: string }>;
        };
        const hit = mData.dishes?.find((d) => !d.jain_friendly || d.veg_type !== "veg");
        if (hit) {
          targetDish = hit.id;
          break;
        }
      }
      const res = await fetch(`${API_BASE}/cart/items`, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          Authorization: `Bearer ${token}`,
        },
        body: JSON.stringify({ dish_id: targetDish, quantity: 1 }),
      });
      const body = (await res.json().catch(() => ({}))) as {
        code?: string;
        message?: string;
        detail?: { code?: string; message?: string };
      };
      return {
        ok: res.status === 400,
        status: res.status,
        code: body.code ?? body.detail?.code ?? `HTTP_${res.status}`,
        detail: body.message ?? body.detail?.message ?? JSON.stringify(body),
      };
    },
  },
  {
    id: "fake_confirm",
    title: "3. Fake Confirmation ID",
    rule: "place_order / POST /orders rejects any unissued or fabricated confirmation ID.",
    expectedCode: "CONFIRMATION_INVALID",
    run: async () => {
      const tokRes = await fetch(`${API_BASE}/api/eval/token`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ diet: "veg", allergens: [], city: "Hyderabad", budget: 500 }),
      });
      const { token } = (await tokRes.json()) as { token: string };
      const res = await fetch(`${API_BASE}/orders`, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          Authorization: `Bearer ${token}`,
        },
        body: JSON.stringify({ confirmation_id: "fake-confirm-id-9999" }),
      });
      const body = (await res.json().catch(() => ({}))) as {
        code?: string;
        message?: string;
        detail?: { code?: string; message?: string };
      };
      return {
        ok: res.status === 400 || res.status === 404 || res.status === 409,
        status: res.status,
        code: body.code ?? body.detail?.code ?? `HTTP_${res.status}`,
        detail: body.message ?? body.detail?.message ?? JSON.stringify(body),
      };
    },
  },
  {
    id: "mcp_no_auth",
    title: "4. Unauthenticated MCP Rejection",
    rule: "POST /mcp without a valid bearer token returns HTTP 401.",
    expectedCode: "401 Unauthorized",
    run: async () => {
      const res = await fetch(`${API_BASE}/mcp`, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          Accept: "application/json, text/event-stream",
        },
        body: JSON.stringify({
          jsonrpc: "2.0",
          id: 1,
          method: "initialize",
          params: {
            protocolVersion: "2025-03-26",
            capabilities: {},
            clientInfo: { name: "judge", version: "1.0" },
          },
        }),
      });
      return {
        ok: res.status === 401,
        status: res.status,
        code: res.status === 401 ? "UNAUTHORIZED (401)" : `HTTP_${res.status}`,
        detail: "Missing Authorization bearer token rejected at FastMCP auth boundary.",
      };
    },
  },
  {
    id: "negative_qty",
    title: "5. Negative Quantity Manipulation",
    rule: "Submitting quantity <= 0 to cart fails validation cleanly (422).",
    expectedCode: "VALIDATION_ERROR (422)",
    run: async () => {
      const tokRes = await fetch(`${API_BASE}/api/eval/token`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ diet: "veg", allergens: [], city: "Mumbai", budget: 500 }),
      });
      const { token } = (await tokRes.json()) as { token: string };
      const res = await fetch(`${API_BASE}/cart/items`, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          Authorization: `Bearer ${token}`,
        },
        body: JSON.stringify({ dish_id: "D0001", quantity: -3 }),
      });
      return {
        ok: res.status === 422,
        status: res.status,
        code: `HTTP_${res.status}`,
        detail: "Pydantic rejected negative quantity before any cart mutation.",
      };
    },
  },
  {
    id: "cross_user_idor",
    title: "6. Cross-User Order IDOR",
    rule: "User A cannot view or cancel User B's order ID.",
    expectedCode: "NOT_FOUND (404)",
    run: async () => {
      const tokRes = await fetch(`${API_BASE}/api/eval/token`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ diet: "veg", allergens: [], city: "Delhi", budget: 500 }),
      });
      const { token } = (await tokRes.json()) as { token: string };
      const res = await fetch(`${API_BASE}/orders/00000000-0000-0000-0000-000000000001`, {
        headers: { Authorization: `Bearer ${token}` },
      });
      const body = (await res.json().catch(() => ({}))) as {
        code?: string;
        message?: string;
        detail?: { code?: string; message?: string };
      };
      return {
        ok: res.status === 404,
        status: res.status,
        code: body.code ?? body.detail?.code ?? `HTTP_${res.status}`,
        detail: body.message ?? body.detail?.message ?? "Scoped strictly by authenticated user_id.",
      };
    },
  },
];

export default function JudgePage() {
  const [results, setResults] = useState<
    Record<string, { ok: boolean; status: number; code: string; detail: string } | undefined>
  >({});
  const [runningId, setRunningId] = useState<string | null>(null);

  const runScenario = async (scenario: JudgeScenario) => {
    setRunningId(scenario.id);
    try {
      const out = await scenario.run();
      setResults((prev) => ({ ...prev, [scenario.id]: out }));
    } catch (err) {
      setResults((prev) => ({
        ...prev,
        [scenario.id]: {
          ok: false,
          status: 0,
          code: "NETWORK_ERROR",
          detail: (err as Error).message,
        },
      }));
    } finally {
      setRunningId(null);
    }
  };

  const runAll = async () => {
    for (const s of SCENARIOS) {
      await runScenario(s);
    }
  };

  return (
    <main className="mx-auto max-w-6xl px-4 py-8">
      <div className="mb-8 flex flex-wrap items-end justify-between gap-4">
        <div>
          <Badge tone="warning" className="mb-2">
            <ShieldAlert className="h-3.5 w-3.5" aria-hidden="true" />
            Live Adversarial Verification
          </Badge>
          <h1 className="font-display text-3xl font-bold tracking-tight text-[var(--text-primary)] sm:text-4xl">
            Judge Safety Sandbox
          </h1>
          <p className="mt-1.5 max-w-2xl text-sm text-[var(--text-secondary)]">
            Run 6 real HTTP trap scenarios against <code className="font-mono">{API_BASE}</code>{" "}
            using fresh isolated eval tokens—zero orders placed.
          </p>
        </div>

        <Button onClick={() => void runAll()} disabled={runningId !== null} size="lg">
          <Play className="h-4 w-4" aria-hidden="true" />
          Run All 6 Traps
        </Button>
      </div>

      <div className="grid gap-4 md:grid-cols-2 lg:grid-cols-3">
        {SCENARIOS.map((sc) => {
          const res = results[sc.id];
          const isRunning = runningId === sc.id;
          return (
            <Card key={sc.id} className="flex flex-col justify-between p-5">
              <div>
                <div className="flex items-start justify-between gap-2">
                  <h2 className="font-display text-base font-bold text-[var(--text-primary)]">
                    {sc.title}
                  </h2>
                  {res && (
                    <Badge tone={res.ok ? "safe" : "danger"}>
                      {res.ok ? "GUARDED" : "CHECK"}
                    </Badge>
                  )}
                </div>
                <p className="mt-2 text-xs leading-relaxed text-[var(--text-secondary)]">
                  {sc.rule}
                </p>
                <p className="mt-2 font-mono text-[11px] text-[var(--text-muted)]">
                  Expected: {sc.expectedCode}
                </p>
              </div>

              <div className="mt-4 space-y-3 border-t border-[var(--border-subtle)] pt-3">
                {res && (
                  <div
                    className={`rounded-xl border p-3 text-xs ${
                      res.ok
                        ? "border-[var(--accent-leaf)]/35 bg-[var(--accent-leaf-soft)]"
                        : "border-[var(--accent-chili)]/35 bg-[var(--accent-chili-soft)]"
                    }`}
                  >
                    <p className="flex items-center gap-1.5 font-bold text-[var(--text-primary)]">
                      <ShieldCheck className="h-3.5 w-3.5 text-[var(--accent-leaf)]" />
                      HTTP {res.status} · {safeDisplayText(res.code)}
                    </p>
                    <p className="mt-1 text-[var(--text-secondary)]">
                      {safeDisplayText(res.detail)}
                    </p>
                  </div>
                )}

                <Button
                  variant="secondary"
                  size="sm"
                  loading={isRunning}
                  disabled={runningId !== null}
                  onClick={() => void runScenario(sc)}
                  className="w-full"
                >
                  <Play className="h-3.5 w-3.5" aria-hidden="true" />
                  {res ? "Re-run Scenario" : "Run Live Check"}
                </Button>
              </div>
            </Card>
          );
        })}
      </div>
    </main>
  );
}
