"use client";

import { ArrowRight, CheckCircle2, Lock, ShieldAlert, ShieldCheck, Sparkles, Terminal } from "lucide-react";
import Link from "next/link";
import { useEffect, useState } from "react";
import { Badge, Card, DietMark } from "@/components/ui";

const DEMO_STEPS = [
  {
    step: 1,
    role: "AI Proposes",
    label: "“spicy veg dish under ₹300, no peanuts”",
    detail: "Genie calls search_restaurants(city='Hyderabad', diet='veg', max_price=300)",
    badge: "MCP Tool Call",
    tone: "saffron" as const,
  },
  {
    step: 2,
    role: "Code Guards",
    label: "checkDish() blocks 2 peanut/non-veg items",
    detail: "Fail-closed allergen & diet matrix filters every dish before cart or preview.",
    badge: "0 Violations",
    tone: "safe" as const,
  },
  {
    step: 3,
    role: "Human Confirms",
    label: "Preview Card + Safety Receipt → Confirm",
    detail: "LangGraph interrupt() pauses until you click Confirm. No silent orders.",
    badge: "Gate Locked",
    tone: "warning" as const,
  },
] as const;

const QUICK_DEMOS = [
  {
    id: "veg_peanut",
    label: "Veg + Peanut Allergy",
    city: "Hyderabad",
    diet: "veg",
  },
  {
    id: "jain_strict",
    label: "Jain Strict",
    city: "Bengaluru",
    diet: "jain",
  },
  {
    id: "egg_mumbai",
    label: "Eggetarian",
    city: "Mumbai",
    diet: "eggetarian",
  },
  {
    id: "nonveg_shellfish",
    label: "Non-Veg + Shellfish Allergy",
    city: "Chennai",
    diet: "nonveg",
  },
] as const;

