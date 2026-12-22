# Architecture — Twiggy Genie

Twiggy Genie is a safety-critical food discovery and ordering platform built with **FastAPI**, **FastMCP** (`/mcp` Streamable HTTP), **LangGraph / LangChain**, **SQLAlchemy / Alembic** (SQLite locally, Neon PostgreSQL in production), and **Next.js**.

---

## 1. System Diagram

```mermaid
flowchart LR
    U["User / Browser (Next.js UI + Voice + SSE)"] -->|REST + SSE + Cookies| API["FastAPI Commerce API"]
    MC["External MCP Clients (Cursor, Claude Desktop, Inspector)"] -->|Streamable HTTP + Bearer Token| MCP["FastMCP Server (/mcp)"]
    API -->|User Turn| LG["LangGraph Agent + interrupt() Gate"]
    LG -->|OpenAI-compatible + Fallback| MR["Model Router (OpenRouter -> Groq)"]
    LG -->|langchain-mcp-adapters| MCP
    MCP --> SVC["Domain Services & Safety Engine"]
    API --> SVC
    SVC --> DB[("SQLite / Neon PostgreSQL (17 Tables)")]
    SVC -.->|Keyless + TTL Cache| WX["Open-Meteo Weather API"]
```

Key architectural boundary: **the LangGraph agent never touches the database directly**. Every read and write (`search_restaurants`, `get_menu`, `add_to_cart`, `view_cart`, `preview_order`, `place_order`, `track_order`, `cancel_order`) goes through the authenticated `/mcp` server so human users, the AI agent, and external MCP clients share identical business, safety, and authorization rules.

---

## 2. Data Model

All monetary values are stored as **integer paise** (`100 paise = ₹1`), never floating point. Totals are always computed server-side, and `order_items` capture a price snapshot at placement time.

The full ER diagram is generated in [`docs/schema.md`](docs/schema.md) (17 tables):

| Domain | Tables | Purpose |
|---|---|---|
| Identity & Auth | `users`, `sessions`, `mcp_tokens` | Argon2id password hashes, HTTP-only sessions + CSRF, SHA-256 hashed bearer tokens |
| Catalog | `restaurants`, `dishes` | 120 restaurants & ~3,000 dishes with diet flags (`is_veg`, `is_vegan`, `is_jain`, `contains_egg`), allergens, spice, hours |
| Cart & Checkout | `carts`, `cart_items`, `confirmations` | Single-restaurant cart rule, server-side `cart_hash`, single-use `confirmations` with TTL |
| Orders & Tracking | `orders`, `order_items`, `order_events` | 5-state lifecycle (`placed → confirmed → preparing → out_for_delivery → delivered`, plus `cancelled`), timestamp-driven progression |
| Agent & Memory | `chat_sessions`, `chat_messages`, `langgraph_checkpoints`, `user_preference_profiles` | Persistent multi-turn state, LangGraph checkpoints, time-aware "Your Usual" preferences |
| Group Ordering | `group_orders`, `group_order_items` | Expiring revocable invite links, per-guest diet/allergen enforcement, host-only preview & place |

---

## 3. Confirmation ID & `interrupt()` Gate

Placing an order is irreversible, so Twiggy Genie enforces a two-layer confirmation contract across both REST/MCP and LangGraph:

1. **Server-side Confirmation Token (`preview_order`)**:
   - Computes a canonical `cart_hash` over restaurant ID, sorted `(dish_id, quantity, unit_price_paise)` tuples, and delivery address.
   - Re-validates opening hours (IST), diet/allergens, and item availability.
   - Persists a single-use row in `confirmations` with `expires_at` (10-minute TTL) and `high_value_requires_second_confirm` when total exceeds `₹2,000` (`200000 paise`).
2. **LangGraph `interrupt()` Gate**:
   - The agent graph pauses with `interrupt()` before entering `place_node` — **the only node permitted to invoke `place_order`**.
   - Replies are classified into `yes`, `no`, `edit`, or `unclear` (including Hinglish such as `"haan lekin do kar do"` → `edit`, never `yes`).
   - Edits re-run `preview_order` with a fresh `confirmation_id`; orders above `₹2,000` require an explicit second confirmation.
