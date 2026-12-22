"use client";

import Link from "next/link";
import { useCallback, useEffect, useRef, useState, useSyncExternalStore } from "react";
import { ServerStatusBanner } from "@/components/ServerStatusBanner";
import { API_BASE, fetchWithColdStartRetry } from "@/lib/api";
import type {
  AuthSessionResponse,
  CartState,
  ChatResponse,
  OrderPreview,
  PlacedOrder,
  ToolTraceEntry,
  UserProfile,
} from "@/lib/types";

interface SpeechRecognitionAlternativeLike {
  transcript: string;
}

interface SpeechRecognitionResultLike {
  isFinal: boolean;
  0: SpeechRecognitionAlternativeLike;
}

interface SpeechRecognitionEventLike {
  results: ArrayLike<SpeechRecognitionResultLike>;
}

interface SpeechRecognitionLike {
  lang: string;
  interimResults: boolean;
  continuous: boolean;
  onresult: ((event: SpeechRecognitionEventLike) => void) | null;
  onerror: ((event: { error?: string }) => void) | null;
  onend: (() => void) | null;
  start: () => void;
  stop: () => void;
}

type SpeechRecognitionCtor = new () => SpeechRecognitionLike;

function getSpeechRecognitionCtor(): SpeechRecognitionCtor | null {
  if (typeof window === "undefined") return null;
  const win = window as unknown as {
    SpeechRecognition?: SpeechRecognitionCtor;
    webkitSpeechRecognition?: SpeechRecognitionCtor;
  };
  return win.SpeechRecognition ?? win.webkitSpeechRecognition ?? null;
}

function subscribeNoop(): () => void {
  return () => {};
}

interface ChatMessage {
  role: "user" | "assistant";
  content: string;
}

interface OrderStatusEvent {
  order_id: string;
  status: string;
  note: string | null;
  occurred_at: string;
  remaining_eta_minutes: number | null;
  eta_minutes: number;
}

interface UsualOrderSuggestion {
  restaurant_id: string;
  restaurant_name: string;
  meal_window: string;
  order_count: number;
  same_window_count: number;
  estimated_subtotal_paise: number;
  reason: string;
  items: Array<{
    dish_id: string;
    dish_name: string;
    quantity: number;
    unit_price_paise: number;
  }>;
}

interface ContextualSuggestionsData {
  meal_window: string;
  weather_condition: string;
  weather_source: string;
  weather_summary: string;
  city: string;
  suggestions: Array<{
    dish_id: string;
    dish_name: string;
    restaurant_id: string;
    restaurant_name: string;
    price_paise: number;
    eta_minutes: number;
    reason: string;
  }>;
}

const ORDER_STAGES = [
  "PLACED",
  "ACCEPTED",
  "PREPARING",
  "OUT_FOR_DELIVERY",
  "DELIVERED",
] as const;

const DEMO_PROFILES = [
  {
    label: "Veg + Peanut Allergy (Hyderabad)",
    diet: "veg" as const,
    city: "Hyderabad",
    allergens: "peanut",
    budget: 500,
  },
  {
    label: "Jain Strict (Bengaluru)",
    diet: "jain" as const,
    city: "Bengaluru",
    allergens: "",
    budget: 450,
  },
  {
    label: "Eggetarian (Mumbai)",
    diet: "eggetarian" as const,
    city: "Mumbai",
    allergens: "shellfish",
    budget: 600,
  },
  {
    label: "Non-Veg (Delhi)",
    diet: "nonveg" as const,
    city: "Delhi",
    allergens: "",
    budget: 700,
  },
] as const;

const SESSION_ID_STORAGE_KEY = "twiggy_genie_session_id";
const DEMO_TOKEN_STORAGE_KEY = "twiggy_genie_demo_token";
const ACTIVE_ORDER_STORAGE_KEY = "twiggy_genie_active_order_id";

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

function isSafetyBlockedStep(step: ToolTraceEntry): boolean {
  if (step.status === "blocked") return true;
  const upper = step.summary.toUpperCase();
  return (
    upper.includes("ALLERGEN_BLOCKED") ||
    upper.includes("DIET_BLOCKED") ||
    upper.includes("HIGH_VALUE_CONFIRM_REQUIRED")
  );
}

