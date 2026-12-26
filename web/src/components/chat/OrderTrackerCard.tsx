"use client";

import { PartyPopper, Radio, WifiOff } from "lucide-react";
import { Badge, Button, Card, Stepper } from "@/components/ui";
import { safeDisplayText } from "@/lib/escape";
import type { PlacedOrder } from "@/lib/types";

const ORDER_STEPS = [
  { key: "PLACED", label: "Placed" },
  { key: "ACCEPTED", label: "Accepted" },
  { key: "PREPARING", label: "Preparing" },
  { key: "OUT_FOR_DELIVERY", label: "On the way" },
  { key: "DELIVERED", label: "Delivered" },
] as const;

export interface OrderStatusEventItem {
  order_id: string;
  status: string;
  note: string | null;
  occurred_at: string;
  remaining_eta_minutes: number | null;
  eta_minutes: number;
}

function formatInr(paise: number): string {
  return `₹${(paise / 100).toFixed(paise % 100 === 0 ? 0 : 2)}`;
}

export interface OrderTrackerCardProps {
  order: PlacedOrder;
  trackingState: "idle" | "live" | "reconnecting" | "done";
  events: OrderStatusEventItem[];
  busy?: boolean;
  onCancelOrder?: () => void;
}

export function OrderTrackerCard({
  order,
  trackingState,
  events,
  busy = false,
  onCancelOrder,
}: OrderTrackerCardProps) {
  const isDelivered = order.status === "DELIVERED";
  const isCancelled = order.status === "CANCELLED";
  const canCancel = (order.status === "PLACED" || order.status === "ACCEPTED") && !!onCancelOrder;

  const statusText =
    isDelivered || isCancelled || trackingState === "done"
      ? "Complete"
      : trackingState === "live"
        ? "Live"
        : trackingState === "reconnecting"
          ? "Reconnecting… using backup updates"
          : "Tracking";

  return (
    <Card
      elevated
      aria-label="Live order tracking"
      className={`animate-card-enter p-5 ${
        isDelivered
          ? "border-[var(--accent-leaf)]/50"
          : isCancelled
            ? "border-[var(--accent-chili)]/40"
            : "border-[var(--accent-leaf)]/35"
      }`}
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <p className="text-xs font-bold uppercase tracking-wider text-[var(--accent-leaf)]">
            Order Lifecycle
          </p>
          <h2 className="font-display text-lg font-bold text-[var(--text-primary)]">
            Order — {order.status.replace(/_/g, " ")}
          </h2>
        </div>
        <Badge tone={isCancelled ? "danger" : trackingState === "reconnecting" ? "warning" : "safe"}>
          {trackingState === "reconnecting" ? (
            <WifiOff className="h-3 w-3" aria-hidden="true" />
          ) : (
            <Radio className="h-3 w-3" aria-hidden="true" />
          )}
          {statusText}
        </Badge>
      </div>

      <p className="mt-1 font-mono text-[11px] text-[var(--text-muted)]">{order.order_id}</p>
      <p className="mt-1 text-sm font-medium text-[var(--text-primary)]">
        {safeDisplayText(order.restaurant_name)} ·{" "}
        <span className="tabular-nums font-bold">{formatInr(order.total_paise)}</span> ·{" "}
        <span className="tabular-nums">ETA {order.eta_minutes} min</span>
      </p>

      <div className="mt-4">
        <Stepper steps={ORDER_STEPS} currentKey={order.status} cancelled={isCancelled} />
      </div>

      {isDelivered && (
        <div className="mt-4 flex items-center gap-2.5 rounded-2xl border border-[var(--accent-leaf)]/30 bg-[var(--accent-leaf-soft)] px-4 py-3 text-sm font-semibold text-[var(--accent-leaf)]">
          <PartyPopper className="h-5 w-5 shrink-0" aria-hidden="true" />
          <span>Delivered! Enjoy your safe, allergen-checked meal.</span>
        </div>
      )}

      {events.length > 0 && (
        <ul className="mt-4 space-y-1.5 border-t border-[var(--border-subtle)] pt-3 text-xs">
          {events.map((ev) => (
            <li key={ev.status} className="flex items-center justify-between gap-2">
              <span className="text-[var(--text-primary)]">
                <strong>{ev.status}</strong>
                {ev.note ? ` — ${safeDisplayText(ev.note)}` : ""}
              </span>
              <span className="tabular-nums font-mono text-[11px] text-[var(--text-muted)]">
                {new Date(ev.occurred_at).toLocaleTimeString()}
              </span>
            </li>
          ))}
        </ul>
      )}

      {canCancel && (
        <div className="mt-4 flex justify-end border-t border-[var(--border-subtle)] pt-3">
          <Button variant="danger" size="sm" disabled={busy} onClick={onCancelOrder}>
            Cancel Order
          </Button>
        </div>
      )}
    </Card>
  );
}
