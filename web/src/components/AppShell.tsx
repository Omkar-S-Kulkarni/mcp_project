"use client";

import { Monitor, Moon, ShieldCheck, Sun } from "lucide-react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { Suspense } from "react";
import { ServerStatusBanner } from "@/components/ServerStatusBanner";
import { useTheme } from "@/components/ThemeProvider";

const NAV_ITEMS = [
  { href: "/", label: "Explore" },
  { href: "/chat", label: "Genie Chat" },
  { href: "/profile", label: "Profile & MCP" },
  { href: "/trust", label: "Trust" },
  { href: "/judge", label: "Judge" },
] as const;

function DesktopNav() {
  const pathname = usePathname();
  return (
    <nav aria-label="Primary navigation" className="hidden items-center gap-1 md:flex">
      {NAV_ITEMS.map((item) => {
        const active = item.href === "/" ? pathname === "/" : pathname?.startsWith(item.href);
        return (
          <Link
            key={item.href}
            href={item.href}
            className={`inline-flex min-h-[44px] items-center rounded-xl px-3.5 text-sm font-semibold transition-colors ${
              active
                ? "bg-[var(--accent-saffron-soft)] text-[var(--accent-saffron)]"
                : "text-[var(--text-secondary)] hover:bg-[var(--bg-elevated)] hover:text-[var(--text-primary)]"
            }`}
          >
            {item.label}
          </Link>
        );
      })}
    </nav>
  );
}

function MobileNav() {
  const pathname = usePathname();
  return (
    <nav
      aria-label="Mobile navigation"
      className="flex items-center gap-1 overflow-x-auto border-t border-[var(--border-subtle)] px-4 py-1.5 md:hidden"
    >
      {NAV_ITEMS.map((item) => {
        const active = item.href === "/" ? pathname === "/" : pathname?.startsWith(item.href);
        return (
          <Link
            key={item.href}
            href={item.href}
            className={`inline-flex min-h-[38px] shrink-0 items-center rounded-lg px-3 text-xs font-semibold ${
              active
                ? "bg-[var(--accent-saffron-soft)] text-[var(--accent-saffron)]"
                : "text-[var(--text-secondary)]"
            }`}
          >
            {item.label}
          </Link>
        );
      })}
    </nav>
  );
}

export function AppShell({ children }: { children: React.ReactNode }) {
  const { mode, cycleMode } = useTheme();

  const ThemeIcon = mode === "dark" ? Moon : mode === "light" ? Sun : Monitor;
  const themeLabel =
    mode === "dark" ? "Theme: Dark" : mode === "light" ? "Theme: Light" : "Theme: System";

  return (
    <div className="flex min-h-screen flex-col">
      <header className="sticky top-0 z-40 border-b border-[var(--border-subtle)] bg-[var(--bg-canvas)]/90 backdrop-blur-md">
        <div className="mx-auto flex max-w-6xl items-center justify-between gap-3 px-4 py-3">
          <Link
            href="/"
            className="flex min-h-[44px] items-center gap-2.5 rounded-xl pr-2 text-[var(--text-primary)]"
          >
            <span className="flex h-9 w-9 items-center justify-center rounded-xl bg-[var(--accent-saffron)] text-white shadow-sm">
              <ShieldCheck className="h-5 w-5" aria-hidden="true" />
            </span>
            <span className="leading-tight">
              <span className="font-display block text-base font-bold tracking-tight">
                Twiggy Genie
              </span>
              <span className="block text-[10px] font-semibold uppercase tracking-wider text-[var(--text-muted)]">
                Code-Guarded Ordering
              </span>
            </span>
          </Link>

          <Suspense fallback={<div className="hidden h-11 md:block" />}>
            <DesktopNav />
          </Suspense>

          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={cycleMode}
              aria-label={themeLabel}
              title={themeLabel}
              className="inline-flex min-h-[44px] min-w-[44px] items-center justify-center gap-1.5 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-surface)] px-3 text-xs font-semibold text-[var(--text-secondary)] transition-colors hover:border-[var(--border-strong)] hover:text-[var(--text-primary)]"
            >
              <ThemeIcon className="h-4 w-4" aria-hidden="true" />
              <span className="hidden sm:inline capitalize">{mode}</span>
            </button>
            <Link
              href="/chat"
              className="inline-flex min-h-[44px] items-center rounded-xl bg-[var(--accent-saffron)] px-3.5 text-xs font-bold text-white shadow-xs transition-colors hover:bg-[var(--accent-saffron-hover)] md:hidden"
            >
              Chat
            </Link>
          </div>
        </div>

        <Suspense fallback={<div className="h-10 md:hidden" />}>
          <MobileNav />
        </Suspense>
      </header>

      <div className="mx-auto w-full max-w-6xl px-4 pt-3">
        <ServerStatusBanner />
      </div>

      <div id="main-content" className="flex-1">
        {children}
      </div>

      <footer className="mt-12 border-t border-[var(--border-subtle)] bg-[var(--bg-surface)]/70">
        <div className="mx-auto flex max-w-6xl flex-wrap items-center justify-between gap-4 px-4 py-6 text-xs text-[var(--text-muted)]">
          <p className="font-medium">
            Twiggy Genie — <span className="text-[var(--text-primary)]">AI proposes, code guards, you confirm.</span>
          </p>
          <div className="flex flex-wrap items-center gap-4">
            <Link href="/trust" className="hover:text-[var(--text-primary)]">
              Safety &amp; Evals
            </Link>
            <Link href="/judge" className="hover:text-[var(--text-primary)]">
              Judge Sandbox
            </Link>
            <Link href="/profile" className="hover:text-[var(--text-primary)]">
              MCP Setup
            </Link>
          </div>
        </div>
      </footer>
    </div>
  );
}
