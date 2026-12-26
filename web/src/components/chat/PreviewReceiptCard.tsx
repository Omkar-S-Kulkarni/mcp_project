"use client";

import { AlertTriangle, CheckCircle2, Clock, Lock, ShieldCheck, XCircle } from "lucide-react";
import { useEffect, useState } from "react";
import { Badge, Button, Card } from "@/components/ui";
import { safeDisplayText } from "@/lib/escape";
import type { OrderPreview } from "@/lib/types";

function formatInr(paise: number): string {
  return `₹${(paise / 100).toFixed(paise % 100 === 0 ? 0 : 2)}`;
}

export interface PreviewReceiptCardProps {
  preview: OrderPreview;
  hvAck: boolean;
  onHvAckChange: (val: boolean) => void;
  busy: boolean;
  onConfirm: (approved: boolean) => void;
}

export function PreviewReceiptCard({
  preview,
  hvAck,
  onHvAckChange,
  busy,
  onConfirm,
}: PreviewReceiptCardProps) {
  const [secondsLeft, setSecondsLeft] = useState<number>(() =>
    Math.max(0, Math.floor((new Date(preview.expires_at).getTime() - Date.now()) / 1000)),
  );

  useEffect(() => {
    const update = () => {
      const diff = Math.floor((new Date(preview.expires_at).getTime() - Date.now()) / 1000);
      setSecondsLeft(Math.max(0, diff));
    };
    update();
    const id = setInterval(update, 1000);
    return () => clearInterval(id);
  }, [preview.expires_at]);

  const expired = secondsLeft <= 0;
  const canConfirm =
    !expired && (!preview.requires_high_value_confirm || hvAck);
  const mins = Math.floor(secondsLeft / 60);
  const secs = secondsLeft % 60;

  return (
    <Card
      elevated
      aria-label="Order preview"
      className="animate-card-enter border-2 border-[var(--accent-saffron)]/60 p-5"
    >
      <div className="flex flex-wrap items-start justify-between gap-2 border-b border-[var(--border-subtle)] pb-3">
        <div>
          <p className="flex items-center gap-1.5 text-xs font-bold uppercase tracking-wider text-[var(--accent-saffron)]">
            <Lock className="h-3.5 w-3.5" aria-hidden="true" />
            Human Confirmation Required
          </p>
          <h2 className="font-display mt-0.5 text-xl font-bold text-[var(--text-primary)]">
            Order Preview
          </h2>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <Badge tone={expired ? "danger" : "warning"}>
            <Clock className="h-3 w-3" aria-hidden="true" />
            <span className="tabular-nums">
              {expired ? "Preview expired" : `Expires in ${mins}:${String(secs).padStart(2, "0")}`}
            </span>
          </Badge>
          <Badge tone="neutral">
            <span className="tabular-nums">ETA {preview.eta_minutes} min</span>
          </Badge>
        </div>
      </div>

      <p className="mt-3 text-sm font-medium text-[var(--text-primary)]">
        {safeDisplayText(preview.restaurant_name)}{" "}
        <span className="text-xs text-[var(--text-muted)]">({preview.restaurant_id})</span> ·{" "}
        {safeDisplayText(preview.delivery_address)}
      </p>
      {preview.eta_breakdown && (
        <p className="mt-1 text-xs text-[var(--text-secondary)]">
          ETA breakdown: {safeDisplayText(preview.eta_breakdown.summary)}
        </p>
      )}

      <ul className="mt-3 divide-y divide-[var(--border-subtle)] rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)]/40 px-3.5 text-sm">
        {preview.items.map((item) => (
          <li key={item.dish_id} className="flex items-center justify-between gap-2 py-2.5">
            <span className="font-medium text-[var(--text-primary)]">
              {item.quantity} × {safeDisplayText(item.name)}
            </span>
            <span className="tabular-nums font-semibold text-[var(--text-primary)]">
              {formatInr(item.line_total_paise)}
            </span>
          </li>
        ))}
      </ul>

      <div className="mt-3 flex items-center justify-between px-1 text-base font-bold text-[var(--text-primary)]">
        <span>Total</span>
        <span className="tabular-nums text-lg">{formatInr(preview.total_paise)}</span>
      </div>

      <div
        aria-label="Safety receipt"
        className="mt-4 rounded-2xl border border-[var(--accent-leaf)]/30 bg-[var(--accent-leaf-soft)] p-3.5 text-xs"
      >
        <p className="flex items-center gap-1.5 font-bold text-[var(--accent-leaf)]">
          <ShieldCheck className="h-4 w-4" aria-hidden="true" />
          Safety Receipt ({preview.safety_receipt.all_passed ? "All Checks Passed" : "Review"})
        </p>
        <ul className="mt-2 flex flex-wrap gap-1.5">
          {preview.safety_receipt.checks_passed.map((chk, idx) => (
            <li
              key={idx}
              className="inline-flex items-center gap-1 rounded-full bg-[var(--bg-surface)] px-2.5 py-1 font-semibold text-[var(--accent-leaf)] shadow-xs"
            >
              <CheckCircle2 className="h-3 w-3" aria-hidden="true" />
              {chk}
            </li>
          ))}
        </ul>

        {preview.safety_receipt.excluded.length > 0 ? (
          <div className="mt-3 border-t border-[var(--accent-leaf)]/20 pt-2.5">
            <p className="font-bold text-[var(--text-primary)]">
              Left out &amp; why ({preview.safety_receipt.excluded.length} at{" "}
              {safeDisplayText(preview.restaurant_name)}):
            </p>
            <ul className="mt-1.5 space-y-1 text-[var(--text-secondary)]">
              {preview.safety_receipt.excluded.map((ex) => {
                const why =
                  ex.violations && ex.violations.length > 0
                    ? ex.violations.map((v) => v.reason || v.detail).join("; ")
                    : "Blocked by diet or allergen rule";
                return (
                  <li key={ex.dish_id} className="flex items-start gap-1.5">
                    <XCircle
                      className="mt-0.5 h-3.5 w-3.5 shrink-0 text-[var(--accent-chili)]"
                      aria-hidden="true"
                    />
                    <span>
                      <strong className="text-[var(--text-primary)]">
                        {safeDisplayText(ex.name)}
                      </strong>{" "}
                      — {safeDisplayText(why)}
                    </span>
                  </li>
                );
              })}
            </ul>
          </div>
        ) : (
          <p className="mt-2 text-[var(--text-secondary)]">
            Left out: none at this restaurant.
          </p>
        )}
      </div>

      {preview.warnings.length > 0 && (
        <ul className="mt-3 space-y-1 rounded-xl border border-[var(--accent-turmeric)]/30 bg-[var(--accent-turmeric-soft)] p-3 text-xs text-[var(--text-primary)]">
          {preview.warnings.map((w, i) => (
            <li key={i} className="flex items-start gap-1.5">
              <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0 text-[var(--accent-saffron)]" />
              <span>{safeDisplayText(w)}</span>
            </li>
          ))}
        </ul>
      )}

      {preview.requires_high_value_confirm && (
        <label className="mt-3 flex min-h-[44px] cursor-pointer items-center gap-2.5 rounded-xl border border-[var(--accent-turmeric)]/40 bg-[var(--accent-turmeric-soft)] px-3 py-2 text-xs font-semibold text-[var(--text-primary)]">
          <input
            type="checkbox"
            checked={hvAck}
            onChange={(e) => onHvAckChange(e.target.checked)}
            className="h-4 w-4 accent-[var(--accent-saffron)]"
          />
          I explicitly confirm placing this high-value order (over ₹2,000).
        </label>
      )}

      {expired && (
        <p className="mt-3 text-xs font-semibold text-[var(--accent-chili)]">
          This preview expired. Ask Genie to re-preview your cart before confirming.
        </p>
      )}

      <div className="mt-4 flex flex-wrap gap-3">
        <Button
          variant="confirm"
          size="lg"
          disabled={!canConfirm || busy}
          loading={busy}
          onClick={() => onConfirm(true)}
          className="flex-1 sm:flex-none"
        >
          Confirm &amp; Place Order
        </Button>
        <Button
          variant="secondary"
          size="lg"
          disabled={busy}
          onClick={() => onConfirm(false)}
        >
          Edit / Cancel
        </Button>
      </div>
    </Card>
  );
}
