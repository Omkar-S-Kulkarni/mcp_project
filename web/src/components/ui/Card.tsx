import type { HTMLAttributes } from "react";

export interface CardProps extends HTMLAttributes<HTMLDivElement> {
  elevated?: boolean;
  interactive?: boolean;
}

export function Card({
  elevated = false,
  interactive = false,
  className = "",
  children,
  ...rest
}: CardProps) {
  return (
    <div
      className={`rounded-[var(--radius-card)] border border-[var(--border-subtle)] bg-[var(--bg-surface)] text-[var(--text-primary)] ${
        elevated ? "shadow-[var(--shadow-elevated)]" : "shadow-[var(--shadow-card)]"
      } ${
        interactive
          ? "transition-transform duration-200 hover:-translate-y-0.5 hover:border-[var(--border-strong)]"
          : ""
      } ${className}`}
      {...rest}
    >
      {children}
    </div>
  );
}
