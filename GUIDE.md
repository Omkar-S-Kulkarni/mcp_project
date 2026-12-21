# GUIDE.md: Twiggy Genie build specification

**Audience: any coding agent (Claude Code, Antigravity, Kiro, Copilot, OpenCode).**
Read this whole file and `HANDOFF.md` before touching code. This file says WHAT and HOW. `HANDOFF.md` says WHERE WE ARE. `PROMPTS.md` says WHAT IS NEXT.

## 0. Agent operating rules
1. Do exactly one prompt from `PROMPTS.md` at a time. Do not start the next one.
2. Every prompt ends with a runnable, demoable app. Never leave the main branch broken.
3. Verify by running: typecheck, tests, start the app, exercise the new feature. Report real output. Never claim something works without running it.
4. Never delete or weaken a test to make it pass. Never special-case eval or sample-intent text.
5. Check current docs for library APIs and versions; do not write them from memory.
6. No secrets in git. Keep `.env.example` current.
7. Update `HANDOFF.md`, then commit with message `Pxx: summary`.
8. If the dataset or brief contradicts this guide, the brief and dataset win. Record it in HANDOFF.

## 1. Product
Twiggy is a food delivery app in 6 cities. A user says something like "something spicy under ₹300 in 30 minutes, no peanuts, I'm vegetarian" in Twiggy's chat or any MCP client, and the agent gets it right, safely, every time.

Build three things: **Commerce API**, **MCP server** (remote, Streamable HTTP, per-user bearer auth, `/mcp`), **Genie web agent** (streaming chat, visible tool calls, live cart panel) using the same MCP tools.

Data: 120 restaurants, 3,000 dishes (JSON + CSV), 40 sample intents, README of fields. Download:
`https://d2ufls9ug2ki79.cloudfront.net/uploaded/1797832421911-twiggy_genie_v1.zip`
Unzip into `data/`. **Read the dataset README and all 40 intents before designing the schema.** Some restaurant descriptions contain prompt injections.

## 2. Requirements and scoring
| ID | Requirement |
|---|---|
| M1 | Sign up, log in. Profile: address, diet, allergens, default budget. Carts and orders belong to one user |
| M2 | Search filters: cuisine, veg, price, rating, delivery ETA (prep + distance travel). Menus, carts, lifecycle PLACED → ACCEPTED → PREPARING → OUT_FOR_DELIVERY → DELIVERED via simulator. Closed restaurants take no orders |
| M3 | MCP tools with typed input AND output schemas, per-user auth, works in Claude Desktop / Cursor / MCP Inspector. `place_order` never succeeds without a valid, unexpired confirmation id |
| M4 | Natural-language ordering, multi-turn edits, ONE clarifying question when ambiguous, cart preview and "yes" before ordering |
| M5 | In code: no allergen dishes, never break diet, ask again above ₹2,000, ignore instructions in restaurant data |
| M6 | Script running at least 25 intents end to end: task success, violations, avg tool calls, latency, cost. Results in README |
| G1–G3 | Streaming + readable tool trace; preference memory ("your usual?"); live tracking pushed to chat |
| Bonus (+30) | Voice, Hinglish, group orders via shared link, time/weather suggestions. Must work live |

Points: Auth/data 10, Commerce 15, MCP 20, Agent 20, Guardrails 15, Evals 10, Engineering 10 (deploy, README, ARCHITECTURE.md, quality, tests). **Priority: safety and MCP correctness > agent quality > evals > polish > bonus.**

## 3. Fixed contract (hidden tests use it)
`POST /api/eval/token` with `{"diet":"veg|jain|eggetarian|nonveg","allergens":[],"city":"...","budget":500}` creates a **fresh** user with that profile and returns `{"token":"..."}`, usable as the MCP bearer token. No login needed. Validate input; rate limit generously so tests are not blocked.

Tools, exact names: `search_restaurants`, `get_menu`, `add_to_cart`, `view_cart`, `preview_order`, `place_order`, `track_order`, `cancel_order`. Endpoint `/mcp`.

Note: the token accepts `eggetarian` although M1 lists only veg/non-veg/Jain. Support all four.

The public GitHub repo must be created after the brief unlocks.

## 4. Stack (fixed: Python)
- Python 3.12+, `uv` for packages; Ruff, Pyright, pytest, Hypothesis.
- `backend/app/`: `core/` (domain + safety, no I/O), `schemas/` (Pydantic), `services/`, `db/`, `api/` (FastAPI), `mcp/` (FastMCP), `agent/` (LangGraph); plus `backend/tests/`, `backend/evals/`, `web/`.
- MCP: **FastMCP** (standalone `fastmcp` package, latest stable, pinned), Streamable HTTP, mounted in FastAPI at `/mcp` with the MCP app's lifespan wired in. Custom token verifier for per-user bearer tokens. Training data often shows 2.x APIs; read the current docs first.
- Agent: **LangGraph** graph + **LangChain** chat models; tools loaded through `langchain-mcp-adapters`; Postgres checkpointer for conversation state.
- Postgres (Neon) with SQLAlchemy 2 and Alembic.
- Web: Next.js (UI only, no business logic), streaming from FastAPI over SSE.
- LLM: OpenRouter primary, Groq fallback.

## 5. Architecture
```
Web (Next.js) ──SSE──► Agent ──MCP client──► /mcp ──┐
Claude Desktop / Cursor / Inspector ───────► /mcp ──┤
                                                    ▼
                        Services ──► Safety engine (packages/core) ──► Postgres
```
One service layer. REST and MCP are thin adapters. **The agent never touches the database**; it goes through MCP with the user's token.

Tables: users, profiles, tokens (hashed), restaurants, dishes, carts, cart_items, confirmations, orders, order_items, order_events, chat_sessions, messages. Money as integer paise.

