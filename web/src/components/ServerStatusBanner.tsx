"use client";

import { AlertTriangle, RefreshCw, Sparkles } from "lucide-react";
import { useEffect, useState } from "react";
import { API_BASE, fetchWithColdStartRetry } from "@/lib/api";

type HealthState = "checking" | "waking" | "ready" | "error";

export function ServerStatusBanner() {
  const [state, setState] = useState<HealthState>("checking");
  const [attemptKey, setAttemptKey] = useState(0);

  useEffect(() => {
    const controller = new AbortController();
    let active = true;

    fetchWithColdStartRetry(
      `${API_BASE}/health`,
      { signal: controller.signal },
      {
        retries: 3,
        baseDelayMs: 2000,
        slowThresholdMs: 2000,
        onSlow: () => {
          if (active) setState("waking");
        },
      },
    )
      .then((res) => {
        if (active) setState(res.ok ? "ready" : "error");
      })
      .catch((err: unknown) => {
        if (active && (err as Error).name !== "AbortError") {
          setState("error");
        }
      });

    return () => {
      active = false;
      controller.abort();
    };
  }, [attemptKey]);

  if (state === "checking" || state === "ready") {
    return null;
  }

  if (state === "waking") {
    return (
      <div
        role="status"
        aria-live="polite"
        className="mb-3 flex items-center gap-2.5 rounded-2xl border border-[var(--accent-turmeric)]/35 bg-[var(--accent-turmeric-soft)] px-4 py-3 text-sm font-medium text-[var(--text-primary)]"
      >
        <Sparkles className="h-4 w-4 shrink-0 animate-pulse text-[var(--accent-saffron)]" aria-hidden="true" />
        <span>Server is waking up on free-tier hosting (about 30–60s)…</span>
      </div>
    );
  }

  return (
    <div
      role="alert"
      className="mb-3 flex flex-wrap items-center justify-between gap-2 rounded-2xl border border-[var(--accent-chili)]/35 bg-[var(--accent-chili-soft)] px-4 py-3 text-sm text-[var(--accent-chili)]"
    >
      <span className="flex items-center gap-2 font-medium">
        <AlertTriangle className="h-4 w-4 shrink-0" aria-hidden="true" />
        Could not reach API server at {API_BASE}. It may still be waking up.
      </span>
      <button
        type="button"
        onClick={() => {
          setState("checking");
          setAttemptKey((k) => k + 1);
        }}
        className="inline-flex min-h-[36px] items-center gap-1.5 rounded-xl border border-current px-3 py-1 text-xs font-semibold hover:bg-white/20"
      >
        <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
        Retry
      </button>
    </div>
  );
}
