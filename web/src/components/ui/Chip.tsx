import type { ButtonHTMLAttributes } from "react";

export interface ChipProps extends ButtonHTMLAttributes<HTMLButtonElement> {
  selected?: boolean;
  tone?: "saffron" | "safe" | "danger" | "neutral";
}

export function Chip({
  selected = false,
  tone = "neutral",
  className = "",
  children,
  type = "button",
  ...rest
}: ChipProps) {
  const activeStyle =
    tone === "safe"
      ? "border-[var(--accent-leaf)] bg-[var(--accent-leaf-soft)] text-[var(--accent-leaf)]"
      : tone === "danger"
        ? "border-[var(--accent-chili)] bg-[var(--accent-chili-soft)] text-[var(--accent-chili)]"
        : "border-[var(--accent-saffron)] bg-[var(--accent-saffron-soft)] text-[var(--accent-saffron)]";

  return (
    <button
      type={type}
      aria-pressed={selected}
      className={`inline-flex min-h-[44px] items-center gap-1.5 rounded-full border px-3.5 py-1.5 text-xs font-semibold transition-all duration-150 ${
        selected
          ? activeStyle
          : "border-[var(--border-subtle)] bg-[var(--bg-surface)] text-[var(--text-secondary)] hover:border-[var(--border-strong)] hover:bg-[var(--bg-elevated)] hover:text-[var(--text-primary)]"
      } ${className}`}
      {...rest}
    >
      {children}
    </button>
  );
}
