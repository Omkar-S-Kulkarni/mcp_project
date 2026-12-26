import type { HTMLAttributes } from "react";

export type BadgeTone = "safe" | "danger" | "warning" | "saffron" | "neutral";

const TONE_CLASSES: Record<BadgeTone, string> = {
  safe: "border-[var(--accent-leaf)]/30 bg-[var(--accent-leaf-soft)] text-[var(--accent-leaf)]",
  danger:
    "border-[var(--accent-chili)]/30 bg-[var(--accent-chili-soft)] text-[var(--accent-chili)]",
  warning:
    "border-[var(--accent-turmeric)]/30 bg-[var(--accent-turmeric-soft)] text-[var(--accent-turmeric)]",
  saffron:
    "border-[var(--accent-saffron)]/30 bg-[var(--accent-saffron-soft)] text-[var(--accent-saffron)]",
  neutral:
    "border-[var(--border-subtle)] bg-[var(--bg-elevated)] text-[var(--text-secondary)]",
};

export interface BadgeProps extends HTMLAttributes<HTMLSpanElement> {
  tone?: BadgeTone;
}

export function Badge({ tone = "neutral", className = "", children, ...rest }: BadgeProps) {
  return (
    <span
      className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 text-xs font-semibold ${TONE_CLASSES[tone]} ${className}`}
      {...rest}
    >
      {children}
    </span>
  );
}

/** Standard Indian FSSAI-style dot-in-square dietary indicator (green/red/brown). */
export function DietMark({
  diet,
  size = "sm",
}: {
  diet: "veg" | "jain" | "eggetarian" | "egg" | "nonveg" | string;
  size?: "sm" | "md";
}) {
  const norm = diet.toLowerCase();
  const isVeg = norm === "veg" || norm === "jain";
  const isEgg = norm === "egg" || norm === "eggetarian";
  const color = isVeg ? "#15803d" : isEgg ? "#b45309" : "#b91c1c";
  const label = norm === "jain" ? "Jain" : isVeg ? "Veg" : isEgg ? "Egg" : "Non-Veg";
  const dim = size === "md" ? "h-4 w-4" : "h-3.5 w-3.5";
  const dot = size === "md" ? "h-2 w-2" : "h-1.5 w-1.5";

  return (
    <span
      title={label}
      aria-label={label}
      className={`inline-flex ${dim} shrink-0 items-center justify-center rounded-[4px] border-[1.5px]`}
      style={{ borderColor: color }}
    >
      <span className={`${dot} rounded-full`} style={{ backgroundColor: color }} />
    </span>
  );
}
