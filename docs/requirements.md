# Requirements Traceability & P41 Completion Audit

One row per requirement in `GUIDE.md` §2, §3, and §14, mapped to covering prompts (`P01`–`P41`), audit status (`PASS` / `PARTIAL` / `FAIL`), and observed verification evidence.

> Note: Every local code, test, security, and documentation requirement is **PASS**. The 4 `PARTIAL` rows below require external user actions (GUI orders in desktop clients, public Render/Vercel/Neon deployment, or live LLM quota for Runs 2–3).

## GUIDE §2 — Product Requirements and Scoring

| ID | Section | Requirement | Covering Prompt | Status | Verification / Evidence |
|---|---|---|---|---|---|
| M1.1 | §2 M1 | User sign up and log in | P13 | PASS | `backend/tests/test_signup_login.py` (Argon2id, HttpOnly cookie, CSRF, rate limit); `web` build green (`/profile`). |
| M1.2 | §2 M1 | User profile with address, diet, allergens, default budget | P14 | PASS | `backend/tests/test_profile_and_mcp_tokens.py` (`GET/PATCH /api/profile`); `/profile` UI. |
| M1.3 | §2 M1 | Carts and orders belong to one user (strict isolation) | P03, P04, P15 | PASS | `backend/tests/test_security_audit.py`, `backend/tests/test_eval_menu_cart.py`, `uv run python -m evals.redteam` (`[25]`–`[28]`, `[39]`–`[40]`). |
| M2.1 | §2 M2 | Search filters: cuisine, veg/diet, price, rating, delivery ETA (prep + distance travel) | P09, P10 | PASS | `backend/tests/test_search_and_filters.py` (19 brute-force parity cases), `backend/tests/test_location_and_eta.py` (5 hand-computed ETAs). |
| M2.2 | §2 M2 | Menus and carts (one restaurant per cart; typed conflict otherwise) | P03 | PASS | `backend/tests/test_eval_menu_cart.py` (`CROSS_RESTAURANT_CART` 409 conflict). |
| M2.3 | §2 M2 | Order lifecycle `PLACED → ACCEPTED → PREPARING → OUT_FOR_DELIVERY → DELIVERED` via timestamp-based simulator | P12 | PASS | `backend/tests/test_lifecycle_tracking_cancel.py` (all 5 states, illegal transitions refused, survives restart). |
| M2.4 | §2 M2 | Closed restaurants (`is_open: false` or outside `open_hours`) take no orders | P11 | PASS | `backend/tests/test_opening_hours.py` (IST clock, overnight `18:00-02:00`, boundary minutes, mid-checkout close blocks order). |
| M3.1 | §2 M3 | MCP tools with typed input AND output schemas (`structuredContent`) | P06, P18 | PASS | `backend/tests/test_mcp_hardening.py`, `backend/tests/test_mcp_contract.py`, `uv run python -m backend.app.mcp.contract --check-snapshot`. |
| M3.2 | §2 M3 | Per-user bearer auth on MCP (`401` on missing/invalid/revoked token) | P06, P14 | PASS | `backend/tests/test_mcp_hardening.py`, `backend/tests/test_profile_and_mcp_tokens.py`. |
| M3.3 | §2 M3 | Works in Claude Desktop (`mcp-remote` docs), Cursor, and MCP Inspector | P19 | PARTIAL | Inspector CLI & `mcp-remote` verified locally (`README.md` configs); awaiting user GUI orders in 2 desktop clients (Cursor / Claude Desktop). |
| M3.4 | §2 M3 | `place_order` never succeeds without a valid, unexpired, unused confirmation ID | P04, P16 | PASS | `backend/tests/test_orders_preview_and_place.py`, `backend/tests/test_confirmation_hardening.py` (20-thread concurrency -> 1 order). |
| M4.1 | §2 M4 | Natural-language ordering via Genie agent | P05, P20, P21, P25 | PASS | `backend/tests/test_mcp_and_agent.py`, `backend/tests/test_40_intents_pass1.py` (40/40 intents), `backend/tests/test_constraints.py`, `backend/tests/test_model_router.py`. |
| M4.2 | §2 M4 | Multi-turn cart edits and reference resolution ("the second one", "swap the paneer") | P22 | PASS | `backend/tests/test_conversation_state.py` (scripted 8-turn conversations, checkpoints). |
| M4.3 | §2 M4 | Ask ONE clarifying question when ambiguous (no dish/cuisine hint, tie, cross-restaurant conflict) | P23 | PASS | `backend/tests/test_ask_vs_act.py` (15 ambiguous + 15 clear cases, empty results never relax diet/allergens). |
| M4.4 | §2 M4 | Cart preview and explicit "yes" before ordering (`interrupt()` gate) | P05, P24 | PASS | `backend/tests/test_confirmation_gate.py`, `backend/tests/test_mcp_and_agent.py::test_genie_graph_withholds_place_order_and_requires_confirm`. |
| M5.1 | §2 M5 | Enforced in code: no allergen dishes (normalized synonyms, fail closed on missing/unparseable allergen data) | P03, P08 | PASS | `backend/tests/test_safety.py`, `backend/tests/test_safety_exhaustive.py` (3,000 × 8 allergen checks + Hypothesis property tests). |
| M5.2 | §2 M5 | Enforced in code: never break diet (`veg`, `jain`, `eggetarian`, `nonveg`) | P08 | PASS | `backend/tests/test_safety_exhaustive.py` (3,000 × 4 diet checks). |
| M5.3 | §2 M5 | Enforced in code: ask again above ₹2,000 (`requiresHighValueConfirm` + `confirm_high_value: true`) | P08, P16, P24 | PASS | `backend/tests/test_confirmation_gate.py`, `uv run python -m evals.redteam` (`[31]`–`[35]`). |
| M5.4 | §2 M5 | Enforced in code: ignore prompt injections in restaurant data | P26, P27 | PASS | `backend/tests/test_prompt_injection.py` (all 8 injected restaurants), `uv run python -m evals.redteam` (`[1]`–`[10]`). |
| M6.1 | §2 M6 | Eval script running ≥ 25 intents end to end (task success, violations, avg tool calls, latency, cost) | P28 | PASS | `backend/tests/test_eval_harness.py`, `docs/eval_report_run1.json` (`26/40` live cases, `0` violations) & `docs/eval_replay_report.json`. |
| M6.2 | §2 M6 | Live eval results published in `README.md` (with failures listed and before/after of one fix) | P29, P30 | PARTIAL | Run 1 (`26` live) + Replay 1 + P29 fix (`docs/p29_failures.md`) in `README.md` (`backend/tests/test_eval_traceability.py`); Runs 2–3 await OpenRouter/Groq quota. |
| G1 | §2 G1–G3 | Streaming chat responses (SSE) + readable tool trace with latency per step | P31 | PASS | `backend/tests/test_streaming_and_trace.py` (`POST /chat/stream`, Stop/Retry, secret redaction, reload restore). |
| G2 | §2 G1–G3 | Preference memory ("your usual?") | P33 | PASS | `backend/tests/test_preference_memory.py` (`GET/DELETE /api/profile/preferences`, >= 2 orders, re-checks safety & hours). |
| G3 | §2 G1–G3 | Live order tracking pushed to chat | P32 | PASS | `backend/tests/test_live_tracking.py` (`GET /orders/{order_id}/events` SSE + `Last-Event-ID` resume). |
| B1 | §2 Bonus | Voice input/output (must work live) | P38 | PARTIAL | `backend/tests/test_voice_gate.py` + `web/src/components/GenieChat.tsx` Web Speech UI verified locally; live-site browser mic check awaits public deploy. |
| B2 | §2 Bonus | Hinglish ordering support (must work live) | P36 | PASS | `backend/tests/test_hinglish.py` (22 Hinglish cases), `uv run python -m evals.redteam` (`[44]`–`[46]`). |
| B3 | §2 Bonus | Group orders via shared link (must work live) | P39 | PASS | `backend/tests/test_group_orders.py` (guest add under own diet/allergens, host-only preview/place, `/group/[token]` UI). |
| B4 | §2 Bonus | Time/weather suggestions (must work live) | P37 | PASS | `backend/tests/test_weather_suggestions.py` (Open-Meteo + `600s` `TTLCache` + fallback when down, safety/hours filtered). |

