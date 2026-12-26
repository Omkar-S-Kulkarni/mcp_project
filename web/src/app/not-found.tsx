import Link from "next/link";
import { Card } from "@/components/ui";

export default function NotFound() {
  return (
    <main className="mx-auto max-w-xl px-4 py-16 text-center">
      <Card elevated className="p-8">
        <p className="text-xs font-bold uppercase tracking-widest text-[var(--accent-saffron)]">
          404 — Not Found
        </p>
        <h1 className="font-display mt-2 text-3xl font-bold">This table isn’t on the menu.</h1>
        <p className="mt-2 text-sm text-[var(--text-secondary)]">
          The page you’re looking for doesn’t exist or may have moved.
        </p>
        <div className="mt-6 flex flex-wrap justify-center gap-3">
          <Link
            href="/"
            className="inline-flex min-h-[44px] items-center rounded-xl bg-[var(--accent-saffron)] px-5 text-sm font-semibold text-white hover:bg-[var(--accent-saffron-hover)]"
          >
            Back to Explore
          </Link>
          <Link
            href="/chat"
            className="inline-flex min-h-[44px] items-center rounded-xl border border-[var(--border-strong)] px-5 text-sm font-semibold text-[var(--text-primary)] hover:bg-[var(--bg-elevated)]"
          >
            Open Genie Chat
          </Link>
        </div>
      </Card>
    </main>
  );
}
