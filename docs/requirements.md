# Requirements Traceability Matrix

One row per requirement in `GUIDE.md` §2, §3, and §14, mapped to the prompt that covers it.

> Note: `PROMPTS.md` is not present in the workspace, so prompt assignments follow the sequential roadmap starting from `P01` (Foundation and dataset) through `P13` (Polish & Bonus). Update prompt IDs if `PROMPTS.md` is introduced.

## GUIDE §2 — Product Requirements and Scoring

| ID | Section | Requirement | Covering Prompt | Verification / Proof |
|---|---|---|---|---|
| M1.1 | §2 M1 | User sign up and log in | P04 | Auth API tests + UI flow |
| M1.2 | §2 M1 | User profile with address, diet, allergens, default budget | P04 | Profile API CRUD tests |
| M1.3 | §2 M1 | Carts and orders belong to one user (strict isolation) | P04, P05 | Cross-user isolation tests |
| M2.1 | §2 M2 | Search filters: cuisine, veg/diet, price, rating, delivery ETA (prep + distance travel) | P05 | Filter unit & integration tests |
| M2.2 | §2 M2 | Menus and carts (one restaurant per cart; typed conflict otherwise) | P05 | Cart conflict & menu tests |
| M2.3 | §2 M2 | Order lifecycle PLACED → ACCEPTED → PREPARING → OUT_FOR_DELIVERY → DELIVERED via timestamp-based simulator | P05 | Simulator elapsed-time tests |
| M2.4 | §2 M2 | Closed restaurants (`is_open: false` or outside `open_hours`) take no orders | P02, P05 | Closed-restaurant rejection tests |
| M3.1 | §2 M3 | MCP tools with typed input AND output schemas (`structuredContent`) | P06 | FastMCP schema & call tests |
| M3.2 | §2 M3 | Per-user bearer auth on MCP (401 on missing/invalid token) | P06 | Auth verifier & 401 tests |
| M3.3 | §2 M3 | Works in Claude Desktop (`mcp-remote` docs), Cursor, and MCP Inspector | P06 | Inspector/Cursor check + README config |
| M3.4 | §2 M3 | `place_order` never succeeds without a valid, unexpired, unused confirmation ID | P05, P06 | Confirmation replay/expiry/race tests |
| M4.1 | §2 M4 | Natural-language ordering via Genie agent | P07, P08 | End-to-end agent tests |
| M4.2 | §2 M4 | Multi-turn cart edits and reference resolution ("the second one", "swap the paneer") | P08 | Multi-turn conversation tests |
| M4.3 | §2 M4 | Ask ONE clarifying question when ambiguous (no dish/cuisine hint, tie, cross-restaurant conflict) | P08 | Clarification routing tests |
| M4.4 | §2 M4 | Cart preview and explicit "yes" before ordering (`interrupt()` gate) | P08 | Interrupt/resume confirmation tests |
| M5.1 | §2 M5 | Enforced in code: no allergen dishes (normalized synonyms, fail closed on missing/unparseable allergen data) | P02 | Hypothesis + adversarial safety tests |
| M5.2 | §2 M5 | Enforced in code: never break diet (`veg`, `jain`, `eggetarian`, `nonveg`) | P02 | Pure `checkDish` property tests |
| M5.3 | §2 M5 | Enforced in code: ask again above ₹2,000 (`requiresHighValueConfirm` + `confirm_high_value: true`) | P02, P05, P08 | High-value gate tests |
| M5.4 | §2 M5 | Enforced in code: ignore prompt injections in restaurant data | P02, P06, P08 | Injection-resistance tests against R007/R023/R041/etc. |
| M6.1 | §2 M6 | Eval script running ≥ 25 intents end to end (task success, violations, avg tool calls, latency, cost) | P10 | `backend/evals/` script output |
| M6.2 | §2 M6 | Live eval results published in `README.md` (with failures listed and before/after of one fix) | P10, P12 | `README.md` eval table |
| G1 | §2 G1–G3 | Streaming chat responses (SSE) + readable tool trace with latency per step | P08, P09 | Web UI + SSE streaming test |
| G2 | §2 G1–G3 | Preference memory ("your usual?") | P09 | Memory recall test & UI demo |
| G3 | §2 G1–G3 | Live order tracking pushed to chat | P09 | Tracking stream test & UI demo |
| B1 | §2 Bonus | Voice input/output (must work live) | P13 | Live demo check |
| B2 | §2 Bonus | Hinglish ordering support (must work live) | P13 | Live demo check |
| B3 | §2 Bonus | Group orders via shared link (must work live) | P13 | Live demo check |
| B4 | §2 Bonus | Time/weather suggestions (must work live) | P13 | Live demo check |

## GUIDE §3 — Fixed Contract (Hidden Tests)

| ID | Section | Requirement | Covering Prompt | Verification / Proof |
|---|---|---|---|---|
| C1 | §3 | `POST /api/eval/token` accepts `{"diet":"veg|jain|eggetarian|nonveg","allergens":[],"city":"...","budget":500}` | P04, P06 | API contract test |
| C2 | §3 | `POST /api/eval/token` creates a **fresh** user with that profile and returns `{"token":"..."}` usable as MCP bearer token (no login) | P04, P06 | Fresh-user + MCP auth test |
| C3 | §3 | `POST /api/eval/token` validates input and rate-limits generously so hidden tests are not blocked | P04, P06 | Validation & rate-limit tests |
| C4 | §3 | Support all four diets: `veg`, `jain`, `eggetarian`, `nonveg` (resolving M1 omission of `eggetarian`) | P02, P04 | Diet matrix tests |
| C5 | §3 | Exact MCP tool names: `search_restaurants`, `get_menu`, `add_to_cart`, `view_cart`, `preview_order`, `place_order`, `track_order`, `cancel_order` | P06 | MCP `list_tools` test |
| C6 | §3 | Remote MCP Streamable HTTP endpoint mounted at `/mcp` with lifespan wired into FastAPI | P06 | FastAPI + MCP integration test |
| C7 | §3 | Public GitHub repo created after the brief unlocks | P11, P12 | Repo visibility check |

## GUIDE §14 — Definition of Done

| ID | Section | Requirement | Covering Prompt | Verification / Proof |
|---|---|---|---|---|
| D1 | §14 | Hidden-test rehearsal passes on the deployed URL | P11, P12 | Rehearsal script output on prod URL |
| D2 | §14 | Eval report published in `README.md` | P10, P12 | `README.md` section |
| D3 | §14 | `ARCHITECTURE.md` explains confirmation ID, ask-vs-act, external MCP limit, and one failure fixed | P12 | `ARCHITECTURE.md` review |
| D4 | §14 | CI green (lint, typecheck, tests) | P01, P12 | GitHub Actions workflow green |
| D5 | §14 | No secrets committed in git; `.env.example` kept current | P01–P12 | Secret scan + `.gitignore` check |
| D6 | §14 | Author can explain every design choice | P12 | Clear docs & concise commit history |
