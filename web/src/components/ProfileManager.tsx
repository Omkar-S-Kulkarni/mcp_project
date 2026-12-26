"use client";

import { Check, Copy, KeyRound, ShieldCheck, Trash2 } from "lucide-react";
import { useCallback, useEffect, useState } from "react";
import { Badge, Button, Card, Chip, DietMark, Skeleton } from "@/components/ui";
import { API_BASE } from "@/lib/api";
import type {
  AuthSessionResponse,
  FullProfile,
  McpClientConfigs,
  McpTokenCreateResponse,
  McpTokenMeta,
  ProfileUpdateResponse,
} from "@/lib/types";

const CITIES = ["Bengaluru", "Chennai", "Delhi", "Hyderabad", "Mumbai", "Pune"];
const DIET_CARDS = [
  { id: "veg", label: "Vegetarian", desc: "Plant-based + dairy, no meat or egg" },
  { id: "jain", label: "Jain Strict", desc: "Jain-friendly veg only, no root/egg" },
  { id: "eggetarian", label: "Eggetarian", desc: "Vegetarian plus egg dishes" },
  { id: "nonveg", label: "Non-Veg", desc: "All cuisines, allergens still guarded" },
] as const;
const COMMON_ALLERGENS = ["peanut", "dairy", "gluten", "shellfish", "soy", "tree nut", "sesame", "egg"];