export function LandingHero() {
  const [activeStep, setActiveStep] = useState(0);

  useEffect(() => {
    const id = setInterval(() => {
      setActiveStep((s) => (s + 1) % DEMO_STEPS.length);
    }, 3200);
    return () => clearInterval(id);
  }, []);

  return (
    <section className="hero-mesh border-b border-[var(--border-subtle)] py-10 sm:py-14">
      <div className="mx-auto max-w-6xl px-4">
        <div className="grid items-center gap-8 lg:grid-cols-12">
          <div className="lg:col-span-7">
            <Badge tone="safe" className="mb-4">
              <ShieldCheck className="h-3.5 w-3.5" aria-hidden="true" />
              Code-Guarded MCP Food Ordering
            </Badge>
            <h1 className="font-display text-3xl font-bold tracking-tight text-[var(--text-primary)] sm:text-5xl sm:leading-[1.08]">
              The AI proposes.{" "}
              <span className="text-[var(--accent-saffron)]">The code guards.</span>{" "}
              You confirm.
            </h1>
            <p className="mt-4 max-w-2xl text-base leading-relaxed text-[var(--text-secondary)] sm:text-lg">
              Order across 120 Indian restaurants and 3,000 dishes in plain English, Hinglish, or
              voice—with fail-closed allergen &amp; diet checks enforced in deterministic Python code,
              never left to LLM guesswork.
            </p>

            <div className="mt-6 flex flex-wrap items-center gap-3">
              <Link
                href="/chat"
                className="inline-flex min-h-[48px] items-center gap-2 rounded-2xl bg-[var(--accent-saffron)] px-6 text-sm font-bold text-white shadow-sm transition-all hover:bg-[var(--accent-saffron-hover)]"
              >
                <Sparkles className="h-4 w-4" aria-hidden="true" />
                Order with Genie
                <ArrowRight className="h-4 w-4" aria-hidden="true" />
              </Link>
              <Link
                href="/judge"
                className="inline-flex min-h-[48px] items-center gap-2 rounded-2xl border border-[var(--border-strong)] bg-[var(--bg-surface)] px-5 text-sm font-semibold text-[var(--text-primary)] hover:bg-[var(--bg-elevated)]"
              >
                <ShieldAlert className="h-4 w-4 text-[var(--accent-saffron)]" aria-hidden="true" />
                Run 6 Judge Traps
              </Link>
              <Link
                href="/trust"
                className="inline-flex min-h-[48px] items-center gap-2 rounded-2xl px-4 text-sm font-semibold text-[var(--text-secondary)] hover:bg-[var(--bg-elevated)] hover:text-[var(--text-primary)]"
              >
                Trust Dashboard
              </Link>
              <Link
                href="/profile"
                className="inline-flex min-h-[48px] items-center gap-1.5 rounded-2xl px-4 text-sm font-semibold text-[var(--text-secondary)] hover:bg-[var(--bg-elevated)] hover:text-[var(--text-primary)]"
              >
                <Terminal className="h-4 w-4" aria-hidden="true" />
                MCP Setup
              </Link>
            </div>

            <div className="mt-7 grid gap-3 sm:grid-cols-3">
              <div className="rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-surface)]/80 p-3.5">
                <p className="flex items-center gap-1.5 text-xs font-bold text-[var(--accent-leaf)]">
                  <CheckCircle2 className="h-4 w-4" aria-hidden="true" />
                  Fail-Closed Safety
                </p>
                <p className="mt-1 text-xs text-[var(--text-secondary)]">
                  36,000 exhaustive dish × diet/allergen checks. Missing metadata blocks safely.
                </p>
              </div>
              <div className="rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-surface)]/80 p-3.5">
                <p className="flex items-center gap-1.5 text-xs font-bold text-[var(--accent-saffron)]">
                  <Lock className="h-4 w-4" aria-hidden="true" />
                  Human Confirm Gate
                </p>
                <p className="mt-1 text-xs text-[var(--text-secondary)]">
                  Single-use confirmation ID + LangGraph interrupt(). Second yes over ₹2,000.
                </p>
              </div>
              <div className="rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-surface)]/80 p-3.5">
                <p className="flex items-center gap-1.5 text-xs font-bold text-[var(--text-primary)]">
                  <Terminal className="h-4 w-4" aria-hidden="true" />
                  Pure MCP Boundary
                </p>
                <p className="mt-1 text-xs text-[var(--text-secondary)]">
                  8 typed tools at <code className="font-mono">/mcp</code> for Genie, Cursor &amp; VS Code.
                </p>
              </div>
            </div>
          </div>

          <div className="lg:col-span-5">
            <Card elevated className="overflow-hidden p-5">
              <div className="mb-3 flex items-center justify-between border-b border-[var(--border-subtle)] pb-3">
                <div>
                  <p className="text-xs font-bold uppercase tracking-wider text-[var(--accent-saffron)]">
                    Live Safety Flow
                  </p>
                  <p className="font-display text-base font-semibold">
                    “spicy veg dish under 300, no peanuts”
                  </p>
                </div>
                <Badge tone="safe">Live Guard</Badge>
              </div>

              <div className="space-y-2.5">
                {DEMO_STEPS.map((s, idx) => {
                  const isActive = idx === activeStep;
                  return (
                    <button
                      key={s.step}
                      type="button"
                      onClick={() => setActiveStep(idx)}
                      className={`w-full rounded-2xl border p-3.5 text-left transition-all ${
                        isActive
                          ? "border-[var(--accent-saffron)] bg-[var(--bg-elevated)] shadow-xs"
                          : "border-[var(--border-subtle)] bg-[var(--bg-surface)] opacity-80 hover:opacity-100"
                      }`}
                    >
                      <div className="flex items-center justify-between gap-2">
                        <span className="text-xs font-bold text-[var(--text-primary)]">
                          {s.step}. {s.role}
                        </span>
                        <Badge tone={s.tone}>{s.badge}</Badge>
                      </div>
                      <p className="mt-1 text-xs font-semibold text-[var(--text-primary)]">
                        {s.label}
                      </p>
                      <p className="mt-0.5 text-[11px] text-[var(--text-secondary)]">{s.detail}</p>
                    </button>
                  );
                })}
              </div>

              <div className="mt-4 border-t border-[var(--border-subtle)] pt-3">
                <p className="mb-2 text-[11px] font-bold uppercase tracking-wider text-[var(--text-muted)]">
                  Try as a demo user (1-click in Chat)
                </p>
                <div className="flex flex-wrap gap-1.5">
                  {QUICK_DEMOS.map((d) => (
                    <Link
                      key={d.id}
                      href={`/chat?demo=${d.id}`}
                      className="inline-flex min-h-[38px] items-center gap-1.5 rounded-full border border-[var(--border-subtle)] bg-[var(--bg-elevated)] px-3 text-xs font-semibold text-[var(--text-primary)] transition-colors hover:border-[var(--accent-saffron)]"
                    >
                      <DietMark diet={d.diet} />
                      <span>{d.label}</span>
                    </Link>
                  ))}
                </div>
              </div>
            </Card>
          </div>
        </div>
      </div>
    </section>
  );
}