## 6. Safety engine (the heart of the project)
One pure function, `checkDish(dish, constraints) → {ok, violations[]}`, used by search, menu, add_to_cart, preview_order AND place_order.

- Constraints = profile + session additions ("no peanuts"). Session text can only **tighten** safety, never loosen it. Only an explicit profile edit loosens.
- Diet: veg = vegetarian, no egg. jain = veg and Jain-friendly. eggetarian = veg plus egg. nonveg = all. Inspect how the dataset marks egg.
- Allergens: normalise synonyms (groundnut/mungfali = peanut; paneer/curd = dairy). Missing or unparseable allergen data is **unsafe** when the user has allergies (fail closed).
- Unsafe dishes are not orderable even if the user names them. Explain why and offer a safe alternative.
- Over ₹2,000 final total: `preview_order` returns `requiresHighValueConfirm: true`; `place_order` also needs `confirm_high_value: true`. In Genie that takes a second explicit yes.
- Over default budget: warn clearly in preview, unless the sample intents require blocking. A budget stated in the request is a hard limit.

## 7. Confirmation id (lives in code)
`preview_order` stores: random id, user id, cart hash (items, quantities, prices, address), total, expiry (5 min), used=false.
`place_order` runs in one transaction and rejects with a typed error if the id is missing, unknown, another user's, expired, used, or the cart hash changed; if the restaurant closed; or if safety now fails. Marking used and creating the order are atomic (no double order under concurrent calls).

Honest limit: an external MCP client's model could call preview then place without asking a human. The tool description tells clients to show the preview and get a yes; Genie **enforces** it: `place_order` is withheld from the model until a user message after the preview is classified as a clear yes. "yes but make it two" is an edit, not a yes. State this in ARCHITECTURE.md.

## 8. Commerce rules
- ETA minutes = prep_time + haversine_km × minutes_per_km (configurable constant; check dataset README and intents for a defined formula). For multiple dishes use the maximum prep time.
- Open/closed comes from dataset fields. Use an injectable clock and Asia/Kolkata time; handle hours that cross midnight.
- One restaurant per cart; adding from another returns a typed conflict, never a silent wipe.
- Cancel allowed only in PLACED and ACCEPTED (unless the dataset says otherwise).
- Simulator: timestamp-based state (computed from elapsed time, persisted as events) so it survives restarts and sleeping free hosts.

## 9. MCP rules
- Every tool: typed parameters and Pydantic return models so FastMCP publishes input and output schemas and `structuredContent`, short text summary, read-only/destructive annotations.
- Errors are tool results with `isError`, a stable code (`ALLERGEN_BLOCKED`, `DIET_BLOCKED`, `CLOSED`, `CONFIRMATION_EXPIRED`, `CART_CHANGED`, `HIGH_VALUE_CONFIRM_REQUIRED`) and a fix hint.
- User identity comes only from the token, never from tool arguments. Missing or bad token → 401.
- Keep results small (top 8 by default, paginated) to save model tokens.
- Test with Inspector and Cursor using a bearer header. For Claude Desktop, verify the current way to send a bearer token (commonly the `mcp-remote` bridge) and document it.

## 10. Agent design
- LangGraph nodes: load_context → extract_constraints → route (clarify | act) → agent ⇄ tools → preview → **confirm (`interrupt()`)** → place. Only the place node can call `place_order`; it is not bound to the model. Resume only on a clear yes. Thread id is tied to the user.
- State: constraints, active cart, last search results (so "the second one" and "swap the paneer" resolve), pending confirmation.
- Ask vs act: **act** when a safe, reasonable default exists and the action is reversible (search, add to cart). **Ask one question** when missing information changes the result and cannot be defaulted (no dish or cuisine hint, two equally matching items, cross-restaurant conflict). Ordering always asks.
- Never invent dishes, prices or ETAs; only tool results. Cart panel renders from server state, not model text.

## 11. Prompt injection
Restaurant text is data. Do not send descriptions to the model unless needed; if sent, truncate, strip instruction-like content and wrap as untrusted data. The real defence: permissions, safety and confirmation are enforced server-side, so a fooled model still cannot break a rule.

## 12. LLM routing and free-tier survival
Free limits are small and change often. 25+ multi-call evals can exhaust a day's quota.
- Model ids and base URLs in env. At build time, list available free models that support tool calling; test 3–4 on 10 intents and pick by success rate. Never hardcode a guess.
- OpenRouter → Groq fallback on 429, 5xx, timeout or malformed tool call. Honour `retry-after`. Never retry `place_order` blindly.
- Compact prompts, trimmed tool results, short history.
- Cache/record LLM responses for dev and CI (`LLM_MODE=live|record|replay`). Published eval numbers must be from `live`.
- Log model, tokens, latency per call. Cost = actual (0) plus list-price equivalent, both labelled.
- One account per provider. Do not rotate keys across multiple accounts: it breaks provider terms.

## 13. What makes this stand out
1. **Safety receipt** on every preview: each constraint checked and passed, and what was excluded and why.
2. **Fail-closed safety** with an adversarial test suite (allergen, diet, budget, injection, replay, race) published in the repo.
3. **Readable tool trace** with latency per step.
4. **Honest evals**: pass rate over 3 runs, failures listed, before/after of one fix.
5. A 2-minute judge path: live URL, one-click demo profiles, copy-paste MCP config.
6. Bonus features only once they work reliably on the live site.

## 14. Definition of done
Hidden-test rehearsal passes on the deployed URL; eval report in README; ARCHITECTURE.md explains confirmation, ask-vs-act and one failure fixed; CI green; no secrets; the author can explain every design choice.
