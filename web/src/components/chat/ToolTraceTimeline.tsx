"use client";

import { ChevronDown, ShieldAlert, Wrench } from "lucide-react";
import { useState } from "react";
import { Badge, Card } from "@/components/ui";
import { safeDisplayText } from "@/lib/escape";
import type { ToolTraceEntry } from "@/lib/types";

export function isSafetyBlockedStep(step: ToolTraceEntry): boolean {
  if (step.status === "blocked") return true;
  const upper = step.summary.toUpperCase();
  return (
    upper.includes("ALLERGEN_BLOCKED") ||
    upper.includes("DIET_BLOCKED") ||
    upper.includes("HIGH_VALUE_CONFIRM_REQUIRED")
  );
}

export function ToolTraceTimeline({ trace }: { trace: ToolTraceEntry[] }) {
  const [expanded, setExpanded] = useState(false);
  const blockCount = trace.filter(isSafetyBlockedStep).length;

  return (
    <Card className="overflow-hidden">
      <button
        type="button"
        onClick={() => setExpanded((v) => !v)}
        aria-expanded={expanded}
        className="flex min-h-[48px] w-full items-center justify-between gap-3 px-4 py-3 text-left transition-colors hover:bg-[var(--bg-elevated)]"
      >
        <span className="flex items-center gap-2 text-sm font-semibold text-[var(--text-primary)]">
          <Wrench className="h-4 w-4 text-[var(--accent-saffron)]" aria-hidden="true" />
          <span>Tool Trace via MCP ({trace.length})</span>
          {blockCount > 0 && (
            <Badge tone="danger">
              <ShieldAlert className="h-3 w-3" aria-hidden="true" />
              Safety blocks: {blockCount}
            </Badge>
          )}
        </span>
        <ChevronDown
          className={`h-4 w-4 text-[var(--text-muted)] transition-transform duration-200 ${
            expanded ? "rotate-180" : ""
          }`}
          aria-hidden="true"
        />
      </button>

      {expanded && (
        <div className="border-t border-[var(--border-subtle)] px-4 py-3">
          {trace.length === 0 ? (
            <p className="text-xs text-[var(--text-muted)]">No MCP tool calls yet in this turn.</p>
          ) : (
            <ol className="relative space-y-2.5 border-l-2 border-[var(--border-subtle)] pl-4 text-xs">
              {trace.map((step, i) => {
                const blocked = isSafetyBlockedStep(step);
                return (
                  <li
                    key={i}
                    className={`relative rounded-xl border p-3 ${
                      blocked
                        ? "border-[var(--accent-chili)]/40 bg-[var(--accent-chili-soft)]"
                        : "border-[var(--border-subtle)] bg-[var(--bg-elevated)]/60"
                    }`}
                  >
                    <span
                      aria-hidden="true"
                      className={`absolute top-4 -left-[21px] h-2.5 w-2.5 rounded-full border-2 border-[var(--bg-surface)] ${
                        blocked ? "bg-[var(--accent-chili)]" : "bg-[var(--accent-saffron)]"
                      }`}
                    />
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div className="flex items-center gap-2">
                        <span className="font-mono font-bold text-[var(--text-primary)]">
                          {step.name}
                        </span>
                        {blocked && <Badge tone="danger">SAFETY BLOCK</Badge>}
                      </div>
                      <span className="tabular-nums text-[11px] font-medium text-[var(--text-muted)]">
                        {step.status} · {step.duration_ms.toFixed(1)} ms
                      </span>
                    </div>
                    <p className="mt-1 text-[var(--text-primary)]">
                      {safeDisplayText(step.summary)}
                    </p>
                    <p className="mt-1 truncate font-mono text-[11px] text-[var(--text-muted)]">
                      args: {JSON.stringify(step.args)}
                    </p>
                  </li>
                );
              })}
            </ol>
          )}
        </div>
      )}
    </Card>
  );
}