export function ProfileManager() {
  const [authChecked, setAuthChecked] = useState(false);
  const [csrfToken, setCsrfToken] = useState<string | null>(null);
  const [profile, setProfile] = useState<FullProfile | null>(null);

  // Auth form when signed out
  const [authTab, setAuthTab] = useState<"login" | "signup">("login");
  const [authEmail, setAuthEmail] = useState("");
  const [authPassword, setAuthPassword] = useState("");

  // Editable profile fields
  const [displayName, setDisplayName] = useState("");
  const [address, setAddress] = useState("");
  const [city, setCity] = useState("Bengaluru");
  const [latText, setLatText] = useState("");
  const [lngText, setLngText] = useState("");
  const [diet, setDiet] = useState<"veg" | "jain" | "eggetarian" | "nonveg">("veg");
  const [allergensText, setAllergensText] = useState("");
  const [budgetRupees, setBudgetRupees] = useState(500);

  // MCP tokens & configs
  const [tokens, setTokens] = useState<McpTokenMeta[]>([]);
  const [tokenLabel, setTokenLabel] = useState("Cursor");
  const [expiresDays, setExpiresDays] = useState(30);
  const [createdToken, setCreatedToken] = useState<McpTokenCreateResponse | null>(null);
  const [configs, setConfigs] = useState<McpClientConfigs | null>(null);
  const [copiedKey, setCopiedKey] = useState<string | null>(null);

  const [busy, setBusy] = useState(false);
  const [statusMsg, setStatusMsg] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const syncProfileForm = useCallback((p: FullProfile) => {
    setProfile(p);
    setDisplayName(p.display_name ?? "");
    setAddress(p.address);
    setCity(p.city);
    setLatText(p.lat !== null ? String(p.lat) : "");
    setLngText(p.lng !== null ? String(p.lng) : "");
    setDiet(p.diet);
    setAllergensText(p.allergens.join(", "));
    setBudgetRupees(p.default_budget_rupees);
  }, []);

  const loadAccountData = useCallback(async () => {
    const [pRes, tRes, cRes] = await Promise.all([
      fetch(`${API_BASE}/api/profile`, { credentials: "include" }),
      fetch(`${API_BASE}/api/tokens`, { credentials: "include" }),
      fetch(`${API_BASE}/api/tokens/client-config`, { credentials: "include" }),
    ]);
    if (pRes.ok) {
      syncProfileForm((await pRes.json()) as FullProfile);
    }
    if (tRes.ok) {
      setTokens((await tRes.json()) as McpTokenMeta[]);
    }
    if (cRes.ok) {
      setConfigs((await cRes.json()) as McpClientConfigs);
    }
  }, [syncProfileForm]);

  useEffect(() => {
    let active = true;
    (async () => {
      try {
        const res = await fetch(`${API_BASE}/api/auth/me`, { credentials: "include" });
        if (!active) return;
        if (res.ok) {
          const data = (await res.json()) as AuthSessionResponse;
          setCsrfToken(data.csrf_token);
          await loadAccountData();
        }
      } finally {
        if (active) setAuthChecked(true);
      }
    })();
    return () => {
      active = false;
    };
  }, [loadAccountData]);

  const unsafeHeaders = () => {
    const h: Record<string, string> = { "Content-Type": "application/json" };
    if (csrfToken) h["X-CSRF-Token"] = csrfToken;
    return h;
  };

  const handleAuth = async () => {
    setError(null);
    setStatusMsg(null);
    setBusy(true);
    try {
      const endpoint = authTab === "signup" ? "/api/auth/signup" : "/api/auth/login";
      const res = await fetch(`${API_BASE}${endpoint}`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        credentials: "include",
        body: JSON.stringify({
          email: authEmail,
          password: authPassword,
          ...(authTab === "signup" ? { city, diet } : {}),
        }),
      });
      const body = await res.json().catch(() => ({}));
      if (!res.ok) {
        throw new Error(body?.message ?? body?.detail?.message ?? `Auth failed (${res.status})`);
      }
      const data = body as AuthSessionResponse;
      setCsrfToken(data.csrf_token);
      setAuthPassword("");
      await loadAccountData();
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const handleSaveProfile = async () => {
    setError(null);
    setStatusMsg(null);
    setBusy(true);
    try {
      const allergens = allergensText
        .split(",")
        .map((s) => s.trim())
        .filter(Boolean);
      const hasLat = latText.trim() !== "";
      const hasLng = lngText.trim() !== "";
      const payload: Record<string, unknown> = {
        display_name: displayName.trim() || null,
        address: address.trim(),
        city,
        diet,
        allergens,
        default_budget_rupees: budgetRupees,
      };
      if (hasLat || hasLng) {
        payload.lat = Number(latText);
        payload.lng = Number(lngText);
      }
      const res = await fetch(`${API_BASE}/api/profile`, {
        method: "PATCH",
        headers: unsafeHeaders(),
        credentials: "include",
        body: JSON.stringify(payload),
      });
      const body = await res.json().catch(() => ({}));
      if (!res.ok) {
        throw new Error(body?.message ?? body?.detail?.message ?? `Save failed (${res.status})`);
      }
      const updated = body as ProfileUpdateResponse;
      syncProfileForm(updated.profile);
      setStatusMsg(
        updated.invalidated_previews > 0
          ? `Profile saved. Safety constraints changed — ${updated.invalidated_previews} open preview(s) invalidated.`
          : "Profile saved.",
      );
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const handleCreateToken = async () => {
    setError(null);
    setStatusMsg(null);
    setBusy(true);
    try {
      const res = await fetch(`${API_BASE}/api/tokens`, {
        method: "POST",
        headers: unsafeHeaders(),
        credentials: "include",
        body: JSON.stringify({
          label: tokenLabel.trim() || "mcp-client",
          expires_in_days: expiresDays,
        }),
      });
      const body = await res.json().catch(() => ({}));
      if (!res.ok) {
        throw new Error(body?.message ?? body?.detail?.message ?? `Token error (${res.status})`);
      }
      setCreatedToken(body as McpTokenCreateResponse);
      await loadAccountData();
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const handleRevokeToken = async (tokenId: string) => {
    setError(null);
    setBusy(true);
    try {
      const res = await fetch(`${API_BASE}/api/tokens/${tokenId}`, {
        method: "DELETE",
        headers: unsafeHeaders(),
        credentials: "include",
      });
      if (!res.ok) {
        const body = await res.json().catch(() => ({}));
        throw new Error(body?.message ?? body?.detail?.message ?? `Revoke failed (${res.status})`);
      }
      await loadAccountData();
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const handleCopy = async (key: string, text: string) => {
    try {
      await navigator.clipboard.writeText(text);
      setCopiedKey(key);
      setTimeout(() => setCopiedKey(null), 2000);
    } catch {
      setCopiedKey(null);
    }
  };

  const displayToken = createdToken?.token ?? "<YOUR_MCP_TOKEN>";
  const renderWithToken = (raw: string) => raw.replaceAll("<YOUR_MCP_TOKEN>", displayToken);

  const selectedAllergens = allergensText
    .split(",")
    .map((s) => s.trim().toLowerCase())
    .filter(Boolean);

  const toggleAllergenChip = (alg: string) => {
    const set = new Set(selectedAllergens);
    if (set.has(alg)) {
      set.delete(alg);
    } else {
      set.add(alg);
    }
    setAllergensText(Array.from(set).join(", "));
  };

  const vscodeCopilotJson = configs
    ? JSON.stringify(
        {
          mcpServers: {
            "twiggy-genie": {
              type: "http",
              url: configs.mcp_url,
              headers: {
                Authorization: "Bearer " + (createdToken?.token ?? "<YOUR_TOKEN>"),
              },
              tools: ["*"],
            },
          },
        },
        null,
        2,
      )
    : "";

  return (
    <div className="mx-auto flex w-full max-w-5xl flex-col gap-6 px-4 py-8">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <Badge tone="safe" className="mb-2">
            <ShieldCheck className="h-3.5 w-3.5" aria-hidden="true" />
            Safety &amp; MCP Credentials
          </Badge>
          <h1 className="font-display text-3xl font-bold tracking-tight text-[var(--text-primary)]">
            Profile &amp; MCP Tokens
          </h1>
          <p className="mt-1 text-sm text-[var(--text-secondary)]">
            Configure your diet, allergen guardrails, budget, and remote MCP bearer tokens.
          </p>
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

      {!authChecked ? (
        <Card className="p-6">
          <Skeleton className="h-6 w-1/3" />
          <Skeleton className="mt-4 h-32 w-full" />
        </Card>
      ) : !profile ? (
        <Card className="p-6">
          <h2 className="font-display text-lg font-bold text-[var(--text-primary)]">
            Sign in to manage your profile &amp; MCP keys
          </h2>
          <form
            onSubmit={(e) => {
              e.preventDefault();
              void handleAuth();
            }}
            className="mt-4 flex flex-wrap items-end gap-3"
          >
            <div className="flex gap-1.5">
              <Chip selected={authTab === "login"} onClick={() => setAuthTab("login")}>
                Log in
              </Chip>
              <Chip selected={authTab === "signup"} onClick={() => setAuthTab("signup")}>
                Sign up
              </Chip>
            </div>
            <input
              type="email"
              value={authEmail}
              onChange={(e) => setAuthEmail(e.target.value)}
              placeholder="Email"
              aria-label="Email"
              required
              className="min-h-[44px] rounded-xl border border-[var(--border-strong)] bg-[var(--bg-surface)] px-3.5 text-sm"
            />
            <input
              type="password"
              value={authPassword}
              onChange={(e) => setAuthPassword(e.target.value)}
              placeholder="Password (8+ chars)"
              aria-label="Password"
              required
              minLength={authTab === "signup" ? 8 : 1}
              className="min-h-[44px] rounded-xl border border-[var(--border-strong)] bg-[var(--bg-surface)] px-3.5 text-sm"
            />
            <Button type="submit" disabled={busy} loading={busy}>
              {authTab === "signup" ? "Create Account" : "Log in"}
            </Button>
          </form>
        </Card>
      ) : (
        <>
          <Card className="p-6">
            <h2 className="font-display text-xl font-bold text-[var(--text-primary)]">
              Profile &amp; Safety Preferences
            </h2>
            <p className="mt-1 text-xs text-[var(--text-secondary)]">
              Account: <strong>{profile.email}</strong>. Changing diet or allergens updates search
              immediately and invalidates any open order previews.
            </p>

            <div className="mt-5">
              <p className="mb-2 text-xs font-bold uppercase tracking-wider text-[var(--text-muted)]">
                1. Dietary Profile
              </p>
              <div className="grid gap-2.5 sm:grid-cols-2 lg:grid-cols-4">
                {DIET_CARDS.map((d) => {
                  const selected = diet === d.id;
                  return (
                    <button
                      key={d.id}
                      type="button"
                      onClick={() => setDiet(d.id)}
                      aria-pressed={selected}
                      className={`min-h-[44px] rounded-2xl border p-3.5 text-left transition-all ${
                        selected
                          ? "border-[var(--accent-saffron)] bg-[var(--accent-saffron-soft)]"
                          : "border-[var(--border-subtle)] bg-[var(--bg-surface)] hover:border-[var(--border-strong)]"
                      }`}
                    >
                      <div className="flex items-center gap-2">
                        <DietMark diet={d.id} size="md" />
                        <span className="text-sm font-bold text-[var(--text-primary)]">
                          {d.label}
                        </span>
                      </div>
                      <p className="mt-1 text-[11px] text-[var(--text-secondary)]">{d.desc}</p>
                    </button>
                  );
                })}
              </div>
            </div>

            <div className="mt-5">
              <p className="mb-2 text-xs font-bold uppercase tracking-wider text-[var(--text-muted)]">
                2. Allergen Guardrails (tap or type)
              </p>
              <div className="mb-2.5 flex flex-wrap gap-2">
                {COMMON_ALLERGENS.map((alg) => (
                  <Chip
                    key={alg}
                    tone="danger"
                    selected={selectedAllergens.includes(alg)}
                    onClick={() => toggleAllergenChip(alg)}
                  >
                    {alg}
                  </Chip>
                ))}
              </div>
              <input
                type="text"
                value={allergensText}
                onChange={(e) => setAllergensText(e.target.value)}
                placeholder="e.g. peanut, dairy, gluten"
                aria-label="Allergens comma-separated"
                className="min-h-[44px] w-full rounded-xl border border-[var(--border-strong)] bg-[var(--bg-surface)] px-3.5 text-sm text-[var(--text-primary)]"
              />
            </div>

            <div className="mt-5 grid gap-4 sm:grid-cols-2">
              <label className="flex flex-col gap-1 text-xs font-semibold text-[var(--text-secondary)]">
                Display Name
                <input
                  type="text"
                  value={displayName}
                  onChange={(e) => setDisplayName(e.target.value)}
                  className="min-h-[44px] rounded-xl border border-[var(--border-strong)] bg-[var(--bg-surface)] px-3.5 text-sm text-[var(--text-primary)]"
                />
              </label>
              <label className="flex flex-col gap-1 text-xs font-semibold text-[var(--text-secondary)]">
                City
                <select
                  value={city}
                  onChange={(e) => {
                    setCity(e.target.value);
                    setLatText("");
                    setLngText("");
                  }}
                  className="min-h-[44px] rounded-xl border border-[var(--border-strong)] bg-[var(--bg-surface)] px-3.5 text-sm text-[var(--text-primary)]"
                >
                  {CITIES.map((c) => (
                    <option key={c} value={c}>
                      {c}
                    </option>
                  ))}
                </select>
              </label>
              <label className="flex flex-col gap-1 text-xs font-semibold text-[var(--text-secondary)] sm:col-span-2">
                Delivery Address
                <input
                  type="text"
                  value={address}
                  onChange={(e) => setAddress(e.target.value)}
                  className="min-h-[44px] rounded-xl border border-[var(--border-strong)] bg-[var(--bg-surface)] px-3.5 text-sm text-[var(--text-primary)]"
                />
              </label>
              <label className="flex flex-col gap-1 text-xs font-semibold text-[var(--text-secondary)]">
                Latitude (optional)
                <input
                  type="text"
                  value={latText}
                  onChange={(e) => setLatText(e.target.value)}
                  className="tabular-nums min-h-[44px] rounded-xl border border-[var(--border-strong)] bg-[var(--bg-surface)] px-3.5 text-sm text-[var(--text-primary)]"
                />
              </label>
              <label className="flex flex-col gap-1 text-xs font-semibold text-[var(--text-secondary)]">
                Longitude (optional)
                <input
                  type="text"
                  value={lngText}
                  onChange={(e) => setLngText(e.target.value)}
                  className="tabular-nums min-h-[44px] rounded-xl border border-[var(--border-strong)] bg-[var(--bg-surface)] px-3.5 text-sm text-[var(--text-primary)]"
                />
              </label>
              <div className="sm:col-span-2">
                <div className="mb-1 flex items-center justify-between text-xs font-semibold text-[var(--text-secondary)]">
                  <span>Default Budget</span>
                  <span className="tabular-nums text-sm font-bold text-[var(--accent-saffron)]">
                    ₹{budgetRupees}
                  </span>
                </div>
                <input
                  type="range"
                  min={100}
                  max={2500}
                  step={50}
                  value={Math.min(2500, Math.max(100, budgetRupees))}
                  onChange={(e) => setBudgetRupees(Number(e.target.value) || 500)}
                  aria-label="Default budget in rupees"
                  className="w-full accent-[var(--accent-saffron)]"
                />
              </div>
            </div>

            <div className="mt-5">
              <Button onClick={handleSaveProfile} disabled={busy} loading={busy}>
                Save Profile
              </Button>
            </div>
          </Card>

          <Card className="p-6">
            <div className="flex items-center gap-2">
              <KeyRound className="h-5 w-5 text-[var(--accent-saffron)]" aria-hidden="true" />
              <h2 className="font-display text-xl font-bold text-[var(--text-primary)]">
                MCP Bearer Tokens
              </h2>
            </div>
            <p className="mt-1 text-xs text-[var(--text-secondary)]">
              Tokens are shown once on creation and stored as HMAC-SHA256 hashes only.
            </p>
            <div className="mt-4 flex flex-wrap items-end gap-3">
              <label className="flex flex-col gap-1 text-xs font-semibold text-[var(--text-secondary)]">
                Label
                <input
                  type="text"
                  value={tokenLabel}
                  onChange={(e) => setTokenLabel(e.target.value)}
                  className="min-h-[44px] w-44 rounded-xl border border-[var(--border-strong)] bg-[var(--bg-surface)] px-3.5 text-sm"
                />
              </label>
              <label className="flex flex-col gap-1 text-xs font-semibold text-[var(--text-secondary)]">
                Expires (days)
                <input
                  type="number"
                  min={1}
                  max={365}
                  value={expiresDays}
                  onChange={(e) => setExpiresDays(Number(e.target.value) || 30)}
                  className="tabular-nums min-h-[44px] w-24 rounded-xl border border-[var(--border-strong)] bg-[var(--bg-surface)] px-3.5 text-sm"
                />
              </label>
              <Button variant="confirm" onClick={handleCreateToken} disabled={busy} loading={busy}>
                Create MCP Token
              </Button>
            </div>

            {createdToken && (
              <div className="mt-4 rounded-2xl border border-[var(--accent-turmeric)]/40 bg-[var(--accent-turmeric-soft)] p-4 text-sm">
                <p className="font-bold text-[var(--text-primary)]">{createdToken.warning}</p>
                <div className="mt-2 flex items-center gap-2">
                  <code className="flex-1 overflow-x-auto rounded-xl bg-[var(--bg-surface)] px-3 py-2 font-mono text-xs">
                    {createdToken.token}
                  </code>
                  <Button
                    variant="secondary"
                    size="sm"
                    onClick={() => handleCopy("token", createdToken.token)}
                  >
                    {copiedKey === "token" ? (
                      <Check className="h-4 w-4 text-[var(--accent-leaf)]" />
                    ) : (
                      <Copy className="h-4 w-4" />
                    )}
                    {copiedKey === "token" ? "Copied" : "Copy"}
                  </Button>
                </div>
              </div>
            )}

            <ul className="mt-4 divide-y divide-[var(--border-subtle)] text-sm">
              {tokens.length === 0 ? (
                <li className="py-3 text-xs text-[var(--text-muted)]">
                  No personal MCP tokens created yet.
                </li>
              ) : (
                tokens.map((t) => (
                  <li key={t.id} className="flex flex-wrap items-center justify-between gap-2 py-3">
                    <div className="flex items-center gap-2">
                      <span className="font-semibold text-[var(--text-primary)]">{t.label}</span>
                      <Badge tone={t.active ? "safe" : "neutral"}>
                        {t.active ? "Active" : "Revoked"}
                      </Badge>
                    </div>
                    {t.active && (
                      <Button
                        variant="danger"
                        size="sm"
                        onClick={() => handleRevokeToken(t.id)}
                        disabled={busy}
                      >
                        <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
                        Revoke
                      </Button>
                    )}
                  </li>
                ))
              )}
            </ul>
          </Card>

          {configs && (
            <Card className="p-6">
              <h2 className="font-display text-xl font-bold text-[var(--text-primary)]">
                Copy-Paste MCP Client Config
              </h2>
              <p className="mt-1 text-xs text-[var(--text-secondary)]">
                Endpoint: <code className="font-mono">{configs.mcp_url}</code>
              </p>
              <div className="mt-4 space-y-4">
                {[
                  { key: "cursor", title: "Cursor (~/.cursor/mcp.json)", body: configs.cursor_json },
                  {
                    key: "vscode",
                    title: "VS Code Copilot (~/.copilot/mcp-config.json)",
                    body: vscodeCopilotJson,
                  },
                  {
                    key: "claude",
                    title: "Claude Desktop (claude_desktop_config.json)",
                    body: configs.claude_desktop_json,
                  },
                  {
                    key: "inspector",
                    title: "MCP Inspector CLI",
                    body: configs.inspector_command,
                  },
                ].map((cfg) => {
                  const text = renderWithToken(cfg.body);
                  return (
                    <div
                      key={cfg.key}
                      className="rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)]/40 p-3.5"
                    >
                      <div className="flex items-center justify-between gap-2">
                        <span className="text-xs font-bold text-[var(--text-primary)]">
                          {cfg.title}
                        </span>
                        <Button
                          variant="secondary"
                          size="sm"
                          onClick={() => handleCopy(cfg.key, text)}
                        >
                          {copiedKey === cfg.key ? (
                            <Check className="h-3.5 w-3.5 text-[var(--accent-leaf)]" />
                          ) : (
                            <Copy className="h-3.5 w-3.5" />
                          )}
                          {copiedKey === cfg.key ? "Copied" : "Copy"}
                        </Button>
                      </div>
                      <pre className="mt-2 overflow-x-auto rounded-xl bg-[var(--bg-surface)] p-3 font-mono text-xs text-[var(--text-primary)]">
                        {text}
                      </pre>
                    </div>
                  );
                })}
              </div>
            </Card>
          )}
        </>
      )}
    </div>
  );
}
