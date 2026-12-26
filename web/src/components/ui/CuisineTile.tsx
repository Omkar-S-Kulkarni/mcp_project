import { Flame, Star } from "lucide-react";

const CUISINE_STYLES: Record<string, { bg: string; accent: string; glyph: string }> = {
  Biryani: { bg: "from-amber-500/20 to-orange-600/10", accent: "#d97706", glyph: "biryani" },
  "South Indian": { bg: "from-emerald-500/20 to-lime-500/10", accent: "#15803d", glyph: "dosa" },
  "North Indian": { bg: "from-rose-500/20 to-amber-500/10", accent: "#b91c1c", glyph: "curry" },
  Chinese: { bg: "from-red-500/20 to-orange-500/10", accent: "#dc2626", glyph: "noodles" },
  "Street Food": { bg: "from-yellow-500/20 to-amber-500/10", accent: "#b45309", glyph: "chaat" },
  Healthy: { bg: "from-green-500/20 to-teal-500/10", accent: "#059669", glyph: "bowl" },
  Seafood: { bg: "from-sky-500/20 to-cyan-500/10", accent: "#0284c7", glyph: "fish" },
  Desserts: { bg: "from-pink-500/20 to-rose-500/10", accent: "#be185d", glyph: "sweet" },
};

function CuisineGlyph({ glyph, color }: { glyph: string; color: string }) {
  return (
    <svg
      viewBox="0 0 48 48"
      className="h-9 w-9 shrink-0"
      fill="none"
      stroke={color}
      strokeWidth="2.2"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      {glyph === "biryani" || glyph === "curry" ? (
        <>
          <path d="M10 24h28a14 14 0 0 1-28 0Z" fill={color} fillOpacity="0.14" />
          <path d="M17 17c0-3 2-3 2-6M24 17c0-3 2-3 2-6M31 17c0-3 2-3 2-6" />
          <path d="M18 39h12" />
        </>
      ) : glyph === "dosa" || glyph === "chaat" ? (
        <>
          <ellipse cx="24" cy="27" rx="15" ry="9" fill={color} fillOpacity="0.14" />
          <path d="M14 25c4-4 16-4 20 0" />
          <circle cx="24" cy="22" r="2.5" />
        </>
      ) : glyph === "noodles" ? (
        <>
          <path d="M11 25h26a13 13 0 0 1-26 0Z" fill={color} fillOpacity="0.14" />
          <path d="M15 21l18-7M17 25l16-6" />
        </>
      ) : glyph === "fish" ? (
        <>
          <path
            d="M11 24c5-7 16-9 24-2l4-4v12l-4-4c-8 7-19 5-24-2Z"
            fill={color}
            fillOpacity="0.14"
          />
          <circle cx="18" cy="23" r="1.5" fill={color} />
        </>
      ) : (
        <>
          <circle cx="24" cy="24" r="13" fill={color} fillOpacity="0.14" />
          <path d="M18 24c2-4 10-4 12 0M20 29h8" />
        </>
      )}
    </svg>
  );
}

export interface CuisineTileProps {
  cuisine: string;
  rating: number;
  etaMinutes?: number | null;
  priceBand: number;
  spiceLevel?: number;
}

export function CuisineTile({
  cuisine,
  rating,
  etaMinutes,
  priceBand,
  spiceLevel,
}: CuisineTileProps) {
  const style = CUISINE_STYLES[cuisine] ?? {
    bg: "from-amber-500/20 to-stone-500/10",
    accent: "#d97706",
    glyph: "curry",
  };

  return (
    <div
      className={`flex items-center justify-between rounded-2xl bg-gradient-to-br ${style.bg} border border-[var(--border-subtle)] px-3.5 py-2.5`}
    >
      <div className="flex items-center gap-2.5">
        <CuisineGlyph glyph={style.glyph} color={style.accent} />
        <div>
          <span className="block text-xs font-bold uppercase tracking-wider text-[var(--text-secondary)]">
            {cuisine}
          </span>
          <span className="tabular-nums text-[11px] font-medium text-[var(--text-muted)]">
            {"₹".repeat(Math.max(1, Math.min(3, priceBand)))}
            {spiceLevel !== undefined && spiceLevel > 0 && (
              <span className="ml-2 inline-flex items-center gap-0.5 text-[var(--accent-chili)]">
                {Array.from({ length: Math.min(3, spiceLevel) }).map((_, i) => (
                  <Flame key={i} className="h-3 w-3" aria-hidden="true" />
                ))}
              </span>
            )}
          </span>
        </div>
      </div>

      <div className="flex items-center gap-1.5">
        <span className="tabular-nums inline-flex items-center gap-1 rounded-full bg-[var(--bg-surface)] px-2 py-0.5 text-xs font-bold text-[var(--text-primary)] shadow-xs">
          <Star className="h-3 w-3 fill-amber-500 text-amber-500" aria-hidden="true" />
          {rating.toFixed(1)}
        </span>
        {etaMinutes !== undefined && etaMinutes !== null && (
          <span className="tabular-nums rounded-full bg-[var(--bg-surface)] px-2 py-0.5 text-xs font-semibold text-[var(--text-secondary)] shadow-xs">
            {etaMinutes}m
          </span>
        )}
      </div>
    </div>
  );
}