export function GenieChat() {
  const [diet, setDiet] = useState<"veg" | "jain" | "eggetarian" | "nonveg">("veg");
  const [city, setCity] = useState("Hyderabad");
  const [allergensText, setAllergensText] = useState("");
  const [budget, setBudget] = useState(500);
  const [token, setToken] = useState<string | null>(null);
  const [accountUser, setAccountUser] = useState<UserProfile | null>(null);
  const [csrfToken, setCsrfToken] = useState<string | null>(null);
  const [authTab, setAuthTab] = useState<"login" | "signup">("login");
  const [authEmail, setAuthEmail] = useState("");
  const [authPassword, setAuthPassword] = useState("");
  const [authName, setAuthName] = useState("");
  const [sessionId, setSessionId] = useState<string | null>(null);

  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [input, setInput] = useState("");
  const [toolTrace, setToolTrace] = useState<ToolTraceEntry[]>([]);
  const [cart, setCart] = useState<CartState>(EMPTY_CART);
  const [pendingPreview, setPendingPreview] = useState<OrderPreview | null>(null);
  const [placedOrder, setPlacedOrder] = useState<PlacedOrder | null>(null);
  const [orderEvents, setOrderEvents] = useState<OrderStatusEvent[]>([]);
  const [trackingState, setTrackingState] = useState<"idle" | "live" | "reconnecting" | "done">(
    "idle",
  );
  const [hvAck, setHvAck] = useState(false);
  const [listening, setListening] = useState(false);
  const [ttsEnabled, setTtsEnabled] = useState(false);
  const [voiceError, setVoiceError] = useState<string | null>(null);
  const recognitionRef = useRef<SpeechRecognitionLike | null>(null);
  const speechRecognitionSupported = useSyncExternalStore(
    subscribeNoop,
    () => getSpeechRecognitionCtor() !== null,
    () => false,
  );
  const speechSynthesisSupported = useSyncExternalStore(
    subscribeNoop,
    () => typeof window !== "undefined" && "speechSynthesis" in window,
    () => false,
  );

  const [busy, setBusy] = useState(false);
  const [usualSuggestion, setUsualSuggestion] = useState<UsualOrderSuggestion | null>(null);
  const [contextualSuggestions, setContextualSuggestions] =
    useState<ContextualSuggestionsData | null>(null);
  const [streamStatus, setStreamStatus] = useState<string | null>(null);
  const [lastPrompt, setLastPrompt] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const abortRef = useRef<AbortController | null>(null);
  const seenOrderStatusesRef = useRef<Set<string>>(new Set());
  const lastOrderEventIdRef = useRef<string | null>(null);

  const refreshUsualPreference = useCallback(async (bearerToken: string | null) => {
    const headers: Record<string, string> = {};
    if (bearerToken) {
      headers.Authorization = `Bearer ${bearerToken}`;
    }
    const res = await fetch(`${API_BASE}/api/profile/preferences`, {
      headers,
      credentials: "include",
    });
    if (res.ok) {
      const data: { has_usual?: boolean; suggestion?: UsualOrderSuggestion | null } =
        await res.json();
      setUsualSuggestion(data.has_usual && data.suggestion ? data.suggestion : null);
    }
  }, []);

  const refreshContextualSuggestions = useCallback(async (bearerToken: string | null) => {
    const headers: Record<string, string> = {};
    if (bearerToken) {
      headers.Authorization = `Bearer ${bearerToken}`;
    }
    const res = await fetch(`${API_BASE}/api/suggestions`, {
      headers,
      credentials: "include",
    });
    if (res.ok) {
      const data = (await res.json()) as ContextualSuggestionsData;
      setContextualSuggestions(data);
    }
  }, []);

  const handleClearUsual = async () => {
    setError(null);
    const headers: Record<string, string> = {};
    if (token) {
      headers.Authorization = `Bearer ${token}`;
    } else if (csrfToken) {
      headers["X-CSRF-Token"] = csrfToken;
    }
    const res = await fetch(`${API_BASE}/api/profile/preferences`, {
      method: "DELETE",
      headers,
      credentials: "include",
    });
    if (res.ok) {
      setUsualSuggestion(null);
    }
  };

  const restoreSessionHistory = useCallback(
    async (savedSid: string, bearerToken: string | null) => {
      const headers: Record<string, string> = {};
      if (bearerToken) {
        headers.Authorization = `Bearer ${bearerToken}`;
      }
      const res = await fetch(`${API_BASE}/chat/sessions/${encodeURIComponent(savedSid)}`, {
        headers,
        credentials: "include",
      });
      if (!res.ok) return;
      const detail: {
        id?: string;
        messages?: Array<{ role: string; content: string; tool_trace?: ToolTraceEntry[] }>;
      } = await res.json();
      if (detail.id) {
        setSessionId(detail.id);
      }
      if (Array.isArray(detail.messages)) {
        const restoredMessages: ChatMessage[] = [];
        const restoredTrace: ToolTraceEntry[] = [];
        for (const msg of detail.messages) {
          if (msg.role === "user" || msg.role === "assistant") {
            restoredMessages.push({ role: msg.role, content: msg.content });
          }
          if (Array.isArray(msg.tool_trace)) {
            restoredTrace.push(...msg.tool_trace);
          }
        }
        setMessages(restoredMessages);
        setToolTrace(restoredTrace);
      }
    },
    [],
  );

  const refreshCart = useCallback(
    async (bearerToken: string | null) => {
      const headers: Record<string, string> = {};
      if (bearerToken) {
        headers.Authorization = `Bearer ${bearerToken}`;
      }
      const res = await fetch(`${API_BASE}/cart`, {
        headers,
        credentials: "include",
      });
      if (res.ok) {
        const data: CartState = await res.json();
        setCart(data);
      }
    },
    [],
  );

  useEffect(() => {
    if (sessionId && typeof window !== "undefined") {
      window.localStorage.setItem(SESSION_ID_STORAGE_KEY, sessionId);
    }
  }, [sessionId]);

  useEffect(() => {
    if (placedOrder && typeof window !== "undefined") {
      window.localStorage.setItem(ACTIVE_ORDER_STORAGE_KEY, placedOrder.order_id);
    }
  }, [placedOrder]);

  useEffect(() => {
    if (!placedOrder) return;
    if (placedOrder.status === "DELIVERED" || placedOrder.status === "CANCELLED") {
      return;
    }

    let cancelled = false;
    let reconnectTimer: ReturnType<typeof setTimeout> | null = null;
    let activeController: AbortController | null = null;
    const orderId = placedOrder.order_id;

    const connect = async () => {
      if (cancelled) return;
      activeController = new AbortController();
      const headers: Record<string, string> = {};
      if (token) {
        headers.Authorization = `Bearer ${token}`;
      }
      if (lastOrderEventIdRef.current) {
        headers["Last-Event-ID"] = lastOrderEventIdRef.current;
      }

      try {
        const res = await fetch(`${API_BASE}/orders/${encodeURIComponent(orderId)}/events`, {
          headers,
          credentials: "include",
          signal: activeController.signal,
        });
        if (!res.ok || !res.body) {
          throw new Error(`Order stream failed (${res.status})`);
        }
        setTrackingState("live");
        const reader = res.body.getReader();
        const decoder = new TextDecoder();
        let buffer = "";

        const handleBlock = (block: string) => {
          const lines = block.split(/\r?\n/);
          let evName = "message";
          let evId: string | null = null;
          const dataLines: string[] = [];
          for (const line of lines) {
            if (line.startsWith("id:")) {
              evId = line.slice(3).trim();
            } else if (line.startsWith("event:")) {
              evName = line.slice(6).trim();
            } else if (line.startsWith("data:")) {
              dataLines.push(line.slice(5).trim());
            }
          }
          if (dataLines.length === 0) return;
          let parsed: Record<string, unknown>;
          try {
            parsed = JSON.parse(dataLines.join("\n")) as Record<string, unknown>;
          } catch {
            return;
          }
          if (evName === "order_status") {
            const st = String(parsed.status ?? "");
            if (!st || seenOrderStatusesRef.current.has(st)) {
              return;
            }
            seenOrderStatusesRef.current.add(st);
            lastOrderEventIdRef.current = evId ?? st;
            const entry = parsed as unknown as OrderStatusEvent;
            setOrderEvents((prev) =>
              prev.some((item) => item.status === entry.status) ? prev : [...prev, entry],
            );
            setPlacedOrder((prev) =>
              prev && prev.order_id === orderId ? { ...prev, status: entry.status } : prev,
            );
            setMessages((prev) => {
              const tag = `[Order ${orderId.slice(0, 8)}] ${entry.status}`;
              if (prev.some((m) => m.role === "assistant" && m.content.startsWith(tag))) {
                return prev;
              }
              const etaText =
                entry.remaining_eta_minutes !== null && entry.remaining_eta_minutes !== undefined
                  ? ` · ETA ${entry.remaining_eta_minutes} min`
                  : "";
              const noteText = entry.note ? ` — ${entry.note}` : "";
              return [
                ...prev,
                { role: "assistant", content: `${tag}${noteText}${etaText}` },
              ];
            });
          } else if (evName === "done") {
            setTrackingState("done");
          }
        };

        while (true) {
          const { done, value } = await reader.read();
          if (done || cancelled) break;
          buffer += decoder.decode(value, { stream: true });
          const parts = buffer.split(/\r?\n\r?\n/);
          buffer = parts.pop() ?? "";
          for (const part of parts) {
            if (part.trim() && !part.trim().startsWith(":")) {
              handleBlock(part);
            }
          }
        }
        if (buffer.trim() && !buffer.trim().startsWith(":")) {
          handleBlock(buffer);
        }
        if (!cancelled && !seenOrderStatusesRef.current.has("DELIVERED") && !seenOrderStatusesRef.current.has("CANCELLED")) {
          setTrackingState("reconnecting");
          reconnectTimer = setTimeout(() => void connect(), 2000);
        }
      } catch (err) {
        if (cancelled || (err as Error).name === "AbortError") return;
        setTrackingState("reconnecting");
        reconnectTimer = setTimeout(() => void connect(), 2500);
      }
    };

    void connect();
    return () => {
      cancelled = true;
      if (activeController) activeController.abort();
      if (reconnectTimer) clearTimeout(reconnectTimer);
    };
  }, [placedOrder, token]);

  useEffect(() => {
    let active = true;
    (async () => {
      const savedSid =
        typeof window !== "undefined" ? window.localStorage.getItem(SESSION_ID_STORAGE_KEY) : null;
      const savedDemoToken =
        typeof window !== "undefined"
          ? window.sessionStorage.getItem(DEMO_TOKEN_STORAGE_KEY)
          : null;
      try {
        const res = await fetch(`${API_BASE}/api/auth/me`, { credentials: "include" });
        if (res.ok && active) {
          const data: AuthSessionResponse = await res.json();
          if (!active) return;
          setAccountUser(data.user);
          setCsrfToken(data.csrf_token);
          setDiet(data.user.diet);
          setCity(data.user.city);
          setAllergensText(data.user.allergens.join(", "));
          setBudget(Math.max(50, Math.round(data.user.default_budget_paise / 100)));
          await refreshCart(null);
          await refreshUsualPreference(null);
          await refreshContextualSuggestions(null);
          if (savedSid) {
            await restoreSessionHistory(savedSid, null);
          }
          const savedOrderId =
            typeof window !== "undefined"
              ? window.localStorage.getItem(ACTIVE_ORDER_STORAGE_KEY)
              : null;
          if (savedOrderId && active) {
            const ordRes = await fetch(`${API_BASE}/orders/${encodeURIComponent(savedOrderId)}`, {
              credentials: "include",
            });
            if (ordRes.ok && active) {
              const ord = await ordRes.json();
              setPlacedOrder(ord as PlacedOrder);
              if (Array.isArray(ord.events)) {
                setOrderEvents(ord.events as OrderStatusEvent[]);
                for (const ev of ord.events as OrderStatusEvent[]) {
                  seenOrderStatusesRef.current.add(ev.status);
                  lastOrderEventIdRef.current = ev.status;
                }
              }
            }
          }
          return;
        }
      } catch {
        // Ignore silent unauthenticated check on initial mount.
      }
      if (active && savedDemoToken) {
        setToken(savedDemoToken);
        await refreshCart(savedDemoToken);
        await refreshUsualPreference(savedDemoToken);
        await refreshContextualSuggestions(savedDemoToken);
        if (savedSid) {
          await restoreSessionHistory(savedSid, savedDemoToken);
        }
        const savedOrderId =
          typeof window !== "undefined"
            ? window.localStorage.getItem(ACTIVE_ORDER_STORAGE_KEY)
            : null;
        if (savedOrderId && active) {
          const ordRes = await fetch(`${API_BASE}/orders/${encodeURIComponent(savedOrderId)}`, {
            headers: { Authorization: `Bearer ${savedDemoToken}` },
            credentials: "include",
          });
          if (ordRes.ok && active) {
            const ord = await ordRes.json();
            setPlacedOrder(ord as PlacedOrder);
            if (Array.isArray(ord.events)) {
              setOrderEvents(ord.events as OrderStatusEvent[]);
              for (const ev of ord.events as OrderStatusEvent[]) {
                seenOrderStatusesRef.current.add(ev.status);
                lastOrderEventIdRef.current = ev.status;
              }
            }
          }
        }
      }
    })();
    return () => {
      active = false;
    };
  }, [refreshCart, refreshContextualSuggestions, refreshUsualPreference, restoreSessionHistory]);

  const resetChatView = () => {
    setSessionId(null);
    setMessages([]);
    setToolTrace([]);
    setPendingPreview(null);
    setPlacedOrder(null);
    setOrderEvents([]);
    setTrackingState("idle");
    seenOrderStatusesRef.current.clear();
    lastOrderEventIdRef.current = null;
    setCart(EMPTY_CART);
    setHvAck(false);
    setStreamStatus(null);
    setLastPrompt(null);
    if (typeof window !== "undefined") {
      window.localStorage.removeItem(SESSION_ID_STORAGE_KEY);
      window.localStorage.removeItem(ACTIVE_ORDER_STORAGE_KEY);
    }
  };

  const handleAccountSubmit = async () => {
    if (busy) return;
    setError(null);
    setBusy(true);
    try {
      const allergens = allergensText
        .split(",")
        .map((s) => s.trim())
        .filter(Boolean);
      const endpoint = authTab === "signup" ? "/api/auth/signup" : "/api/auth/login";
      const payload =
        authTab === "signup"
          ? {
              email: authEmail,
              password: authPassword,
              display_name: authName.trim() || null,
              city,
              diet,
              allergens,
              budget,
            }
          : { email: authEmail, password: authPassword };
      const res = await fetch(`${API_BASE}${endpoint}`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        credentials: "include",
        body: JSON.stringify(payload),
      });
      const body = await res.json().catch(() => ({}));
      if (!res.ok) {
        throw new Error(body?.message ?? body?.detail?.message ?? `Auth failed (${res.status})`);
      }
      const data = body as AuthSessionResponse;
      setToken(null);
      if (typeof window !== "undefined") {
        window.sessionStorage.removeItem(DEMO_TOKEN_STORAGE_KEY);
      }
      setAccountUser(data.user);
      setCsrfToken(data.csrf_token);
      setDiet(data.user.diet);
      setCity(data.user.city);
      setAllergensText(data.user.allergens.join(", "));
      setBudget(Math.max(50, Math.round(data.user.default_budget_paise / 100)));
      setAuthPassword("");
      resetChatView();
      await refreshCart(null);
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const handleLogout = async () => {
    if (busy) return;
    setError(null);
    setBusy(true);
    try {
      const headers: Record<string, string> = {};
      if (csrfToken) {
        headers["X-CSRF-Token"] = csrfToken;
      }
      await fetch(`${API_BASE}/api/auth/logout`, {
        method: "POST",
        headers,
        credentials: "include",
      });
      setAccountUser(null);
      setCsrfToken(null);
      setToken(null);
      if (typeof window !== "undefined") {
        window.sessionStorage.removeItem(DEMO_TOKEN_STORAGE_KEY);
      }
      resetChatView();
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const ensureAuth = useCallback(async (): Promise<string | null> => {
    if (accountUser) return null; // Authenticated via HttpOnly cookie + CSRF.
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
    if (typeof window !== "undefined") {
      window.sessionStorage.setItem(DEMO_TOKEN_STORAGE_KEY, data.token);
    }
    setSessionId(null);
    await refreshCart(data.token);
    return data.token;
  }, [accountUser, token, diet, allergensText, city, budget, refreshCart]);

  const startFreshProfile = async (override?: {
    diet: "veg" | "jain" | "eggetarian" | "nonveg";
    city: string;
    allergens: string;
    budget: number;
  }) => {
    setError(null);
    setBusy(true);
    const nextDiet = override ? override.diet : diet;
    const nextCity = override ? override.city : city;
    const nextAllergensText = override ? override.allergens : allergensText;
    const nextBudget = override ? override.budget : budget;
    if (override) {
      setDiet(nextDiet);
      setCity(nextCity);
      setAllergensText(nextAllergensText);
      setBudget(nextBudget);
    }
    try {
      const allergens = nextAllergensText
        .split(",")
        .map((s) => s.trim())
        .filter(Boolean);
      const res = await fetch(`${API_BASE}/api/eval/token`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          diet: nextDiet,
          allergens,
          city: nextCity,
          budget: nextBudget,
        }),
      });
      if (!res.ok) {
        throw new Error(`Could not create demo profile (${res.status})`);
      }
      const data: { token: string } = await res.json();
      setAccountUser(null);
      setToken(data.token);
      resetChatView();
      setUsualSuggestion(null);
      if (typeof window !== "undefined") {
        window.sessionStorage.setItem(DEMO_TOKEN_STORAGE_KEY, data.token);
      }
      await refreshContextualSuggestions(data.token);
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const activatePlacedOrder = useCallback((order: PlacedOrder) => {
    setPlacedOrder((prev) => {
      if (!prev || prev.order_id !== order.order_id) {
        setOrderEvents([]);
        seenOrderStatusesRef.current.clear();
        lastOrderEventIdRef.current = null;
      }
      return order;
    });
  }, []);

  const applyChatResponse = (data: ChatResponse) => {
    setSessionId(data.session_id);
    setMessages((prev) => [...prev, { role: "assistant", content: data.reply }]);
    setToolTrace(data.tool_trace);
    setCart(data.cart);
    setPendingPreview(data.pending_preview);
    setHvAck(false);
    if (data.order) {
      activatePlacedOrder(data.order);
    }
  };

  const buildUnsafeHeaders = (activeToken: string | null): Record<string, string> => {
    const headers: Record<string, string> = { "Content-Type": "application/json" };
    if (activeToken) {
      headers.Authorization = `Bearer ${activeToken}`;
    } else if (csrfToken) {
      headers["X-CSRF-Token"] = csrfToken;
    }
    return headers;
  };

  const speakReply = useCallback(
    (text: string) => {
      if (!ttsEnabled || !speechSynthesisSupported || !text.trim()) return;
      try {
        window.speechSynthesis.cancel();
        const utter = new SpeechSynthesisUtterance(text);
        utter.lang = "en-IN";
        window.speechSynthesis.speak(utter);
      } catch {
        // Ignore TTS synthesis errors in restricted browsers.
      }
    },
    [ttsEnabled, speechSynthesisSupported],
  );

  const toggleVoiceInput = () => {
    setVoiceError(null);
    if (listening && recognitionRef.current) {
      recognitionRef.current.stop();
      setListening(false);
      return;
    }
    const Ctor = getSpeechRecognitionCtor();
    if (!Ctor) {
      setVoiceError("Voice input is unavailable in this browser — type your message below.");
      return;
    }
    try {
      const rec = new Ctor();
      rec.lang = "en-IN";
      rec.interimResults = true;
      rec.continuous = false;
      rec.onresult = (event) => {
        let combined = "";
        for (let i = 0; i < event.results.length; i += 1) {
          combined += event.results[i][0]?.transcript ?? "";
        }
        setInput(combined.trimStart());
      };
      rec.onerror = (ev) => {
        setVoiceError(
          ev.error === "not-allowed"
            ? "Microphone permission denied. Type or allow mic access."
            : `Voice error (${ev.error ?? "unknown"}). You can edit or type below.`,
        );
        setListening(false);
      };
      rec.onend = () => {
        setListening(false);
        recognitionRef.current = null;
      };
      recognitionRef.current = rec;
      setListening(true);
      rec.start();
    } catch {
      setListening(false);
      setVoiceError("Could not start microphone. Type your message below.");
    }
  };

  const handleStop = () => {
    if (abortRef.current) {
      abortRef.current.abort();
      abortRef.current = null;
    }
    setStreamStatus("Stopped.");
    setBusy(false);
  };

  const sendMessage = async (textOverride?: string, opts?: { isRetry?: boolean }) => {
    const text = (textOverride ?? input).trim();
    if (!text || busy) return;
    setError(null);
    setBusy(true);
    setStreamStatus("Connecting to MCP tools…");
    setLastPrompt(text);
    if (!opts?.isRetry) {
      setInput("");
    }
    setMessages((prev) => [
      ...prev,
      ...(opts?.isRetry ? [] : [{ role: "user" as const, content: text }]),
      { role: "assistant" as const, content: "" },
    ]);

    const controller = new AbortController();
    abortRef.current = controller;

    const updateStreamingReply = (updater: (prevText: string) => string) => {
      setMessages((prev) => {
        if (prev.length === 0) return prev;
        const copy = [...prev];
        const last = copy[copy.length - 1];
        if (last.role === "assistant") {
          copy[copy.length - 1] = { ...last, content: updater(last.content) };
        }
        return copy;
      });
    };

    try {
      const activeToken = await ensureAuth();
      const res = await fetch(`${API_BASE}/chat/stream`, {
        method: "POST",
        headers: buildUnsafeHeaders(activeToken),
        credentials: "include",
        body: JSON.stringify({ message: text, session_id: sessionId }),
        signal: controller.signal,
      });
      if (!res.ok || !res.body) {
        const body = await res.json().catch(() => ({}));
        throw new Error(body?.message ?? body?.detail?.message ?? `Chat failed (${res.status})`);
      }

      const reader = res.body.getReader();
      const decoder = new TextDecoder();
      let buffer = "";
      let currentEvent = "message";

      const processBlock = (block: string) => {
        const lines = block.split(/\r?\n/);
        let evName = currentEvent;
        const dataLines: string[] = [];
        for (const line of lines) {
          if (line.startsWith("event:")) {
            evName = line.slice(6).trim();
          } else if (line.startsWith("data:")) {
            dataLines.push(line.slice(5).trim());
          }
        }
        if (dataLines.length === 0) return;
        const rawData = dataLines.join("\n");
        let parsed: Record<string, unknown>;
        try {
          parsed = JSON.parse(rawData) as Record<string, unknown>;
        } catch {
          return;
        }
        if (evName === "status") {
          if (typeof parsed.session_id === "string") {
            setSessionId(parsed.session_id);
          }
          if (typeof parsed.message === "string") {
            setStreamStatus(parsed.message);
          }
        } else if (evName === "tool") {
          const entry = parsed as unknown as ToolTraceEntry;
          setToolTrace((prev) => [...prev, entry]);
        } else if (evName === "token") {
          if (typeof parsed.delta === "string") {
            const delta = parsed.delta;
            updateStreamingReply((prevText) => prevText + delta);
          }
        } else if (evName === "done") {
          const data = parsed as unknown as ChatResponse;
          setSessionId(data.session_id);
          updateStreamingReply(() => data.reply);
          setToolTrace(data.tool_trace);
          setCart(data.cart);
          setPendingPreview(data.pending_preview);
          setHvAck(false);
          if (data.order) {
            activatePlacedOrder(data.order);
          }
          setStreamStatus(null);
          speakReply(data.reply);
        } else if (evName === "error") {
          const msg =
            typeof parsed.message === "string" ? parsed.message : "Streaming request failed.";
          throw new Error(msg);
        }
        currentEvent = "message";
      };

      while (true) {
        const { done, value } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });
        const parts = buffer.split(/\r?\n\r?\n/);
        buffer = parts.pop() ?? "";
        for (const part of parts) {
          if (part.trim()) {
            processBlock(part);
          }
        }
      }
      if (buffer.trim()) {
        processBlock(buffer);
      }
    } catch (err) {
      if ((err as Error).name === "AbortError") {
        setStreamStatus("Stopped.");
        updateStreamingReply((prevText) =>
          prevText ? `${prevText}\n\n[Stopped by user]` : "[Stopped by user]",
        );
      } else {
        setError((err as Error).message);
        setStreamStatus(null);
        setMessages((prev) => {
          if (prev.length === 0) return prev;
          const last = prev[prev.length - 1];
          if (last.role === "assistant" && !last.content) {
            return prev.slice(0, -1);
          }
          return prev;
        });
      }
    } finally {
      abortRef.current = null;
      setBusy(false);
    }
  };

  const handleConfirm = async (confirmed: boolean) => {
    if ((!token && !accountUser) || !sessionId || !pendingPreview || busy) return;
    setError(null);
    setBusy(true);
    try {
      const res = await fetch(`${API_BASE}/chat/confirm`, {
        method: "POST",
        headers: buildUnsafeHeaders(token),
        credentials: "include",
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
    <main
      id="main-content"
      className="mx-auto flex w-full max-w-6xl flex-col gap-5 px-3 py-4 pb-24 sm:px-6 sm:py-6 sm:pb-8"
    >
      <header className="flex flex-wrap items-center justify-between gap-3 rounded-2xl border border-orange-200/80 bg-white/90 px-4 py-4 shadow-sm backdrop-blur dark:border-stone-800 dark:bg-stone-900/90">
        <div>
          <div className="flex items-center gap-2">
            <span
              aria-hidden="true"
              className="inline-flex h-8 w-8 items-center justify-center rounded-lg bg-orange-600 text-sm font-bold text-white"
            >
              TG
            </span>
            <h1 className="text-xl font-bold tracking-tight text-stone-900 sm:text-2xl dark:text-stone-50">
              Twiggy Genie
            </h1>
          </div>
          <p className="mt-1 text-xs text-stone-600 sm:text-sm dark:text-stone-400">
            Allergen-safe ordering via FastMCP. Only{" "}
            <strong className="text-stone-900 dark:text-stone-100">Confirm</strong> unlocks{" "}
            <code className="rounded bg-orange-100 px-1 text-orange-900 dark:bg-stone-800 dark:text-orange-300">
              place_order
            </code>
            .
          </p>
        </div>
        <nav aria-label="Primary navigation" className="flex flex-wrap gap-2">
          <Link
            href="/"
            className="inline-flex min-h-[40px] items-center rounded-lg border border-stone-300 bg-white px-3 py-1.5 text-sm font-medium text-stone-800 hover:bg-stone-100 dark:border-stone-700 dark:bg-stone-900 dark:text-stone-100 dark:hover:bg-stone-800"
          >
            ← Restaurants
          </Link>
          <Link
            href="/profile"
            className="inline-flex min-h-[40px] items-center rounded-lg border border-stone-300 bg-white px-3 py-1.5 text-sm font-medium text-stone-800 hover:bg-stone-100 dark:border-stone-700 dark:bg-stone-900 dark:text-stone-100 dark:hover:bg-stone-800"
          >
            Profile &amp; MCP
          </Link>
        </nav>
      </header>

      <ServerStatusBanner />

      <section className="rounded-lg border border-zinc-200 bg-zinc-50 p-4 dark:border-zinc-800 dark:bg-zinc-900/50">
        {accountUser ? (
          <div className="flex flex-wrap items-center justify-between gap-3 text-sm">
            <span>
              Signed in as <strong>{accountUser.email}</strong> ({accountUser.diet},{" "}
              {accountUser.city})
            </span>
            <button
              type="button"
              onClick={handleLogout}
              disabled={busy}
              className="rounded border border-zinc-300 bg-white px-3 py-1.5 text-xs font-medium hover:bg-zinc-100 dark:border-zinc-700 dark:bg-zinc-900"
            >
              Log out
            </button>
          </div>
        ) : (
          <form
            onSubmit={(e) => {
              e.preventDefault();
              void handleAccountSubmit();
            }}
            className="flex flex-wrap items-end gap-2"
          >
            <div className="flex gap-1 self-center">
              <button
                type="button"
                onClick={() => setAuthTab("login")}
                className={`rounded px-2.5 py-1 text-xs font-medium ${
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
                className={`rounded px-2.5 py-1 text-xs font-medium ${
                  authTab === "signup"
                    ? "bg-zinc-900 text-white dark:bg-zinc-100 dark:text-zinc-900"
                    : "border border-zinc-300 dark:border-zinc-700"
                }`}
              >
                Sign up
              </button>
            </div>
            {authTab === "signup" && (
              <input
                type="text"
                value={authName}
                onChange={(e) => setAuthName(e.target.value)}
                placeholder="Name (optional)"
                aria-label="Display name"
                className="w-36 rounded border border-zinc-300 bg-white px-2.5 py-1.5 text-sm dark:border-zinc-700 dark:bg-zinc-900"
              />
            )}
            <input
              type="email"
              value={authEmail}
              onChange={(e) => setAuthEmail(e.target.value)}
              placeholder="Email"
              aria-label="Email"
              required
              className="w-48 rounded border border-zinc-300 bg-white px-2.5 py-1.5 text-sm dark:border-zinc-700 dark:bg-zinc-900"
            />
            <input
              type="password"
              value={authPassword}
              onChange={(e) => setAuthPassword(e.target.value)}
              placeholder="Password (8+ chars)"
              aria-label="Password"
              required
              minLength={authTab === "signup" ? 8 : 1}
              className="w-40 rounded border border-zinc-300 bg-white px-2.5 py-1.5 text-sm dark:border-zinc-700 dark:bg-zinc-900"
            />
            <button
              type="submit"
              disabled={busy}
              className="rounded bg-zinc-900 px-3 py-1.5 text-sm font-medium text-white hover:bg-zinc-700 disabled:opacity-50 dark:bg-zinc-100 dark:text-zinc-900"
            >
              {authTab === "signup" ? "Create Account" : "Log in"}
            </button>
          </form>
        )}
      </section>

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
          onClick={() => void startFreshProfile()}
          disabled={busy}
          className="min-h-[40px] rounded-md bg-orange-600 px-3.5 py-1.5 text-sm font-medium text-white hover:bg-orange-500 disabled:opacity-50"
        >
          {token ? "New profile session" : "Start session"}
        </button>
        {token && (
          <span className="text-xs font-medium text-emerald-700 dark:text-emerald-400">
            Session active ({diet}, {city})
          </span>
        )}
        <div
          role="group"
          aria-label="One-click demo profiles"
          className="mt-2 flex w-full flex-wrap items-center gap-2 border-t border-stone-200 pt-2.5 dark:border-stone-800"
        >
          <span className="text-xs font-medium text-stone-600 dark:text-stone-400">
            One-click demo:
          </span>
          {DEMO_PROFILES.map((preset) => (
            <button
              key={preset.label}
              type="button"
              disabled={busy}
              onClick={() => void startFreshProfile(preset)}
              className="rounded-full border border-orange-300 bg-orange-50 px-3 py-1 text-xs font-medium text-orange-900 hover:bg-orange-100 disabled:opacity-50 dark:border-orange-800 dark:bg-orange-950/40 dark:text-orange-200"
            >
              {preset.label}
            </button>
          ))}
        </div>
      </section>

      {error && (
        <div
          role="alert"
          className="rounded-md border border-red-300 bg-red-50 px-4 py-3 text-sm text-red-800 dark:border-red-800 dark:bg-red-950 dark:text-red-200"
        >
          {error}
        </div>
      )}

      {usualSuggestion && (
        <section
          aria-label="Your usual suggestion"
          className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-indigo-200 bg-indigo-50 px-4 py-3 text-sm dark:border-indigo-900 dark:bg-indigo-950/30"
        >
          <div>
            <p className="font-semibold text-indigo-950 dark:text-indigo-100">
              Your usual ({usualSuggestion.meal_window}):{" "}
              {usualSuggestion.items.map((it) => `${it.quantity}× ${it.dish_name}`).join(", ")} from{" "}
              {usualSuggestion.restaurant_name}
            </p>
            <p className="text-xs text-indigo-800 dark:text-indigo-300">
              {usualSuggestion.reason} · Est. {formatInr(usualSuggestion.estimated_subtotal_paise)} ·
              Previewed safely before ordering
            </p>
          </div>
          <div className="flex gap-2">
            <button
              type="button"
              disabled={busy}
              onClick={() => {
                const desc = usualSuggestion.items
                  .map((it) => `${it.quantity} ${it.dish_name}`)
                  .join(" and ");
                void sendMessage(
                  `Prepare my usual: ${desc} from ${usualSuggestion.restaurant_name} and preview`,
                );
              }}
              className="rounded-md bg-indigo-700 px-3 py-1.5 text-xs font-medium text-white hover:bg-indigo-600 disabled:opacity-50"
            >
              Preview usual
            </button>
            <button
              type="button"
              disabled={busy}
              onClick={() => void handleClearUsual()}
              className="rounded-md border border-indigo-300 px-3 py-1.5 text-xs font-medium text-indigo-900 hover:bg-indigo-100 dark:border-indigo-700 dark:text-indigo-200"
            >
              Clear
            </button>
          </div>
        </section>
      )}

      {contextualSuggestions && contextualSuggestions.suggestions.length > 0 && (
        <section
          aria-label="Time and weather suggestions"
          className="rounded-xl border border-stone-200 bg-white/90 px-4 py-3 text-xs shadow-sm dark:border-stone-800 dark:bg-stone-900/90"
        >
          <p className="font-semibold text-stone-800 dark:text-stone-200">
            Suggested for {contextualSuggestions.meal_window} in {contextualSuggestions.city} (
            {contextualSuggestions.weather_summary})
          </p>
          <div className="mt-2 flex flex-wrap gap-2">
            {contextualSuggestions.suggestions.slice(0, 4).map((item) => (
              <button
                key={item.dish_id}
                type="button"
                disabled={busy}
                onClick={() =>
                  void sendMessage(
                    `Prepare 1 ${item.dish_name} from ${item.restaurant_name} and preview`,
                  )
                }
                className="rounded-full border border-stone-300 bg-stone-50 px-3 py-1.5 text-xs font-medium text-stone-800 hover:border-orange-400 hover:bg-orange-50 disabled:opacity-50 dark:border-stone-700 dark:bg-stone-800 dark:text-stone-200"
              >
                {item.dish_name} · {formatInr(item.price_paise)} · {item.eta_minutes}m
              </button>
            ))}
          </div>
        </section>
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
            {busy && (
              <p className="text-xs text-zinc-500" role="status" aria-live="polite">
                {streamStatus ?? "Working via MCP tools…"}
              </p>
            )}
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
              <div
                aria-label="Safety receipt"
                className="mt-3 rounded-md border border-emerald-300 bg-emerald-50/80 p-3 text-xs dark:border-emerald-800 dark:bg-emerald-950/30"
              >
                <p className="font-semibold text-emerald-900 dark:text-emerald-200">
                  Safety Receipt ({pendingPreview.safety_receipt.all_passed ? "All Checks Passed" : "Review"})
                </p>
                <ul className="mt-1.5 flex flex-wrap gap-1.5">
                  {pendingPreview.safety_receipt.checks_passed.map((chk, idx) => (
                    <li
                      key={idx}
                      className="rounded-full bg-emerald-100 px-2 py-0.5 font-medium text-emerald-900 dark:bg-emerald-900 dark:text-emerald-100"
                    >
                      ✓ {chk}
                    </li>
                  ))}
                </ul>
                {pendingPreview.safety_receipt.excluded.length > 0 ? (
                  <div className="mt-2 border-t border-emerald-200 pt-2 dark:border-emerald-800">
                    <p className="font-medium text-stone-800 dark:text-stone-200">
                      Excluded unsafe dishes at {pendingPreview.restaurant_name} (
                      {pendingPreview.safety_receipt.excluded.length}):
                    </p>
                    <ul className="mt-1 space-y-1 text-stone-700 dark:text-stone-300">
                      {pendingPreview.safety_receipt.excluded.map((ex) => {
                        const why =
                          ex.violations && ex.violations.length > 0
                            ? ex.violations.map((v) => v.reason || v.detail).join("; ")
                            : "Blocked by diet or allergen rule";
                        return (
                          <li key={ex.dish_id}>
                            <span className="font-medium">{ex.name}</span> — {why}
                          </li>
                        );
                      })}
                    </ul>
                  </div>
                ) : (
                  <p className="mt-1.5 text-stone-600 dark:text-stone-400">
                    Excluded dishes: none at this restaurant.
                  </p>
                )}
              </div>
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
            <section
              aria-label="Live order tracking"
              className="rounded-lg border border-emerald-400 bg-emerald-50 p-4 text-sm dark:border-emerald-700 dark:bg-emerald-950/30"
            >
              <div className="flex flex-wrap items-center justify-between gap-2">
                <p className="font-semibold text-emerald-900 dark:text-emerald-200">
                  Order — {placedOrder.status}
                </p>
                <span className="rounded bg-emerald-100 px-2 py-0.5 text-xs font-medium text-emerald-900 dark:bg-emerald-900 dark:text-emerald-100">
                  {placedOrder.status === "DELIVERED" ||
                  placedOrder.status === "CANCELLED" ||
                  trackingState === "done"
                    ? "Complete"
                    : trackingState === "live"
                      ? "Live SSE"
                      : trackingState === "reconnecting"
                        ? "Reconnecting…"
                        : "Tracking"}
                </span>
              </div>
              <p className="mt-1 font-mono text-xs">{placedOrder.order_id}</p>
              <p className="mt-1">
                {placedOrder.restaurant_name} · {formatInr(placedOrder.total_paise)} · ETA{" "}
                {placedOrder.eta_minutes} min
              </p>
              <ol className="mt-3 grid grid-cols-5 gap-1.5 text-[11px]">
                {ORDER_STAGES.map((stage) => {
                  const currentIdx = ORDER_STAGES.indexOf(
                    placedOrder.status as (typeof ORDER_STAGES)[number],
                  );
                  const stageIdx = ORDER_STAGES.indexOf(stage);
                  const reached = currentIdx >= stageIdx;
                  return (
                    <li
                      key={stage}
                      className={`rounded border px-2 py-1 text-center font-medium ${
                        reached
                          ? "border-emerald-600 bg-emerald-600 text-white"
                          : "border-emerald-300 bg-white/60 text-zinc-500 dark:border-emerald-800 dark:bg-zinc-900/40"
                      }`}
                    >
                      {stage.replace(/_/g, " ")}
                    </li>
                  );
                })}
              </ol>
              {orderEvents.length > 0 && (
                <ul className="mt-3 space-y-1 text-xs text-emerald-950 dark:text-emerald-200">
                  {orderEvents.map((ev) => (
                    <li key={ev.status} className="flex justify-between gap-2">
                      <span>
                        <strong>{ev.status}</strong>
                        {ev.note ? ` — ${ev.note}` : ""}
                      </span>
                      <span className="font-mono text-[11px] text-zinc-600 dark:text-zinc-400">
                        {new Date(ev.occurred_at).toLocaleTimeString()}
                      </span>
                    </li>
                  ))}
                </ul>
              )}
            </section>
          )}

          <form
            onSubmit={(e) => {
              e.preventDefault();
              void sendMessage();
            }}
            className="flex flex-col gap-2"
          >
            <div className="flex flex-wrap gap-2">
              <input
                type="text"
                value={input}
                onChange={(e) => setInput(e.target.value)}
                placeholder={
                  pendingPreview
                    ? 'Edit or confirm (say/type "yes", "no", or changes)…'
                    : 'e.g. "veg biryani under ₹300" (type or use Mic)'
                }
                aria-label="Message Genie (editable voice transcript)"
                className="min-w-[200px] flex-1 rounded-md border border-stone-300 bg-white px-3 py-2 text-sm dark:border-stone-700 dark:bg-stone-900"
              />
              <button
                type="button"
                onClick={toggleVoiceInput}
                disabled={busy || !speechRecognitionSupported}
                aria-pressed={listening}
                aria-label={listening ? "Stop voice input" : "Start voice input"}
                title={
                  speechRecognitionSupported
                    ? "Speak into editable box"
                    : "Voice input unsupported in this browser"
                }
                className={`min-h-[40px] rounded-md border px-3 py-2 text-xs font-medium disabled:opacity-50 ${
                  listening
                    ? "border-red-500 bg-red-50 text-red-700 dark:border-red-700 dark:bg-red-950/40 dark:text-red-300"
                    : "border-stone-300 bg-white text-stone-800 hover:bg-stone-100 dark:border-stone-700 dark:bg-stone-900 dark:text-stone-200"
                }`}
              >
                {listening ? "Listening… (Stop Mic)" : "Mic"}
              </button>
              {busy ? (
                <button
                  type="button"
                  onClick={handleStop}
                  className="min-h-[40px] rounded-md border border-red-400 bg-red-50 px-4 py-2 text-sm font-medium text-red-700 hover:bg-red-100 dark:border-red-700 dark:bg-red-950/40 dark:text-red-300"
                >
                  Stop
                </button>
              ) : (
                <button
                  type="submit"
                  disabled={!input.trim()}
                  className="min-h-[40px] rounded-md bg-orange-600 px-4 py-2 text-sm font-medium text-white hover:bg-orange-500 disabled:opacity-50"
                >
                  Send
                </button>
              )}
              {!busy && lastPrompt && (error || streamStatus === "Stopped.") && (
                <button
                  type="button"
                  onClick={() => void sendMessage(lastPrompt, { isRetry: true })}
                  className="min-h-[40px] rounded-md border border-stone-300 px-3 py-2 text-sm font-medium hover:bg-stone-100 dark:border-stone-700 dark:hover:bg-stone-800"
                >
                  Retry
                </button>
              )}
            </div>
            <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-stone-600 dark:text-stone-400">
              <div className="flex items-center gap-3">
                <label className="inline-flex items-center gap-1.5">
                  <input
                    type="checkbox"
                    checked={ttsEnabled}
                    disabled={!speechSynthesisSupported}
                    onChange={(e) => {
                      setTtsEnabled(e.target.checked);
                      if (!e.target.checked && speechSynthesisSupported) {
                        window.speechSynthesis.cancel();
                      }
                    }}
                  />
                  Speak replies {speechSynthesisSupported ? "" : "(unsupported)"}
                </label>
                {!speechRecognitionSupported && (
                  <span>Voice input unsupported in this browser — type above.</span>
                )}
              </div>
              {voiceError && (
                <span role="status" className="text-amber-700 dark:text-amber-300">
                  {voiceError}
                </span>
              )}
            </div>
          </form>

          <details
            className="rounded-lg border border-zinc-200 p-4 dark:border-zinc-800"
            open={toolTrace.some(isSafetyBlockedStep)}
          >
            <summary className="flex cursor-pointer items-center justify-between text-sm font-semibold select-none">
              <span>Tool Trace via MCP ({toolTrace.length})</span>
              {toolTrace.some(isSafetyBlockedStep) && (
                <span className="rounded bg-amber-100 px-2 py-0.5 text-xs font-medium text-amber-900 dark:bg-amber-950 dark:text-amber-200">
                  Safety blocks: {toolTrace.filter(isSafetyBlockedStep).length}
                </span>
              )}
            </summary>
            {toolTrace.length === 0 ? (
              <p className="mt-2 text-xs text-zinc-500">No tool calls yet.</p>
            ) : (
              <ol className="mt-3 space-y-2 text-xs">
                {toolTrace.map((step, i) => {
                  const blocked = isSafetyBlockedStep(step);
                  return (
                    <li
                      key={i}
                      className={`rounded border p-2 ${
                        blocked
                          ? "border-amber-400 bg-amber-50 dark:border-amber-700 dark:bg-amber-950/30"
                          : "border-zinc-200 bg-zinc-50 dark:border-zinc-800 dark:bg-zinc-900/60"
                      }`}
                    >
                      <div className="flex items-center justify-between gap-2">
                        <div className="flex items-center gap-2">
                          <span className="font-mono font-semibold">{step.name}</span>
                          {blocked && (
                            <span className="rounded bg-red-100 px-1.5 py-0.5 text-[10px] font-semibold text-red-800 dark:bg-red-950 dark:text-red-200">
                              SAFETY BLOCK
                            </span>
                          )}
                        </div>
                        <span className="text-zinc-500">
                          {step.status} · {step.duration_ms.toFixed(1)} ms
                        </span>
                      </div>
                      <p className="mt-1 text-zinc-700 dark:text-zinc-300">{step.summary}</p>
                      <p className="mt-0.5 truncate font-mono text-[11px] text-zinc-500">
                        args: {JSON.stringify(step.args)}
                      </p>
                    </li>
                  );
                })}
              </ol>
            )}
          </details>
        </div>

        <aside id="live-cart" aria-label="Live cart" className="flex flex-col gap-4">
          <section className="rounded-xl border border-stone-200 bg-white p-4 shadow-sm dark:border-stone-800 dark:bg-stone-900">
            <h2 className="text-sm font-semibold">Live Cart (Server State)</h2>
            {cart.items.length === 0 ? (
              <p className="mt-2 text-xs text-stone-500">Cart is empty.</p>
            ) : (
              <>
                <p className="mt-1 text-xs text-stone-600 dark:text-stone-400">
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
                <div className="mt-3 flex justify-between border-t border-stone-200 pt-2 text-sm font-semibold dark:border-stone-800">
                  <span>Subtotal</span>
                  <span className="tabular-nums">{formatInr(cart.subtotal_paise)}</span>
                </div>
              </>
            )}
          </section>
        </aside>
      </div>

      {cart.item_count > 0 && (
        <div className="fixed inset-x-0 bottom-0 z-40 flex items-center justify-between border-t border-orange-200 bg-white/95 px-4 py-3 shadow-lg backdrop-blur lg:hidden dark:border-stone-800 dark:bg-stone-900/95">
          <div className="text-xs">
            <p className="font-semibold text-stone-900 dark:text-stone-100">
              {cart.item_count} item{cart.item_count === 1 ? "" : "s"} ·{" "}
              {formatInr(cart.subtotal_paise)}
            </p>
            <p className="text-stone-600 dark:text-stone-400">{cart.restaurant_name}</p>
          </div>
          <a
            href="#live-cart"
            className="inline-flex min-h-[40px] items-center rounded-lg bg-orange-600 px-3.5 py-2 text-xs font-semibold text-white hover:bg-orange-500"
          >
            View Cart
          </a>
        </div>
      )}
    </main>
  );
}
