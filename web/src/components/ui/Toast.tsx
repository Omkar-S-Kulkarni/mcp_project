"use client";

import { AlertCircle, CheckCircle2, X } from "lucide-react";

export interface ToastProps {
  message: string;
  tone?: "safe" | "danger" | "neutral";
  onClose?: () => void;
}

export function Toast({ message, tone = "neutral", onClose }: ToastProps) {
  const Icon = tone === "danger" ? AlertCircle : CheckCircle2;
  const toneClass =
    tone === "safe"
      ? "border-[var(--accent-leaf)]/40 bg-[var(--bg-surface)] text-[var(--accent-leaf)]"
      : tone === "danger"
        ? "border-[var(--accent-chili)]/40 bg-[var(--bg-surface)] text-[var(--accent-chili)]"
        : "border-[var(--border-strong)] bg-[var(--bg-surface)] text-[var(--text-primary)]";

  return (
    <div
      role="status"
      aria-live="polite"
      className={`flex items-center justify-between gap-3 rounded-2xl border px-4 py-3 text-sm font-medium shadow-[var(--shadow-elevated)] ${toneClass}`}
    >
      <div className="flex items-center gap-2">
        <Icon className="h-4 w-4 shrink-0" aria-hidden="true" />
        <span className="text-[var(--text-primary)]">{message}</span>
      </div>
      {onClose && (
        <button
          type="button"
          onClick={onClose}
          aria-label="Dismiss notification"
          className="inline-flex h-8 w-8 items-center justify-center rounded-lg text-[var(--text-muted)] hover:bg-[var(--bg-elevated)]"
        >
          <X className="h-4 w-4" />
        </button>
      )}
    </div>
  );
}
