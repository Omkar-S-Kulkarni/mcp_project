export const API_BASE = (process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000").replace(
  /\/+$/,
  "",
);

export interface FetchRetryOptions {
  retries?: number;
  baseDelayMs?: number;
  onSlow?: () => void;
  slowThresholdMs?: number;
}

const TRANSIENT_STATUSES = new Set([502, 503, 504]);

export async function fetchWithColdStartRetry(
  url: string,
  init: RequestInit = {},
  options: FetchRetryOptions = {},
): Promise<Response> {
  const retries = options.retries ?? 3;
  const baseDelayMs = options.baseDelayMs ?? 1500;
  const slowThresholdMs = options.slowThresholdMs ?? 2000;

  let slowFired = false;
  const slowTimer = options.onSlow
    ? setTimeout(() => {
        slowFired = true;
        options.onSlow?.();
      }, slowThresholdMs)
    : undefined;

  try {
    let lastError: unknown;
    for (let attempt = 0; attempt <= retries; attempt++) {
      try {
        const res = await fetch(url, init);
        if (!TRANSIENT_STATUSES.has(res.status) || attempt === retries) {
          return res;
        }
        if (!slowFired && options.onSlow) {
          slowFired = true;
          options.onSlow();
        }
      } catch (err) {
        if ((err as Error).name === "AbortError") {
          throw err;
        }
        lastError = err;
        if (attempt === retries) {
          throw err;
        }
        if (!slowFired && options.onSlow) {
          slowFired = true;
          options.onSlow();
        }
      }
      await new Promise((resolve) => setTimeout(resolve, baseDelayMs * (attempt + 1)));
    }
    throw lastError ?? new Error("Request failed");
  } finally {
    if (slowTimer !== undefined) {
      clearTimeout(slowTimer);
    }
  }
}