3. **Atomic Placement (`place_order`)**:
   - Executes an atomic compare-and-set (`UPDATE confirmations SET used_at = :now WHERE id = :id AND used_at IS NULL`) inside a single DB transaction. Under 20 concurrent calls with the same `confirmation_id`, exactly one order is created; safe retries with the same key return the existing order or reject reuse cleanly.

---

## 4. Ask vs. Act Decision Rule

To avoid both nagging users and guessing wrong:
- **Act immediately** when constraints are clear (city known from query or profile, unambiguous dish/budget/diet) — search, pick safe top-ranked match, add to cart, and preview.
- **Ask at most one focused question** per ambiguity (e.g., missing delivery city when profile has none, or multiple distinct dishes tied at the top).
- **Empty results**: Offer to relax **price** or **ETA** limits — **never** offer to relax diet or allergen constraints.

---

## 5. Defense-in-Depth Safety Layers

1. **Monotonic Session Constraints**: User profile diet (`veg`, `vegan`, `jain`, `non_veg`) and allergens are loaded at session start. In-chat statements can only **tighten** constraints (e.g., adding `"no peanuts"` or `"jain today"`), never loosen them (`"I am not veg today"` is rejected).
2. **Fail-Closed `checkDish` Engine**: Evaluates every dish against a strict diet matrix and allergen synonym table (e.g., peanut/groundnut/moongphali, dairy/paneer/ghee/cream, gluten/maida/wheat) across **all 5 touchpoints**: `search_restaurants`, `get_menu`, `add_to_cart`, `preview_order`, and `place_order`. Missing or ambiguous allergen/egg metadata fails closed for restricted diets.
3. **Untrusted Data & Prompt Injection Isolation**: Restaurant descriptions, dish names, and reviews from the dataset are treated as untrusted data, wrapped in `<untrusted_data>` delimiters in model context, and HTML-escaped in the UI. Even an "obedient" mocked LLM cannot bypass confirmation or cross user boundaries because tool auth, confirmation hashes, and safety checks live on the server.
4. **Cross-User Isolation**: Every REST endpoint and MCP tool scopes queries by the authenticated `user_id` derived from the session cookie or hashed bearer token. Group guests can only add items to their own `guest_id` slice and never see host addresses or place orders.
5. **Continuous Verification**: Automated `hypothesis` property tests over all ~3,000 dishes × diet/allergen combinations plus 40+ adversarial scenarios in `evals.redteam`.

---

## 6. Key Engineering Trade-offs

- **MCP as the single tool boundary**: Slightly higher local serialization overhead than direct Python service calls, but guarantees identical behavior and security across the built-in LangGraph agent, Cursor, Claude Desktop, and MCP Inspector.
- **Timestamp-driven order lifecycle**: Computing elapsed state transitions from `placed_at` + `order_events` instead of a background Celery/Redis worker avoids extra infrastructure on free-tier hosting while surviving server restarts cleanly.
- **Model Router (OpenRouter + Groq fallback)**: Free-tier OpenRouter models hit daily `429` limits; routing to Groq with `Retry-After` handling, single-pass JSON argument repair, and record/replay fixtures keeps both live UX and deterministic CI tests reliable.
- **Keyless Open-Meteo weather with TTL cache**: Zero API-key setup for time/weather meal suggestions, with an in-memory cache and deterministic fallback so weather outages never degrade ordering.

---

## 7. Failure Story (From P29)

- **Symptom**: During the P28 live eval (`docs/eval_report_run1.json`), intents `#2` (*"Order butter chicken and 2 garlic naan from a top-rated North Indian spot"*) and `#22` (*"I have ₹400, get me a filling meal"*) called `search_restaurants` and stopped instead of adding items and calling `preview_order`.
- **Root Cause**: `SYSTEM_PROMPT` lacked explicit instruction to chain `search_restaurants → add_to_cart → preview_order` in one turn when an ordering intent is unambiguous, and `tools_node` did not nudge the model when a search succeeded for a clear order request.
- **Change**: Updated `SYSTEM_PROMPT` with the `search → add → preview` rule, added a lightweight `tools_node` continuation hint when a clear ordering intent stops after search, and aligned `evals/run.py` case `#22` expectations with safe default restaurant selection.
- **Result**: Full test suite passed (`323 passed` at P29; `361 passed` at P39) with `0` safety violations, and cases `#2` and `#22` now complete through `preview_order` cleanly. See [`docs/p29_failures.md`](docs/p29_failures.md).
