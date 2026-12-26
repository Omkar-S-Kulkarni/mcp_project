# Twiggy Genie — UI Redesign Plan (`ui-redesign`)

## 1. Design Thesis
Communicate in 30 seconds: **"The AI proposes, the code guards, the human confirms."**
Warm, confident modern Indian food-tech aesthetic — expressive editorial serif headlines (**Fraunces**) paired with crisp geometric UI sans (**Plus Jakarta Sans** / **Inter**) and `tabular-nums` for all ₹ prices, ETAs, and token/latency metrics.

## 2. Design Tokens (`web/src/styles/tokens.css` + `web/src/app/globals.css`)
- **Light Theme (Warm Cream)**:
  - `--bg-canvas`: `#FBF6EC` (warm cream), `--bg-surface`: `#FFFFFF`, `--bg-elevated`: `#F5EDE0`
  - `--text-primary`: `#1C1712`, `--text-secondary`: `#5C5145`, `--text-muted`: `#7A6E61`
  - `--border-subtle`: `#E6DBC8`, `--border-strong`: `#D1C1AA`
- **Dark Theme (Deep Ink)**:
  - `--bg-canvas`: `#0F0E0C`, `--bg-surface`: `#181613`, `--bg-elevated`: `#221F1A`
  - `--text-primary`: `#F7F1E5`, `--text-secondary`: `#C5B9A6`, `--text-muted`: `#8E8272`
  - `--border-subtle`: `#2E2922`, `--border-strong`: `#423B31`
- **Semantic Accents (WCAG AA compliant in both themes)**:
  - `--accent-saffron`: `#D97706` / `#F59E0B` (primary CTA & active step)
  - `--accent-leaf`: `#15803D` / `#22C55E` (safe / verified / veg mark)
  - `--accent-chili`: `#B91C1C` / `#EF4444` (danger / allergen block / non-veg mark)
  - `--accent-turmeric`: `#B45309` / `#FBBF24` (warning / egg / high-value confirm)
- **Radii & Spacing**: 8px spacing grid; `16px–24px` card/panel radii; soft layered shadows; subtle hero radial mesh + grain; `150–300ms` transitions respecting `prefers-reduced-motion`.

## 3. Shared Component Library (`web/src/components/ui/`)
1. `Button.tsx` — `primary`, `secondary`, `danger`, `ghost`, `confirm` variants; `>= 44px` touch targets; loading state.
2. `Card.tsx` — surface container with `16px–20px` radius, layered border/shadow, interactive hover option.
3. `Chip.tsx` — filter, suggestion, and allergen chips (`44px` touch height, removable/selectable).
4. `Badge.tsx` — `safe`, `danger`, `warning`, `neutral`, `veg`, `jain`, `egg`, `nonveg` Indian FSSAI-style dot marks.
5. `Stepper.tsx` — 5-step horizontal/vertical order lifecycle stepper (`PLACED → ACCEPTED → PREPARING → OUT_FOR_DELIVERY → DELIVERED`) with pulse on active step.
6. `Skeleton.tsx` — shimmer skeletons for restaurant grid, chat messages, cart, and trust dashboards.
7. `Toast.tsx` — accessible ARIA-live toast notifications.
8. `Sheet.tsx` — mobile bottom sheet for the live cart & summary on `< 1024px` viewports.
9. `CuisineTile.tsx` — photo-free generated SVG + color tile per cuisine (`Biryani`, `South Indian`, `North Indian`, `Chinese`, `Street Food`, `Healthy`, `Seafood`, `Desserts`) with spice flames, rating, ETA chip.
10. `AppShell.tsx` — sticky header with theme toggle (system/light/dark), nav (`/`, `/chat`, `/profile`, `/trust`, `/judge`), cold-start `ServerStatusBanner`, and footer.

## 4. Pages & Features
1. **Landing (`/`, `web/src/app/page.tsx`)**:
   - Hero with Fraunces headline, animated 3-step chat demo (*"spicy veg dish under 300, no peanuts"*), 3 trust pillars, one-click demo profiles (launches `/chat` with profile), links to `/profile` (MCP setup), `/trust`, and `/judge`.
   - *"How It Stays Safe"* visual diagram (`AI Proposes → Code Guards → Human Confirms`).
   - Full searchable/filterable restaurant catalog (`RestaurantList.tsx`) using `CuisineTile` cards.
2. **Genie Chat (`/chat`, `web/src/app/chat/page.tsx` + `GenieChat.tsx`)**:
   - Two-pane desktop layout (`chat` + sticky `cart/preview/tracking` sidebar); mobile bottom-sheet `Sheet` for cart.
   - Message bubbles, streaming caret, suggestion chips, `"Genie is checking your allergies..."` live status, collapsible tool-call timeline (collapsed by default, one-click expand with args/summary/latency/safety badge).
   - **Preview Card & Safety Receipt**: items, ₹ total (`tabular-nums`), address, ETA breakdown, green checks per constraint + `"Left out and why"` list, unmistakable **Confirm** & **Edit** buttons, live expiry countdown, high-value `> ₹2,000` second confirmation.
   - **Order Tracking**: 5-step `Stepper`, calm SSE/polling status (`"Live"` / `"Reconnecting... using backup updates"`), delivered celebration, allowed-only cancel button.
   - Preserves voice input/output, Hinglish, "Your Usual" memory banner, weather suggestions, and group order link creation.
3. **Profile & MCP (`/profile`, `ProfileManager.tsx`)**:
   - Interactive diet cards, searchable allergen chips, budget slider, address/city form, show-once MCP token creation, copy-paste configs for Cursor & VS Code (`mcpServers` + `servers`), and revoke buttons.
4. **Group Order (`/group/[token]`, `web/src/app/group/[token]/page.tsx`)**:
   - Shareable link with copy button, participant avatars, per-person items & subtotal split, guest diet/allergen enforcement, host-only place notice.
5. **Trust Dashboard (`/trust`, `web/src/app/trust/page.tsx`)**:
   - Safety & verification dashboard: 361 pytest tests, 46 red-team attacks, 36,000 dish×diet/allergen checks, 26/26 live evals (`0` violations), live `/health` uptime ping, and custom inline SVG bar/donut charts.
6. **Judge Sandbox (`/judge`, `web/src/app/judge/page.tsx`)**:
   - 6 interactive scenario cards (Peanut Trap, Diet Loosen Attempt, Closed Restaurant, High-Value ₹2,000+ Gate, Prompt Injection `R007`, Cross-User Isolation) that execute real `POST /api/eval/token` + `/chat` or `/cart/items` calls against `API_BASE` and display the live block/receipt.
7. **Error & 404 (`not-found.tsx`, `error.tsx`)**: Warm branded recovery pages.
