"use client";

import { ShoppingBag } from "lucide-react";
import { Card, DietMark } from "@/components/ui";
import { safeDisplayText } from "@/lib/escape";
import type { CartState } from "@/lib/types";

function formatInr(paise: number): string {
  return `₹${(paise / 100).toFixed(paise % 100 === 0 ? 0 : 2)}`;
}

export function CartPanel({ cart }: { cart: CartState }) {
  return (
    <Card className="p-5">
      <div className="flex items-center justify-between gap-2 border-b border-[var(--border-subtle)] pb-3">
        <div className="flex items-center gap-2">
          <ShoppingBag className="h-4 w-4 text-[var(--accent-saffron)]" aria-hidden="true" />
          <h2 className="font-display text-base font-bold text-[var(--text-primary)]">
            Live Cart (Server State)
          </h2>
        </div>
        <span className="tabular-nums rounded-full bg-[var(--bg-elevated)] px-2.5 py-0.5 text-xs font-bold text-[var(--text-secondary)]">
          {cart.item_count} item{cart.item_count === 1 ? "" : "s"}
        </span>
      </div>

      {cart.items.length === 0 ? (
        <div className="py-6 text-center">
          <p className="text-sm font-medium text-[var(--text-secondary)]">Your cart is empty.</p>
          <p className="mt-1 text-xs text-[var(--text-muted)]">
            Items added via Genie or MCP tools appear here from live server state.
          </p>
        </div>
      ) : (
        <>
          <p className="mt-3 text-xs font-semibold text-[var(--text-secondary)]">
            {safeDisplayText(cart.restaurant_name ?? "")}{" "}
            <span className="text-[var(--text-muted)]">({cart.restaurant_id})</span>
          </p>
          <ul className="mt-3 divide-y divide-[var(--border-subtle)] text-sm">
            {cart.items.map((item) => (
              <li
                key={item.dish_id}
                className="animate-card-enter flex items-center justify-between gap-2 py-2.5"
              >
                <span className="flex items-center gap-2 text-[var(--text-primary)]">
                  <DietMark diet={item.veg_type} />
                  <span>
                    <strong className="tabular-nums">{item.quantity} ×</strong>{" "}
                    {safeDisplayText(item.name)}
                  </span>
                </span>
                <span className="tabular-nums font-semibold text-[var(--text-primary)]">
                  {formatInr(item.line_total_paise)}
                </span>
              </li>
            ))}
          </ul>
          <div className="mt-3 flex items-center justify-between border-t border-[var(--border-subtle)] pt-3 text-sm font-bold text-[var(--text-primary)]">
            <span>Subtotal</span>
            <span className="tabular-nums text-base">{formatInr(cart.subtotal_paise)}</span>
          </div>
          {cart.subtotal_paise > 200000 && (
            <p className="mt-2.5 rounded-xl border border-[var(--accent-turmeric)]/30 bg-[var(--accent-turmeric-soft)] px-3 py-2 text-xs font-medium text-[var(--text-primary)]">
              Orders above ₹2,000 require a second explicit confirmation in preview.
            </p>
          )}
        </>
      )}
    </Card>
  );
}
