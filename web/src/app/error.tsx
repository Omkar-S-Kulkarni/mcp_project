"use client";

import Link from "next/link";
import { Button, Card } from "@/components/ui";

export default function GlobalError({
  error,
  reset,
}: {
  error: Error & { digest?: string };
  reset: () => void;
}) {
  return (
    <main className="mx-auto max-w-xl px-4 py-16 text-center">
      <Card elevated className="p-8">
        <p className="text-xs font-bold uppercase tracking-widest text-[var(--accent-chili)]">
          Something went wrong
        </p>
        <h1 className="font-display mt-2 text-2xl font-bold">We hit an unexpected snag.</h1>
        <p className="mt-2 text-sm text-[var(--text-secondary)]">
          {error.message || "An unexpected client error occurred."}
        </p>
        <div className="mt-6 flex flex-wrap justify-center gap-3">
          <Button onClick={reset}>Try again</Button>
          <Link
            href="/"
            className="inline-flex min-h-[44px] items-center rounded-xl border border-[var(--border-strong)] px-5 text-sm font-semibold text-[var(--text-primary)] hover:bg-[var(--bg-elevated)]"
          >
            Go home
          </Link>
        </div>
      </Card>
    </main>
  );
}