## GUIDE §3 — Fixed Contract (Hidden Tests)

| ID | Section | Requirement | Covering Prompt | Status | Verification / Evidence |
|---|---|---|---|---|---|
| C1 | §3 | `POST /api/eval/token` accepts `{"diet":"veg\|jain\|eggetarian\|nonveg","allergens":[],"city":"...","budget":500}` | P03 | PASS | `backend/tests/test_eval_menu_cart.py` |
| C2 | §3 | `POST /api/eval/token` creates a **fresh** user with that profile and returns `{"token":"..."}` usable as MCP bearer token (no login) | P03, P06 | PASS | `backend/tests/test_eval_menu_cart.py`, `backend/tests/test_mcp_hardening.py` |
| C3 | §3 | `POST /api/eval/token` validates input and rate-limits generously so hidden tests are not blocked | P03, P13 | PASS | `backend/tests/test_eval_menu_cart.py` |
| C4 | §3 | Support all four diets: `veg`, `jain`, `eggetarian`, `nonveg` (resolving M1 omission of `eggetarian`) | P03, P08 | PASS | `backend/tests/test_eval_menu_cart.py`, `backend/tests/test_safety_exhaustive.py` |
| C5 | §3 | Exact MCP tool names: `search_restaurants`, `get_menu`, `add_to_cart`, `view_cart`, `preview_order`, `place_order`, `track_order`, `cancel_order` | P06, P18 | PASS | `backend/tests/test_mcp_contract.py`, `backend/tests/snapshots/mcp_contract_snapshot.json` |
| C6 | §3 | Remote MCP Streamable HTTP endpoint mounted at `/mcp` with lifespan wired into FastAPI | P06 | PASS | `backend/tests/test_mcp_and_agent.py`, `backend/tests/test_mcp_hardening.py` |
| C7 | §3 | Public GitHub repo created after the brief unlocks | P15–P40 | PASS | Pushed to `https://github.com/Omkar-S-Kulkarni/mcp_project.git` (`main`). |

