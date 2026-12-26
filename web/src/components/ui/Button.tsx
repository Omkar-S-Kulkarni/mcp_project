import type { ButtonHTMLAttributes } from "react";

export type ButtonVariant = "primary" | "confirm" | "secondary" | "danger" | "ghost";
export type ButtonSize = "sm" | "md" | "lg";

export interface ButtonProps extends ButtonHTMLAttributes<HTMLButtonElement> {
  variant?: ButtonVariant;
  size?: ButtonSize;
  loading?: boolean;
}

const VARIANT_CLASSES: Record<ButtonVariant, string> = {
  primary:
    "bg-[var(--accent-saffron)] text-white hover:bg-[var(--accent-saffron-hover)] shadow-sm",
  confirm:
    "bg-[var(--accent-leaf)] text-white hover:brightness-110 shadow-sm",
  secondary:
    "border border-[var(--border-strong)] bg-[var(--bg-surface)] text-[var(--text-primary)] hover:bg-[var(--bg-elevated)]",
  danger:
    "border border-[var(--accent-chili)]/30 bg-[var(--accent-chili-soft)] text-[var(--accent-chili)] hover:bg-[var(--accent-chili)] hover:text-white",
  ghost:
    "text-[var(--text-secondary)] hover:bg-[var(--bg-elevated)] hover:text-[var(--text-primary)]",
};

const SIZE_CLASSES: Record<ButtonSize, string> = {
  sm: "min-h-[44px] px-3.5 text-xs font-semibold rounded-xl",
  md: "min-h-[44px] px-4 py-2 text-sm font-semibold rounded-xl",
  lg: "min-h-[48px] px-5 py-2.5 text-sm font-semibold rounded-2xl",
};

export function Button({
  variant = "primary",
  size = "md",
  loading = false,
  disabled,
  className = "",
  children,
  type = "button",
  ...rest
}: ButtonProps) {
  return (
    <button
      type={type}
      disabled={disabled || loading}
      className={`inline-flex items-center justify-center gap-2 transition-all duration-150 active:scale-[0.98] disabled:cursor-not-allowed disabled:opacity-50 ${VARIANT_CLASSES[variant]} ${SIZE_CLASSES[size]} ${className}`}
      {...rest}
    >
      {loading && (
        <span
          aria-hidden="true"
          className="h-3.5 w-3.5 animate-spin rounded-full border-2 border-current border-t-transparent"
        />
      )}
      {children}
    </button>
  );
}
