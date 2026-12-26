"use client";

import {
  Mic,
  MicOff,
  RotateCcw,
  Send,
  ShieldCheck,
  ShoppingBag,
  Sparkles,
  Square,
} from "lucide-react";
import { useCallback, useEffect, useRef, useState, useSyncExternalStore } from "react";
import { CartPanel } from "@/components/chat/CartPanel";
import { OrderTrackerCard } from "@/components/chat/OrderTrackerCard";
import { PreviewReceiptCard } from "@/components/chat/PreviewReceiptCard";
import { ToolTraceTimeline } from "@/components/chat/ToolTraceTimeline";
import { Badge, Button, Card, Chip, DietMark, Sheet } from "@/components/ui";
import { API_BASE, fetchWithColdStartRetry } from "@/lib/api";
import { safeDisplayText } from "@/lib/escape";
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
  const [cartSheetOpen, setCartSheetOpen] = useState(false);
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

  const handleCancelOrder = async () => {
    if (!placedOrder || (!token && !accountUser) || busy) return;
    setError(null);
    setBusy(true);
    try {
      const res = await fetch(
        `${API_BASE}/orders/${encodeURIComponent(placedOrder.order_id)}/cancel`,
        {
          method: "POST",
          headers: buildUnsafeHeaders(token),
          credentials: "include",
          body: JSON.stringify({ reason: "Cancelled by user from Genie UI" }),
        },
      );
      const body = await res.json().catch(() => ({}));
      if (!res.ok) {
        throw new Error(body?.message ?? body?.detail?.message ?? `Cancel failed (${res.status})`);
      }
      setPlacedOrder((prev) => (prev ? { ...prev, status: String(body.status ?? "CANCELLED") } : prev));
      setTrackingState("done");
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="mx-auto flex w-full max-w-6xl flex-col gap-5 px-4 py-5 pb-28 sm:py-6 lg:pb-10">
      <Card className="p-4">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <div className="flex items-center gap-2">
              <Badge tone="safe">
                <ShieldCheck className="h-3.5 w-3.5" aria-hidden="true" />
                Code-Guarded MCP Chat
              </Badge>
              {token && (
                <Badge tone="saffron">
                  <DietMark diet={diet} />
                  <span>
                    {diet} · {city}
                  </span>
                </Badge>
              )}
            </div>
            <h1 className="font-display mt-1.5 text-2xl font-bold tracking-tight text-[var(--text-primary)]">
              Twiggy Genie
            </h1>
            <p className="text-xs text-[var(--text-secondary)]">
              Only <strong className="text-[var(--text-primary)]">Confirm</strong> unlocks{" "}
              <code className="rounded bg-[var(--bg-elevated)] px-1.5 py-0.5 font-mono text-[11px]">
                place_order
              </code>
              .
            </p>
          </div>

          {accountUser ? (
            <div className="flex flex-wrap items-center gap-3 text-xs">
              <span className="text-[var(--text-secondary)]">
                Signed in as{" "}
                <strong className="text-[var(--text-primary)]">{accountUser.email}</strong>
              </span>
              <Button variant="secondary" size="sm" onClick={handleLogout} disabled={busy}>
                Log out
              </Button>
            </div>
          ) : (
            <form
              onSubmit={(e) => {
                e.preventDefault();
                void handleAccountSubmit();
              }}
              className="flex flex-wrap items-center gap-2"
            >
              <div className="flex gap-1">
                <Chip selected={authTab === "login"} onClick={() => setAuthTab("login")}>
                  Log in
                </Chip>
                <Chip selected={authTab === "signup"} onClick={() => setAuthTab("signup")}>
                  Sign up
                </Chip>
              </div>
              {authTab === "signup" && (
                <input
                  type="text"
                  value={authName}
                  onChange={(e) => setAuthName(e.target.value)}
                  placeholder="Name"
                  aria-label="Display name"
                  className="min-h-[44px] w-32 rounded-xl border border-[var(--border-strong)] bg-[var(--bg-surface)] px-3 text-sm"
                />
              )}
              <input
                type="email"
                value={authEmail}
                onChange={(e) => setAuthEmail(e.target.value)}
                placeholder="Email"
                aria-label="Email"
                required
                className="min-h-[44px] w-44 rounded-xl border border-[var(--border-strong)] bg-[var(--bg-surface)] px-3 text-sm"
              />
              <input
                type="password"
                value={authPassword}
                onChange={(e) => setAuthPassword(e.target.value)}
                placeholder="Password"
                aria-label="Password"
                required
                minLength={authTab === "signup" ? 8 : 1}
                className="min-h-[44px] w-36 rounded-xl border border-[var(--border-strong)] bg-[var(--bg-surface)] px-3 text-sm"
              />
              <Button type="submit" size="sm" disabled={busy}>
                {authTab === "signup" ? "Create Account" : "Log in"}
              </Button>
            </form>
          )}
        </div>

        <div className="mt-4 flex flex-wrap items-end gap-3 border-t border-[var(--border-subtle)] pt-4">
          <label className="flex flex-col gap-1 text-xs font-semibold text-[var(--text-secondary)]">
            Diet
            <select
              value={diet}
              onChange={(e) => setDiet(e.target.value as typeof diet)}
              className="min-h-[44px] rounded-xl border border-[var(--border-strong)] bg-[var(--bg-surface)] px-3 text-sm text-[var(--text-primary)]"
            >
              <option value="veg">veg</option>
              <option value="jain">jain</option>
              <option value="eggetarian">eggetarian</option>
              <option value="nonveg">nonveg</option>
            </select>
          </label>
          <label className="flex flex-col gap-1 text-xs font-semibold text-[var(--text-secondary)]">
            City
            <select
              value={city}
              onChange={(e) => setCity(e.target.value)}
              className="min-h-[44px] rounded-xl border border-[var(--border-strong)] bg-[var(--bg-surface)] px-3 text-sm text-[var(--text-primary)]"
            >
              <option value="Bengaluru">Bengaluru</option>
              <option value="Chennai">Chennai</option>
              <option value="Delhi">Delhi</option>
              <option value="Hyderabad">Hyderabad</option>
              <option value="Mumbai">Mumbai</option>
              <option value="Pune">Pune</option>
            </select>
          </label>
          <label className="flex flex-col gap-1 text-xs font-semibold text-[var(--text-secondary)]">
            Allergens
            <input
              type="text"
              value={allergensText}
              onChange={(e) => setAllergensText(e.target.value)}
              placeholder="e.g. peanut, dairy"
              className="min-h-[44px] w-44 rounded-xl border border-[var(--border-strong)] bg-[var(--bg-surface)] px-3 text-sm text-[var(--text-primary)]"
            />
          </label>
          <label className="flex flex-col gap-1 text-xs font-semibold text-[var(--text-secondary)]">
            Budget (₹)
            <input
              type="number"
              min={50}
              value={budget}
              onChange={(e) => setBudget(Number(e.target.value) || 500)}
              className="tabular-nums min-h-[44px] w-24 rounded-xl border border-[var(--border-strong)] bg-[var(--bg-surface)] px-3 text-sm text-[var(--text-primary)]"
            />
          </label>
          <Button onClick={() => void startFreshProfile()} disabled={busy}>
            {token ? "New profile session" : "Start session"}
          </Button>
        </div>

        <div
          role="group"
          aria-label="One-click demo profiles"
          className="mt-3 flex flex-wrap items-center gap-2 border-t border-[var(--border-subtle)] pt-3"
        >
          <span className="text-xs font-semibold text-[var(--text-muted)]">One-click demo:</span>
          {DEMO_PROFILES.map((preset) => (
            <Chip
              key={preset.label}
              disabled={busy}
              onClick={() => void startFreshProfile(preset)}
            >
              <DietMark diet={preset.diet} />
              <span>{preset.label}</span>
            </Chip>
          ))}
        </div>
      </Card>

      {error && (
        <div
          role="alert"
          className="rounded-2xl border border-[var(--accent-chili)]/35 bg-[var(--accent-chili-soft)] px-4 py-3 text-sm font-medium text-[var(--accent-chili)]"
        >
          {error}
        </div>
      )}

      {usualSuggestion && (
        <Card
          aria-label="Your usual suggestion"
          className="flex flex-wrap items-center justify-between gap-3 p-4"
        >
          <div>
            <p className="flex items-center gap-1.5 text-sm font-bold text-[var(--text-primary)]">
              <Sparkles className="h-4 w-4 text-[var(--accent-saffron)]" aria-hidden="true" />
              Your usual ({usualSuggestion.meal_window}):{" "}
              {usualSuggestion.items
                .map((it) => `${it.quantity}× ${safeDisplayText(it.dish_name)}`)
                .join(", ")}{" "}
              from {safeDisplayText(usualSuggestion.restaurant_name)}
            </p>
            <p className="mt-0.5 text-xs text-[var(--text-secondary)]">
              {usualSuggestion.reason} · Est.{" "}
              <span className="tabular-nums">
                {formatInr(usualSuggestion.estimated_subtotal_paise)}
              </span>{" "}
              · Previewed safely before ordering
            </p>
          </div>
          <div className="flex gap-2">
            <Button
              size="sm"
              disabled={busy}
              onClick={() => {
                const desc = usualSuggestion.items
                  .map((it) => `${it.quantity} ${it.dish_name}`)
                  .join(" and ");
                void sendMessage(
                  `Prepare my usual: ${desc} from ${usualSuggestion.restaurant_name} and preview`,
                );
              }}
            >
              Preview usual
            </Button>
            <Button
              variant="secondary"
              size="sm"
              disabled={busy}
              onClick={() => void handleClearUsual()}
            >
              Clear
            </Button>
          </div>
        </Card>
      )}

      {contextualSuggestions && contextualSuggestions.suggestions.length > 0 && (
        <Card aria-label="Time and weather suggestions" className="p-4">
          <p className="text-xs font-bold uppercase tracking-wider text-[var(--text-muted)]">
            Suggested for {contextualSuggestions.meal_window} in {contextualSuggestions.city} (
            {contextualSuggestions.weather_summary})
          </p>
          <div className="mt-2.5 flex flex-wrap gap-2">
            {contextualSuggestions.suggestions.slice(0, 4).map((item) => (
              <Chip
                key={item.dish_id}
                disabled={busy}
                onClick={() =>
                  void sendMessage(
                    `Prepare 1 ${item.dish_name} from ${item.restaurant_name} and preview`,
                  )
                }
              >
                <span>{safeDisplayText(item.dish_name)}</span>
                <span className="tabular-nums text-[var(--text-muted)]">
                  · {formatInr(item.price_paise)} · {item.eta_minutes}m
                </span>
              </Chip>
            ))}
          </div>
        </Card>
      )}

      <div className="grid gap-6 lg:grid-cols-12">
        <div className="flex flex-col gap-4 lg:col-span-8">
          <Card className="flex min-h-[380px] flex-col gap-3 p-4 sm:p-5">
            {messages.length === 0 ? (
              <div className="my-auto py-8 text-center">
                <p className="font-display text-lg font-semibold text-[var(--text-primary)]">
                  What are you craving today?
                </p>
                <p className="mt-1 text-xs text-[var(--text-secondary)]">
                  Try English, Hinglish, or tap Mic. Genie enforces your diet &amp; allergens in
                  code.
                </p>
                <div className="mt-4 flex flex-wrap justify-center gap-2">
                  <Chip onClick={() => void sendMessage("veg biryani under ₹300")}>
                    “veg biryani under ₹300”
                  </Chip>
                  <Chip onClick={() => void sendMessage("spicy veg dish under 300, no peanuts")}>
                    “spicy veg dish under 300, no peanuts”
                  </Chip>
                  <Chip
                    onClick={() =>
                      void sendMessage("kuch teekha 300 ke andar, peanut bilkul nahi")
                    }
                  >
                    “kuch teekha 300 ke andar, peanut bilkul nahi”
                  </Chip>
                </div>
              </div>
            ) : (
              messages.map((msg, idx) => {
                const isLastAssistant =
                  busy && msg.role === "assistant" && idx === messages.length - 1;
                return (
                  <div
                    key={idx}
                    className={`max-w-[88%] rounded-2xl px-4 py-3 text-sm leading-relaxed whitespace-pre-wrap ${
                      msg.role === "user"
                        ? "self-end bg-[var(--accent-saffron)] text-white shadow-xs"
                        : "self-start border border-[var(--border-subtle)] bg-[var(--bg-elevated)] text-[var(--text-primary)]"
                    }${isLastAssistant ? " streaming-caret" : ""}`}
                  >
                    {safeDisplayText(msg.content)}
                  </div>
                );
              })
            )}

            {busy && (
              <p
                className="flex items-center gap-2 text-xs font-semibold text-[var(--accent-saffron)]"
                role="status"
                aria-live="polite"
              >
                <span
                  className="h-2 w-2 animate-ping rounded-full bg-[var(--accent-saffron)]"
                  aria-hidden="true"
                />
                {streamStatus ?? "Genie is checking your allergies and searching via MCP…"}
              </p>
            )}
          </Card>

          {pendingPreview && (
            <PreviewReceiptCard
              preview={pendingPreview}
              hvAck={hvAck}
              onHvAckChange={setHvAck}
              busy={busy}
              onConfirm={(approved) => void handleConfirm(approved)}
            />
          )}

          {placedOrder && (
            <OrderTrackerCard
              order={placedOrder}
              trackingState={trackingState}
              events={orderEvents}
              busy={busy}
              onCancelOrder={() => void handleCancelOrder()}
            />
          )}

          <Card className="p-3.5">
            <form
              onSubmit={(e) => {
                e.preventDefault();
                void sendMessage();
              }}
              className="flex flex-col gap-2.5"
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
                  className="min-h-[44px] min-w-[200px] flex-1 rounded-xl border border-[var(--border-strong)] bg-[var(--bg-surface)] px-3.5 text-sm text-[var(--text-primary)] placeholder:text-[var(--text-muted)]"
                />
                <Button
                  variant={listening ? "danger" : "secondary"}
                  onClick={toggleVoiceInput}
                  disabled={busy || !speechRecognitionSupported}
                  aria-pressed={listening}
                  aria-label={listening ? "Stop voice input" : "Start voice input"}
                  title={
                    speechRecognitionSupported
                      ? "Speak into editable box"
                      : "Voice input unsupported in this browser"
                  }
                >
                  {listening ? <MicOff className="h-4 w-4" /> : <Mic className="h-4 w-4" />}
                  <span className="hidden sm:inline">{listening ? "Stop Mic" : "Mic"}</span>
                </Button>
                {busy ? (
                  <Button variant="danger" onClick={handleStop}>
                    <Square className="h-4 w-4" />
                    Stop
                  </Button>
                ) : (
                  <Button type="submit" disabled={!input.trim()}>
                    <Send className="h-4 w-4" />
                    Send
                  </Button>
                )}
                {!busy && lastPrompt && (error || streamStatus === "Stopped.") && (
                  <Button
                    variant="secondary"
                    onClick={() => void sendMessage(lastPrompt, { isRetry: true })}
                  >
                    <RotateCcw className="h-4 w-4" />
                    Retry
                  </Button>
                )}
              </div>

              <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-[var(--text-muted)]">
                <div className="flex flex-wrap items-center gap-3">
                  <label className="inline-flex min-h-[32px] cursor-pointer items-center gap-1.5">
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
                      className="h-4 w-4 accent-[var(--accent-saffron)]"
                    />
                    Speak replies {speechSynthesisSupported ? "" : "(unsupported)"}
                  </label>
                  {!speechRecognitionSupported && (
                    <span>Voice input unsupported in this browser — type above.</span>
                  )}
                </div>
                {voiceError && (
                  <span role="status" className="font-medium text-[var(--accent-saffron)]">
                    {voiceError}
                  </span>
                )}
              </div>
            </form>
          </Card>

          <ToolTraceTimeline trace={toolTrace} />
        </div>

        <aside id="live-cart" aria-label="Live cart" className="hidden lg:block lg:col-span-4">
          <div className="sticky top-24">
            <CartPanel cart={cart} />
          </div>
        </aside>
      </div>

      {cart.item_count > 0 && (
        <div className="fixed inset-x-0 bottom-0 z-40 flex items-center justify-between border-t border-[var(--border-subtle)] bg-[var(--bg-surface)]/95 px-4 py-3 shadow-[var(--shadow-elevated)] backdrop-blur lg:hidden">
          <div className="text-xs">
            <p className="tabular-nums font-bold text-[var(--text-primary)]">
              {cart.item_count} item{cart.item_count === 1 ? "" : "s"} ·{" "}
              {formatInr(cart.subtotal_paise)}
            </p>
            <p className="text-[var(--text-secondary)]">
              {safeDisplayText(cart.restaurant_name ?? "")}
            </p>
          </div>
          <Button size="sm" onClick={() => setCartSheetOpen(true)}>
            <ShoppingBag className="h-4 w-4" />
            View Cart
          </Button>
        </div>
      )}

      <Sheet open={cartSheetOpen} onClose={() => setCartSheetOpen(false)} title="Live Cart">
        <CartPanel cart={cart} />
      </Sheet>
    </div>
  );
}