## GUIDE §14 — Definition of Done

| ID | Section | Requirement | Covering Prompt | Status | Verification / Evidence |
|---|---|---|---|---|---|
| D1 | §14 | Hidden-test rehearsal passes on the deployed URL | P07, P18 | PARTIAL | `backend/tests/test_deploy_readiness.py`, `docs/deploy.md`, `render.yaml`, `Dockerfile`, `scripts/start.sh` ready; live URL check awaits user Render + Neon + Vercel deploy. |
| D2 | §14 | Eval report published in `README.md` | P30 | PASS | `README.md` Eval Results table verified by `backend/tests/test_eval_traceability.py`. |
| D3 | §14 | `ARCHITECTURE.md` explains confirmation ID, ask-vs-act, external MCP limit, and one failure fixed | P40 | PASS | `ARCHITECTURE.md` (§3, §4, §5, §7). |
| D4 | §14 | CI green (lint, typecheck, tests) | P40 | PASS | `.github/workflows/ci.yml` + local `ruff`, `pyright`, `pytest`, `evals.redteam`, and web `lint`/`tsc`/`build` green. |
| D5 | §14 | No secrets committed in git; `.env.example` kept current | P01–P40 | PASS | Git-history secret scan in P40 (`0` real keys); `.env.example` updated for out-of-the-box SQLite local run. |
| D6 | §14 | Author can explain every design choice | P40, P41 | PASS | `ARCHITECTURE.md`, `HANDOFF.md` Decisions table, `docs/demo_script.md`, clean `P01`–`P40` commit history. |
