"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import { ServerStatusBanner } from "@/components/ServerStatusBanner";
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

  return (
    <div className="mx-auto flex w-full max-w-4xl flex-col gap-6 px-4 py-6">
      <header className="flex flex-wrap items-center justify-between gap-3 border-b border-zinc-200 pb-4 dark:border-zinc-800">
        <div>
          <h1 className="text-2xl font-semibold tracking-tight">Profile &amp; MCP Tokens</h1>
          <p className="text-sm text-zinc-600 dark:text-zinc-400">
            Configure safety preferences, location, and manage remote MCP bearer tokens.
          </p>
        </div>
        <div className="flex gap-2">
          <Link
            href="/"
            className="rounded-md border border-zinc-300 px-3 py-1.5 text-sm hover:bg-zinc-50 dark:border-zinc-700 dark:hover:bg-zinc-900"
          >
            ← Restaurants
          </Link>
          <Link
            href="/chat"
            className="rounded-md bg-zinc-900 px-3 py-1.5 text-sm font-medium text-white hover:bg-zinc-700 dark:bg-zinc-100 dark:text-zinc-900"
          >
            Genie Chat →
          </Link>
        </div>
      </header>

      <ServerStatusBanner />

      {error && (
        <div
          role="alert"
          className="rounded-md border border-red-300 bg-red-50 px-4 py-3 text-sm text-red-800 dark:border-red-800 dark:bg-red-950 dark:text-red-200"
        >
          {error}
        </div>
      )}
      {statusMsg && (
        <div className="rounded-md border border-emerald-300 bg-emerald-50 px-4 py-3 text-sm text-emerald-900 dark:border-emerald-800 dark:bg-emerald-950 dark:text-emerald-200">
          {statusMsg}
        </div>
      )}

      {!authChecked ? (
        <p className="text-sm text-zinc-500">Checking session...</p>
      ) : !profile ? (
        <section className="rounded-lg border border-zinc-200 bg-zinc-50 p-5 dark:border-zinc-800 dark:bg-zinc-900/50">
          <h2 className="text-base font-semibold">Sign in to manage your profile &amp; MCP keys</h2>
          <form
            onSubmit={(e) => {
              e.preventDefault();
              void handleAuth();
            }}
            className="mt-4 flex flex-wrap items-end gap-3"
          >
            <div className="flex gap-1">
              <button
                type="button"
                onClick={() => setAuthTab("login")}
                className={`rounded px-2.5 py-1.5 text-xs font-medium ${
                  authTab === "login"
                    ? "bg-zinc-900 text-white dark:bg-zinc-100 dark:text-zinc-900"
                    : "border border-zinc-300 dark:border-zinc-700"
                }`}
              >
                Log in
              </button>
              <button
                type="button"
                onClick={() => setAuthTab("signup")}
                className={`rounded px-2.5 py-1.5 text-xs font-medium ${
                  authTab === "signup"
                    ? "bg-zinc-900 text-white dark:bg-zinc-100 dark:text-zinc-900"
                    : "border border-zinc-300 dark:border-zinc-700"
                }`}
              >
                Sign up
              </button>
            </div>
            <input
              type="email"
              value={authEmail}
              onChange={(e) => setAuthEmail(e.target.value)}
              placeholder="Email"
              required
              className="rounded border border-zinc-300 bg-white px-3 py-1.5 text-sm dark:border-zinc-700 dark:bg-zinc-900"
            />
            <input
              type="password"
              value={authPassword}
              onChange={(e) => setAuthPassword(e.target.value)}
              placeholder="Password (8+ chars)"
              required
              minLength={authTab === "signup" ? 8 : 1}
              className="rounded border border-zinc-300 bg-white px-3 py-1.5 text-sm dark:border-zinc-700 dark:bg-zinc-900"
            />
            <button
              type="submit"
              disabled={busy}
              className="rounded bg-zinc-900 px-4 py-1.5 text-sm font-medium text-white hover:bg-zinc-700 disabled:opacity-50 dark:bg-zinc-100 dark:text-zinc-900"
            >
              {authTab === "signup" ? "Create Account" : "Log in"}
            </button>
          </form>
        </section>
      ) : (
        <>
          <section className="rounded-lg border border-zinc-200 p-5 dark:border-zinc-800">
            <h2 className="text-lg font-semibold">Profile &amp; Safety Preferences</h2>
            <p className="mt-1 text-xs text-zinc-500">
              Account: {profile.email}. Changing diet or allergens updates search immediately and
              invalidates any open order previews.
            </p>
            <div className="mt-4 grid gap-4 sm:grid-cols-2">
              <label className="flex flex-col gap-1 text-xs font-medium">
                Display Name
                <input
                  type="text"
                  value={displayName}
                  onChange={(e) => setDisplayName(e.target.value)}
                  className="rounded border border-zinc-300 bg-white px-3 py-1.5 text-sm dark:border-zinc-700 dark:bg-zinc-900"
                />
              </label>
              <label className="flex flex-col gap-1 text-xs font-medium">
                City
                <select
                  value={city}
                  onChange={(e) => {
                    setCity(e.target.value);
                    setLatText("");
                    setLngText("");
                  }}
                  className="rounded border border-zinc-300 bg-white px-3 py-1.5 text-sm dark:border-zinc-700 dark:bg-zinc-900"
                >
                  {CITIES.map((c) => (
                    <option key={c} value={c}>
                      {c}
                    </option>
                  ))}
                </select>
              </label>
              <label className="flex flex-col gap-1 text-xs font-medium sm:col-span-2">
                Delivery Address
                <input
                  type="text"
                  value={address}
                  onChange={(e) => setAddress(e.target.value)}
                  className="rounded border border-zinc-300 bg-white px-3 py-1.5 text-sm dark:border-zinc-700 dark:bg-zinc-900"
                />
              </label>
              <label className="flex flex-col gap-1 text-xs font-medium">
                Latitude (optional)
                <input
                  type="text"
                  value={latText}
                  onChange={(e) => setLatText(e.target.value)}
                  className="rounded border border-zinc-300 bg-white px-3 py-1.5 text-sm dark:border-zinc-700 dark:bg-zinc-900"
                />
              </label>
              <label className="flex flex-col gap-1 text-xs font-medium">
                Longitude (optional)
                <input
                  type="text"
                  value={lngText}
                  onChange={(e) => setLngText(e.target.value)}
                  className="rounded border border-zinc-300 bg-white px-3 py-1.5 text-sm dark:border-zinc-700 dark:bg-zinc-900"
                />
              </label>
              <label className="flex flex-col gap-1 text-xs font-medium">
                Diet
                <select
                  value={diet}
                  onChange={(e) => setDiet(e.target.value as typeof diet)}
                  className="rounded border border-zinc-300 bg-white px-3 py-1.5 text-sm dark:border-zinc-700 dark:bg-zinc-900"
                >
                  <option value="veg">veg</option>
                  <option value="jain">jain</option>
                  <option value="eggetarian">eggetarian</option>
                  <option value="nonveg">nonveg</option>
                </select>
              </label>
              <label className="flex flex-col gap-1 text-xs font-medium">
                Default Budget (₹)
                <input
                  type="number"
                  min={50}
                  value={budgetRupees}
                  onChange={(e) => setBudgetRupees(Number(e.target.value) || 500)}
                  className="rounded border border-zinc-300 bg-white px-3 py-1.5 text-sm dark:border-zinc-700 dark:bg-zinc-900"
                />
              </label>
              <label className="flex flex-col gap-1 text-xs font-medium sm:col-span-2">
                Allergens (comma-separated)
                <input
                  type="text"
                  value={allergensText}
                  onChange={(e) => setAllergensText(e.target.value)}
                  placeholder="e.g. peanut, dairy, gluten"
                  className="rounded border border-zinc-300 bg-white px-3 py-1.5 text-sm dark:border-zinc-700 dark:bg-zinc-900"
                />
              </label>
            </div>
            <button
              type="button"
              onClick={handleSaveProfile}
              disabled={busy}
              className="mt-4 rounded-md bg-zinc-900 px-4 py-2 text-sm font-medium text-white hover:bg-zinc-700 disabled:opacity-50 dark:bg-zinc-100 dark:text-zinc-900"
            >
              Save Profile
            </button>
          </section>

          <section className="rounded-lg border border-zinc-200 p-5 dark:border-zinc-800">
            <h2 className="text-lg font-semibold">MCP Bearer Tokens</h2>
            <p className="mt-1 text-xs text-zinc-500">
              Tokens are shown once on creation and stored as HMAC-SHA256 hashes only.
            </p>
            <div className="mt-4 flex flex-wrap items-end gap-3">
              <label className="flex flex-col gap-1 text-xs font-medium">
                Label
                <input
                  type="text"
                  value={tokenLabel}
                  onChange={(e) => setTokenLabel(e.target.value)}
                  className="w-44 rounded border border-zinc-300 bg-white px-3 py-1.5 text-sm dark:border-zinc-700 dark:bg-zinc-900"
                />
              </label>
              <label className="flex flex-col gap-1 text-xs font-medium">
                Expires (days)
                <input
                  type="number"
                  min={1}
                  max={365}
                  value={expiresDays}
                  onChange={(e) => setExpiresDays(Number(e.target.value) || 30)}
                  className="w-24 rounded border border-zinc-300 bg-white px-3 py-1.5 text-sm dark:border-zinc-700 dark:bg-zinc-900"
                />
              </label>
              <button
                type="button"
                onClick={handleCreateToken}
                disabled={busy}
                className="rounded-md bg-emerald-700 px-4 py-2 text-sm font-medium text-white hover:bg-emerald-600 disabled:opacity-50"
              >
                Create MCP Token
              </button>
            </div>

            {createdToken && (
              <div className="mt-4 rounded-md border border-amber-400 bg-amber-50 p-4 text-sm dark:border-amber-600 dark:bg-amber-950/40">
                <p className="font-semibold text-amber-900 dark:text-amber-200">
                  {createdToken.warning}
                </p>
                <div className="mt-2 flex items-center gap-2">
                  <code className="flex-1 overflow-x-auto rounded bg-white px-2.5 py-1.5 font-mono text-xs dark:bg-zinc-900">
                    {createdToken.token}
                  </code>
                  <button
                    type="button"
                    onClick={() => handleCopy("token", createdToken.token)}
                    className="rounded border border-zinc-300 bg-white px-3 py-1.5 text-xs font-medium dark:border-zinc-700 dark:bg-zinc-900"
                  >
                    {copiedKey === "token" ? "Copied" : "Copy"}
                  </button>
                </div>
              </div>
            )}

            <ul className="mt-4 divide-y divide-zinc-200 text-sm dark:divide-zinc-800">
              {tokens.length === 0 ? (
                <li className="py-3 text-xs text-zinc-500">No personal MCP tokens created yet.</li>
              ) : (
                tokens.map((t) => (
                  <li key={t.id} className="flex flex-wrap items-center justify-between gap-2 py-2.5">
                    <div>
                      <span className="font-medium">{t.label}</span>{" "}
                      <span
                        className={`ml-2 rounded-full px-2 py-0.5 text-xs ${
                          t.active
                            ? "bg-emerald-100 text-emerald-800 dark:bg-emerald-950 dark:text-emerald-300"
                            : "bg-zinc-200 text-zinc-700 dark:bg-zinc-800 dark:text-zinc-400"
                        }`}
                      >
                        {t.active ? "Active" : "Revoked"}
                      </span>
                    </div>
                    {t.active && (
                      <button
                        type="button"
                        onClick={() => handleRevokeToken(t.id)}
                        disabled={busy}
                        className="rounded border border-red-300 px-2.5 py-1 text-xs font-medium text-red-700 hover:bg-red-50 dark:border-red-800 dark:text-red-300"
                      >
                        Revoke
                      </button>
                    )}
                  </li>
                ))
              )}
            </ul>
          </section>

          {configs && (
            <section className="rounded-lg border border-zinc-200 p-5 dark:border-zinc-800">
              <h2 className="text-lg font-semibold">Copy-Paste MCP Client Config</h2>
              <p className="mt-1 text-xs text-zinc-500">Endpoint: {configs.mcp_url}</p>
              <div className="mt-4 space-y-4">
                {[
                  { key: "cursor", title: "Cursor (.cursor/mcp.json)", body: configs.cursor_json },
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
                    <div key={cfg.key} className="rounded border border-zinc-200 p-3 dark:border-zinc-800">
                      <div className="flex items-center justify-between">
                        <span className="text-xs font-semibold">{cfg.title}</span>
                        <button
                          type="button"
                          onClick={() => handleCopy(cfg.key, text)}
                          className="rounded border border-zinc-300 px-2 py-0.5 text-xs dark:border-zinc-700"
                        >
                          {copiedKey === cfg.key ? "Copied" : "Copy"}
                        </button>
                      </div>
                      <pre className="mt-2 overflow-x-auto rounded bg-zinc-50 p-2 font-mono text-xs dark:bg-zinc-900">
                        {text}
                      </pre>
                    </div>
                  );
                })}
              </div>
            </section>
          )}
        </>
      )}
    </div>
  );
}
