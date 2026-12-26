import { Check } from "lucide-react";

export interface StepItem {
  key: string;
  label: string;
}

export interface StepperProps {
  steps: readonly StepItem[];
  currentKey: string;
  cancelled?: boolean;
}

export function Stepper({ steps, currentKey, cancelled = false }: StepperProps) {
  const activeIdx = steps.findIndex((s) => s.key === currentKey);

  return (
    <ol className="grid grid-cols-5 gap-1.5 sm:gap-2" aria-label="Order progress">
      {steps.map((step, idx) => {
        const done = !cancelled && activeIdx > idx;
        const active = !cancelled && activeIdx === idx;
        return (
          <li key={step.key} className="flex flex-col items-center text-center">
            <div className="relative flex w-full items-center justify-center">
              {idx > 0 && (
                <div
                  aria-hidden="true"
                  className={`absolute right-1/2 left-0 top-3.5 h-0.5 -translate-y-1/2 transition-colors duration-300 ${
                    done || active
                      ? "bg-[var(--accent-leaf)]"
                      : "bg-[var(--border-subtle)]"
                  }`}
                />
              )}
              {idx < steps.length - 1 && (
                <div
                  aria-hidden="true"
                  className={`absolute right-0 left-1/2 top-3.5 h-0.5 -translate-y-1/2 transition-colors duration-300 ${
                    done ? "bg-[var(--accent-leaf)]" : "bg-[var(--border-subtle)]"
                  }`}
                />
              )}
              <span
                className={`relative z-10 flex h-7 w-7 items-center justify-center rounded-full border text-xs font-bold transition-all duration-200 ${
                  cancelled
                    ? "border-[var(--border-subtle)] bg-[var(--bg-elevated)] text-[var(--text-muted)]"
                    : done
                      ? "border-[var(--accent-leaf)] bg-[var(--accent-leaf)] text-white"
                      : active
                        ? "pulse-step border-[var(--accent-saffron)] bg-[var(--accent-saffron)] text-white"
                        : "border-[var(--border-subtle)] bg-[var(--bg-surface)] text-[var(--text-muted)]"
                }`}
              >
                {done ? <Check className="h-3.5 w-3.5" /> : idx + 1}
              </span>
            </div>
            <span
              className={`mt-1.5 text-[10px] font-semibold leading-tight sm:text-[11px] ${
                active
                  ? "text-[var(--accent-saffron)]"
                  : done
                    ? "text-[var(--accent-leaf)]"
                    : "text-[var(--text-muted)]"
              }`}
            >
              {step.label}
            </span>
          </li>
        );
      })}
    </ol>
  );
}
