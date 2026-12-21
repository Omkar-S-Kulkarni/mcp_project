"use client";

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
        className="mb-4 rounded-md border border-amber-300 bg-amber-50 px-4 py-2.5 text-sm text-amber-900 dark:border-amber-700 dark:bg-amber-950/40 dark:text-amber-200"
      >
        Waking up the API server (free tier cold starts take about 30–60 seconds)…
      </div>
    );
  }

  return (
    <div
      role="alert"
      className="mb-4 flex flex-wrap items-center justify-between gap-2 rounded-md border border-red-300 bg-red-50 px-4 py-2.5 text-sm text-red-800 dark:border-red-800 dark:bg-red-950/40 dark:text-red-200"
    >
      <span>Could not reach API server at {API_BASE}. It may still be starting up.</span>
      <button
        type="button"
        onClick={() => {
          setState("checking");
          setAttemptKey((k) => k + 1);
        }}
        className="rounded border border-red-400 px-2.5 py-1 text-xs font-medium hover:bg-red-100 dark:border-red-700 dark:hover:bg-red-900"
      >
        Retry
      </button>
    </div>
  );
}
