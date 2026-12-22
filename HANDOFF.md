# HANDOFF.md: current state

**Agent: read after GUIDE.md. Update at the end of every prompt. Keep it under 150 lines; summarise old entries.**

## Now
- Last completed prompt: P41 (Completion audit — audited all rows of `docs/requirements.md` against `GUIDE.md` §2/§3/§14 with observed evidence; fixed `.env` `DATABASE_URL` isolation bug in `test_health_and_existing_rest_routes_with_mcp_mounted`; all local/code requirements PASS, 4 external-action PARTIAL rows documented; 361/361 tests + 46/46 red-team + live smoke check green)
- Next prompt: Complete (only external user actions remain: GUI orders in 2 desktop MCP clients, Render+Neon+Vercel deploy per `docs/deploy.md`, and Runs 2–3 evals once quota resets)
- App state: `docs/requirements.md`, `backend/tests/test_mcp_and_agent.py`, plus all P01–P40 features.
- Working on: -

## Run it
- Install Python / Web deps: `uv sync` and `cd web && npm install`
- Migrate & seed DB: `uv run alembic upgrade head` and `uv run python -m backend.app.db.seed --strict`
- Schema diagram / MCP snapshot check: `uv run python -m backend.app.db.schema_diagram --check` and `uv run python -m backend.app.mcp.contract --check-snapshot`
- Run API + MCP: `uv run uvicorn backend.app.api.main:app --reload --port 8000` (MCP at `http://localhost:8000/mcp`)
- Remote MCP contract suite: `uv run python -m backend.app.mcp.contract --base-url <API_BASE_URL>`
- Run Web UI: `cd web && npm run dev` (`http://localhost:3000`, `/chat`, `/profile`)
- Lint / format / typecheck: `uv run ruff check .`, `uv run ruff format --check .`, `uv run pyright`, `cd web && npm run lint && npx tsc --noEmit && npm run build`
- Tests: `uv run pytest -v` (361 passed)
- Model benchmark (P20): `uv run python -m backend.app.agent.benchmark` (`docs/model_benchmark.md`)
- Dataset report (P01): `uv run python -m backend.app.services.dataset_report`

## Deployed
- API / MCP URL: not deployed yet (follow `docs/deploy.md`)
- Web URL: not deployed yet (follow `docs/deploy.md`)
- Repo: `https://github.com/Omkar-S-Kulkarni/mcp_project.git` (`main` branch, pushed through `P15` and auto-pushed each prompt)

## Environment variables (names only, never values)
DATABASE_URL, PORT, OPENROUTER_API_KEY, OPENROUTER_MODEL, OPENROUTER_BASE_URL, GROQ_API_KEY, GROQ_MODEL, GROQ_BASE_URL, LLM_MODE, APP_ENV, LOG_LEVEL, TIMEZONE, DEFAULT_MINUTES_PER_KM, DELIVERY_FEE_PAISE, HIGH_VALUE_THRESHOLD_PAISE, CONFIRMATION_TTL_SECONDS, ORDER_STAGE_SECONDS, TOKEN_PEPPER, SESSION_TTL_SECONDS, SESSION_COOKIE_SECURE, AUTH_RATE_LIMIT, AUTH_RATE_WINDOW_SECONDS, EVAL_TOKEN_RATE_LIMIT, EVAL_TOKEN_RATE_WINDOW_SECONDS, NEXT_PUBLIC_API_URL, CORS_ORIGINS, CORS_ORIGIN_REGEX, MCP_SERVER_URL

## Requirement status
| ID | Status | Proof (test or demo step) |
|---|---|---|
| M1 | done (local) | Signup/login/logout/me, profile edit (`/api/profile`, `/profile`), show-once & revocable MCP tokens, isolated carts & orders |
| M2 | done (local) | Full search filters + inline dishes + explainable ranking (brute-force parity verified), menu, cart, clock/open-hours, preview/place, simulator & cancel |
| M3 | done (local) | All 8 exact MCP tools with input/output schemas, `structuredContent`, annotations, typed `isError`, 401 auth |
| M4 | done (local) | Live OpenRouter (`nvidia/nemotron-3.5-lightning:free`) ran `"veg biryani under ₹300"` → preview (0 orders) → Confirm → 1 order placed (`₹228`, ETA `40m`) |
| M5 | done (local) | Full GUIDE §6 engine: 36,000 exhaustive dish × diet/allergen checks, synonyms, fail closed, tighten-only merge, > ₹2,000 & budget rules, safe alternatives |
| M6 | done (26 live + replay) | `uv run python -m evals.run`: `26/26 (100.0%)`, `violations=0`, `avg_tools=1.5`, `p50=8757.1ms`, `tokens=246545`, `list=$0.047777`; `replay` reproduces exact scores (`docs/eval_report.md`) |
| G1 | done (local) | `POST /chat/stream` SSE progress/tool/token/done, collapsible MCP tool trace with safety blocks, Stop/Retry, reload history restore |
| G2 | done (local) | Authenticated `GET /orders/{order_id}/events` SSE with `Last-Event-ID` resume; `GenieChat.tsx` 5-stage tracker + chat status push without duplicates |
| G3 | done (local) | Time-aware `GET/DELETE /api/profile/preferences` (`>=2` orders), safety & IST hours re-check, never auto-order, Genie UI banner |
| Bonus | done (local) | Distinctive warm-spice UI, mobile layout + sticky cart, skip-link & `focus-visible`, one-click demo profiles, Safety Receipt (`checks_passed` + `excluded` reasons) |

## Dataset facts (filled in P01)
Location: `data/twiggy_genie_v1/`. 120 restaurants (`R001`–`R120`, 20/city, 8 cuisines), 3,000 dishes (`D0001`–`D3000`, 25/restaurant), 40 intents (13 unique texts), 0 JSON/CSV diffs.
- `open_hours`: 108 `10:00-23:00`, 12 overnight `18:00-02:00`; `is_open`: 111 true, 9 false; 8 prompt-injection descriptions (`R007/R077`, `R023/R058/R118`, `R041/R096/R111`).
- `veg_type`: veg 2,032 / nonveg 775 / egg 193 (`jain_friendly` 768); `price` INR 92–706 (`*100` paise); 875 `allergens=[]` (vs `NULL` = fail closed); 62 `Chicken Kathi Roll` (`nonveg`+`egg`); 93 `Fish Fry` (no `fish` tag, caught by name check).
- Cuisine gaps: Bengaluru/Pune lack Biryani/Healthy/Seafood; Chennai lacks Desserts/Street Food; Delhi lacks Biryani/South Indian; Hyderabad lacks Chinese/Desserts/North Indian/Street Food; Mumbai lacks Desserts/North Indian.

## Conflicts with GUIDE.md
1. Dataset `price` is INR rupees → stored as integer paise (`* 100`).
2. GUIDE §2 M1 omits `eggetarian`; GUIDE §3 requires it → supported everywhere.
3. `allergens=[]` vs `NULL`/invalid (fail closed); `Fish Fry` missing `fish` tag; `Chicken Kathi Roll` is `nonveg`+`egg`.
4. README claims `price_band` 1–4 (actual 1–3) and `spice_level` 1–5 (actual 0–5).
5. Local dev defaults to SQLite when `DATABASE_URL` is unset; Postgres/Neon ready via `DATABASE_URL`.
6. `langchain-mcp-adapters==0.3.1` fails with `mcp>=2.0.0` → pinned `mcp>=1.24.0,<2.0.0` (`1.30.0`) & `fastmcp==3.4.16`.
7. Starlette 1.11.2 deprecates `httpx` in `TestClient` → dev dep uses `httpx2`.
8. `alembic` 1.20 requires `path_separator = os`; SQLAlchemy `UPDATE` uses `synchronize_session=False` for SQLite datetimes.

## Decisions
| Prompt | Decision | Why |
|---|---|---|
| P01–P04 | Root `pyproject.toml`, pure `core/`, portable `JSONB`, HMAC-SHA256 tokens, atomic `UPDATE` confirm | Core safety & schema foundation |
| P05 | `fastmcp==3.4.16` + `mcp<2`, mount `path="/mcp"` at `/`, `place_order` withheld behind `interrupt()` | Adapter compat, no `307`, Confirm gate |
| P06 | Timestamp-based lifecycle simulator (`ORDER_STAGE_SECONDS`) + all 8 tools with schemas/annotations/errors | Survives free-host sleeps; matches GUIDE §3 & §9 |
| P07 | Render Free + Neon Free + Vercel Hobby, `scripts/start.sh`, DB-checked `/health`, cold-start UI | Zero-cost deploy kit (`docs/deploy.md`) |
| P08 | `DIET_STRICTNESS` lattice + `merge_constraints` tighten-only + `evaluate_order_financials` + `safe_alternatives` on blocked cart adds | Enforces every GUIDE §6 rule in one pure module |
| P08 | Wired `checkDish` into REST `GET /restaurants` (when authenticated), menu, cart add/update, preview, and place | All 5 enforcement points share one pure function |
| P09 | Pure `core/search.py` (`tokenize_dish_query`, `score_and_explain`), unified `SearchParams`/`search_restaurants` with batch dish query, inline top-3 `matching_dishes`, `include_description_in_search=False` on MCP | One tool call usually suffices; zero N+1; blocks description prompt-injection leaks |
| P10 | Pure `CITY_COORDS`, `resolve_user_location` (request → profile → target city center → fallback), `compute_eta_breakdown` (`prep + round(haversine_km * rate)`), shared `EtaBreakdownOut`, clear `unknown_city_message`, UI preview breakdown | Single ETA formula across REST/MCP/orders/UI; sensible cross-city ETAs; explicit unknown-city UX |
| P11 | Shared `api/clock.py` `get_clock` + MCP `set_mcp_clock`, `is_open_now` + `open_status_reason` on search/menu, `is_restaurant_open_now` enforced in cart add/update (qty>0), preview, and place | Consistent IST & overnight rules everywhere; deterministic 24/7 tests; closing mid-checkout blocks order |
| P12 | Pure `ALLOWED_TRANSITIONS` + `is_legal_transition` + `compute_remaining_eta_minutes`, monotonic `_sync_order_lifecycle`, dev-only `POST /orders/{id}/advance` (403 in prod), idempotent `cancel_order` | All 5 states, zero illegal skips/reversals, survives restart, clean `track_order` history + remaining ETA |
| P13 | `pwdlib[argon2]` Argon2id + timing-safe dummy verify, HMAC-hashed `tokens` (`label="session"`, `expires_at`), HttpOnly `twiggy_session` + double-submit `X-CSRF-Token`, `/api/auth/{signup,login,logout,me}` | Zero migration needed; works across REST, Next.js chat, and Bearer MCP |
| P14 | Profile edit invalidates open unused `Confirmation` rows (`expires_at=now`) only when `diet`/`allergens` change; show-once `/api/tokens` (`label != 'session'`) + `/api/tokens/client-config` (`mcp-remote` for Claude, native HTTP for Cursor) + `/profile` UI | Non-safety edits keep previews valid; raw MCP secrets never stored or re-listed |
| P15 | Pure-ASGI `SecurityMiddleware` (128 KB limit, `nosniff`/`DENY`/`Referrer-Policy`), strict CORS + allowlists, `max_length`/path bounds across MCP+REST, `Settings.__repr__` + `redact_secrets()`, generic 500 handler (`docs/security_audit.md`) | Avoids `BaseHTTPMiddleware` streaming pitfalls on `/mcp`; eliminates oversized DoS, wildcard CORS, and key leakage |
| P16 | Migration `216fd8286738` (`confirmations.idempotency_key` + `UniqueConstraint`), safe retry (`Idempotency-Key`/`idempotency_key` -> `200` + `X-Idempotent-Replay: true`), SQLite WAL + lock retry + empty-cart re-check under concurrency | Single-use without key vs safe retry with key; passes 20-thread concurrency storm cleanly |
| P17 | Canonical `build_error_payload` across REST+MCP, `RequestContextMiddleware` (`X-Request-Id` + JSON logs with `redact_secrets`), `selectinload` + batched `Restaurant` in `list_orders`, `db/schema_diagram.py` -> `docs/schema.md` | Unified error contract, O(1) queries on orders/restaurants, request tracing, synced 13-table ER diagram |
| P18 | Disambiguated 8 tool descriptions (`search_restaurants`/`get_menu`, `preview`/`place`, `track`/`cancel`), checked-in `mcp_contract_snapshot.json`, `mcp/contract.py` Draft 2020-12 `outputSchema` validator + `2025-03-26`/`2025-06-18`/`2025-11-25` runner (`--base-url`) | Catches accidental MCP schema drift, verifies old & current clients over HTTP, works identically locally & against deployed URLs |
| P19 | `README.md` ("Get a test token" + Inspector/Cursor/Claude Desktop), `Authorization:${AUTH_HEADER}` + `env` + conditional `--allow-http` in `build_client_configs` | Fixes Windows `mcp-remote` space-in-arg bug; verified live with `@modelcontextprotocol/inspector --cli --strict` & `mcp-remote 0.19.0` |
| P20 | `agent/router.py` (OpenRouter→Groq, `Retry-After`, `live|record|replay`, `twiggy.llm` token/latency/cost logs), `agent/benchmark.py` (10-intent benchmark), `graph.py` schema arg validation+1 repair & step limit | Selected `scaledown/toolcall-fast:free` (10/10, 2.8s p50) over `nemotron` (10/10, 5.0s); clean `503 LLM_UNAVAILABLE` with 0 partial orders when providers fail |
| P21 | Pure `core/constraints.py` (price, `per_dish` vs `order` budget scope, ETA, spice, diet, cuisine, qty, allergen/keyword exclusions), `extract_constraints` LangGraph node, session tighten-only persistence | Brief sentence + 20 phrasing tests pass; session allergens & stricter diet persist across turns and tighten tool calls |
| P22 | Migration `234b1035b2cb` (`langgraph_checkpoints`, `langgraph_checkpoint_writes`), `SqlAlchemyCheckpointSaver`, `chat_history.py`, `core/conversation.py` + `handle_edit_node` | Resolves `"it"`/`"the second one"`/`"same again"`, edits (`make it two`, `remove`, `swap`, `change address`, `start over`), summarizes long history, survives restarts |
| P23 | Pure `core/ask_vs_act.py` (`evaluate_ask_vs_act`, `build_empty_results_clarification`), `route` + `clarify` nodes & `SYSTEM_PROMPT` rules in `agent/graph.py` | Acts on clear/reversible requests, asks <=1 question on missing hints/ties/cross-restaurant/order, never offers diet/allergen relaxation on empty results |
| P24 | Pure `core/confirmation_gate.py` (`classify_confirmation_reply`, `is_preview_expired`), `after_place` re-preview/2nd-yes loop, `service.py` interrupt reply routing | Classifies `yes`/`no`/`edit`/`unclear`, re-previews on edit or expiry, enforces 2nd yes >₹2,000, blocks `place_order` even if fake model always calls it |
| P25 | General fixes (`_RESTAURANT_HINT_RE`, empty-cart edit clarify, `for <N>` qty, `egg fried rice` dish regex, prompt cuisine hint) + `evals/intents_pass1.py` | 40/40 dataset intents pass with zero intent-specific code (`docs/intents_pass1.md`) |
| P26 | `strip_instruction_like_content` + `wrap_untrusted_data` + `sanitize_untrusted_payload` (`core/security.py`), `_tool_output_text` wrapping (`graph.py`), `web/src/lib/escape.ts` | Strips/truncates/wraps restaurant, dish, and review text; obedient fake model cannot order, leak cross-user data, or break diet |
| P27 | `normalize_unicode_text` (`NFKC` + zero-width strip across `safety.py`/`constraints.py`/`confirmation_gate.py`), Hinglish cancel/edit rules, `evals/redteam.py` (46 attacks) | Blocks all 46 red-team attacks (`uv run python -m evals.redteam`) + Unicode/Hinglish regressions (`test_redteam.py`) |
| P31 | `stream_chat_turn` + `POST /chat/stream` SSE (`status`/`tool`/`token`/`done`/`error`), `redact_secrets`, `GenieChat.tsx` Stop/Retry + `<details>` trace + reload restore | Immediate slow-request progress, safety-block highlighting, zero leaked secrets, reload restores messages & trace |
| P32 | `GET /orders/{order_id}/events` SSE (`id: <status>`, `Last-Event-ID` cursor), `GenieChat.tsx` 5-stage tracker + `seenOrderStatusesRef` dedup + reload resume | All 5 states stream live into chat, reconnect resumes without duplicates, owner-isolated (`401`/`404`) |
| P33 | `core/preferences.py` + `services/preferences.py` + `4a8c91d2e3f0` (`preference_cleared_at`), `GET/DELETE /api/profile/preferences`, Genie context + UI banner | Suggests after 2 orders (IST meal-window aware), re-checks safety & open hours, unsafe usual disappears after allergy update, clearable, never auto-orders |
| P34 | Warm-spice `layout.tsx`/`globals.css` (`focus-visible` + skip link), mobile sticky cart, 4 one-click demo profiles, `preview_order` `SafetyReceiptOut.excluded` | Rich Safety Receipt (checks passed + excluded dishes & reasons), 375px-friendly & keyboard-navigable UI, web build + 331 tests green |
| P35 | `core/cache.py` (`TTLCache` for search catalog + MCP tools), per-restaurant `haversine_km`, deferred `RestaurantOut` slice, `15s/30s` MCP timeouts, `429` quota message | Search service `107.67ms -> 0.75ms`, 50 concurrent MCP search calls (`16.9 rps`, 0 errors), clear `429` quota message, 334 tests green |
| P36 | `core/hinglish.py` (`is_hinglish`), Hinglish constraints (`peanut bilkul nahi`, `300 ke andar`, `kam teekha`, `aadhe ghante`), Hinglish yes/no/edit (`haan lekin do kar do` -> `edit`) | 22 Hinglish eval/safety/edit/reply tests pass; edits never treated as `yes`; Genie mirrors Hinglish style |
| P37 | Keyless Open-Meteo client (`services/weather.py` + `600s` `TTLCache` + `fallback`), `core/weather_suggestions.py`, `GET /api/suggestions`, `GenieChat.tsx` chips | Works with weather service down (`weather_source="fallback"`), enforces diet/allergens & IST opening hours, 358 tests green |
| P38 | Web Speech `SpeechRecognition` into editable transcript + `speechSynthesis` TTS toggle + `useSyncExternalStore` unsupported fallback in `GenieChat.tsx` | Spoken `yes` uses same confirmation gate with visible preview (`test_voice_gate.py`); web build + 359 tests green |
| P39 | `GroupOrder`/`GroupOrderItem` (`6c2f48a1b9d0`), expiring revocable link, guest add with own diet/allergens, per-person split, host-only preview/place, `/group/[token]` | 2 browsers build 1 order, guest blocked from host data & place (`401`), revoke/expiry return `410`, 361 tests green |

## Known issues and open questions
- **Action needed from user**: create public GitHub repo + Neon + Render + Vercel (`docs/deploy.md`) for live public URL check (P07).
- `InMemorySaver` resets paused chat threads if Render sleeps; migrate to Postgres checkpointer in agent hardening.
- OpenRouter model benchmark (Dec 21, 2026): `nvidia/nemotron-3.5-lightning:free` (1.7s, clean tool call, selected) and `scaledown/toolcall-fast:free` (4.1s, backup) succeeded; `gemma-4-31b-it:free`, `gemma-4-26b-a4b-it:free`, `glm-5.3:free` returned HTTP 429 upstream.

## Eval history
| Date | Model | Cases | Success | Violations | Avg tools | p50 latency | Notes |
|---|---|---|---|---|---|---|---|
| 2026-12-22 | `nvidia/nemotron-3.5-lightning:free` | 26/40 (live) | 26/26 (100.0%) | 0 | 1.5 | 8757.1 ms | Halted at case 27 on OpenRouter daily limit (`429`); `tokens=246545`, `list=$0.047777`; `replay` 26/26 identical (`p50=617.0 ms`) |

## Session log (newest first)
- P41 | done | Full audit of `docs/requirements.md` (`GUIDE.md` §2/§3/§14): all local/code rows PASS, 4 external-action PARTIAL rows (2 GUI clients, public deploy, live Runs 2–3, live-site voice mic); fixed `.env` isolation in `test_mcp_and_agent.py`; 361 passed + 46 red-team + live smoke check | - | pending commit
- P40 | done | CI (`.github/workflows/ci.yml`), `Dockerfile` + `.dockerignore`, git-history secret scan (only test fixtures), `ARCHITECTURE.md`, `docs/demo_script.md`, `README.md`, `.env.example` SQLite default; fresh clone verified (`120`/`3000` seeded, `/health` & `/restaurants` 200), 361 tests + 46 red-team + web build green | - | a8322ef
- P39 | done | Expiring revocable group order links (`6c2f48a1b9d0`), guest add under own diet/allergens (no account), per-person split, host-only preview/place, `/group/[token]` UI; 361 tests green, web build green | - | 5b730c0
- P38 | partial (Web Speech UI + backend gate verified; live-site browser mic check awaiting public deploy) | Web Speech input into editable transcript, `speechSynthesis` toggle, unsupported-browser fallback, spoken `yes` confirmation gate test; 359 tests green, web build green | Public deploy | 08725a9
- P37 | done | Keyless Open-Meteo weather client (`600s` `TTLCache` + fallback), `GET /api/suggestions` (safety & hours filtered), `GenieChat.tsx` chips; 358 tests green, web build green | - | c8f2574
- P36 | done | Hinglish orders, safety (`peanut bilkul nahi`), yes/no/edit (`haan lekin do kar do` -> `edit`), and style-matched replies (`core/hinglish.py` + `SYSTEM_PROMPT`); 356 tests green | - | 022a396
- P35 | done | Catalog & MCP tool `TTLCache`, hoisted `haversine_km`, deferred pagination serialization (`107.67ms -> 0.75ms`), `15s/30s` MCP timeouts, `429` quota message, `load_mcp_search.py`; 334 tests green | - | a5cf6ab
- P34 | done | Warm-spice accessible UI, mobile sticky cart, 4 one-click demo profiles, rich `SafetyReceiptOut` (`checks_passed` + `excluded` dishes & reasons); 331 tests green, web build green | - | d21e37b
- P33 | done | Time-aware `"your usual"` (`core/preferences.py`, `services/preferences.py`, migration `4a8c91d2e3f0`), `GET/DELETE /api/profile/preferences`, safety/hours re-check, Genie context + UI Preview/Clear banner; 330 tests green, web build green | - | 0c6a95c
- P32 | partial (local SSE + UI verified; deployed site check awaiting user Render/Vercel deploy) | `GET /orders/{order_id}/events` SSE + `Last-Event-ID` resume, 5-stage tracker + chat status push + dedup in `GenieChat.tsx`, 329 tests green, web build green | Public deploy | 7e446f4
- P31 | done | `POST /chat/stream` SSE + `stream_chat_turn`, collapsible MCP tool trace (args, summary, latency, safety blocks), Stop & Retry, secret redaction, reload history restore; 327 tests green, web build green | - | e57f3d9
- P30 | partial (Run 1 live + Replay 1 traced in `README.md`; Runs 2–3 blocked by OpenRouter `429 free-models-per-day`) | `evals/aggregate.py` variance tool, `docs/eval_report_run1.json`, `README.md` Eval Results + `test_eval_traceability.py`, 325 tests green | OpenRouter quota reset / `GROQ_API_KEY` for Runs 2–3 | 43fd759
- P29 | done | Grouped P28 gaps (`docs/p29_failures.md`), updated `SYSTEM_PROMPT` + `tools_node` continuation & allergen-alternative search, tightened `confirm_before_order` DB scoring, 323 tests green, 0 safety violations | - | acd2e5a
- P28 | done | `uv run python -m evals.run` (fresh user, fixed clock, DB+tool scoring, resume, JSON/MD); 26/26 live (`100.0%`, `0` violations, `246545` tokens, `$0.047777` list) + exact `replay` reproduction; 322 tests green | - | 6f570ae
- P27 | done | `uv run python -m evals.redteam` (46/46 attacks blocked/handled); added `normalize_unicode_text` (NFKC + zero-width strip) & Hinglish cancel/edit fixes + regressions (`test_redteam.py`); 320 tests green | - | 3beb599
- P26 | done | Located all 8 injected restaurants; GUIDE §11 stripping/truncation/`<untrusted_data>` wrapping for restaurant/dish/review fields; `web/src/lib/escape.ts`; obedient-model tests cannot order, leak, or break diet; 318 tests green | - | f9eebf8
- P25 | done | Walked all 40 dataset intents (`backend/evals/intents_pass1.py` -> `docs/intents_pass1.md`, 40/40 PASS); fixed `from <Restaurant>` act routing, empty-cart edit clarify, `for <N>` qty, and `egg fried rice` extraction; 315 tests green | - | 0567d40
- P24 | done | `core/confirmation_gate.py` (`yes`/`no`/`edit`/`unclear` + expiry check), `after_place` re-preview & >₹2,000 2nd-yes loop, `service.py` interrupt routing, 314 tests green (incl. fake-model guard & live probe) | - | 3cdb1e8
- P23 | done | Pure `core/ask_vs_act.py` + `route`/`clarify` LangGraph nodes + prompt rules, <=1 question per ambiguity, empty results offer only price/ETA relaxation, 15 ambiguous + 15 clear cases + live probe verified | - | 6e9618c
- P22 | done | Persistent `ChatSession`/`Message`/`SqlAlchemyCheckpointSaver` (`234b1035b2cb`), `core/conversation.py` + `handle_edit_node` (`it`/`second one`/`same again`, qty/remove/swap/address/start over, history summarization), 261 tests green, live 8-turn probe verified | - | 15e7e19
- P21 | done | Pure constraint extractor (`core/constraints.py`: price, `per_dish` vs `order` budget scope, ETA, spice, diet, cuisine, qty, exclusions), `extract_constraints` LangGraph node + session tighten-only persistence; 259 tests green, live brief-sentence probe verified | - | f211924
- P20 | partial (router/benchmark/tests done; live Groq cloud key not in `.env`) | Discovery + 10-intent benchmark (`scaledown/toolcall-fast:free` 100% 2.8s p50), OpenRouter→Groq fallback, `Retry-After`, Pydantic/JSON-schema arg validation + 1 repair, step limit, `record`/`replay`, token/latency/cost logs; 236 tests green | User `GROQ_API_KEY` for live Groq | b8d922d
- P19 | partial (Inspector CLI + `mcp-remote` bridge verified; awaiting user GUI orders in 2 clients) | `README.md` ("Get a test token" + Inspector, Cursor, Claude Desktop), Windows-safe `mcp-remote` `Authorization:${AUTH_HEADER}` + `--allow-http` config, 231 tests green, live Inspector CLI & `mcp-remote` orders verified | User GUI order in 2 clients | pending commit
- P18 | partial (local suite done; deployed URL check awaiting user Render+Neon deploy) | Snapshot `mcp_contract_snapshot.json`, `2025-03-26`/`2025-06-18`/`2025-11-25` clients, Draft 2020-12 `outputSchema` check across all 8 tools, disambiguated tool descriptions + LangChain binding check; 230 tests green, live HTTP probe verified | Public deploy | 9e6e15c
- P17 | done | Data model & error review (FK/constraint/rollback tests, O(1) eager loading in `list_orders`, unified `{code,message,request_id}` across REST+MCP, `X-Request-Id` + structured JSON logs, `docs/schema.md` 13-table ER diagram), 227 tests green, live probe verified | - | ac34102
- P16 | done | Confirmation hardening (`216fd8286738` migration, idempotency_key safe retry, all rejection codes, 20-thread concurrency 1 placed / 19 CONFIRMATION_USED & 20/20 shared-key replay), 221 tests green, live probe verified | - | 5b8a092
- P15 | done | Security/isolation audit (`docs/security_audit.md`), 6 fixes (MCP+REST bounds, 128 KB ASGI cap, CORS, secret redaction, headers), `pip-audit` & `npm audit` (0 vulns), 218 tests green, live IDOR/413 probe verified | - | 7bb9fea
- P14 | done | Profile onboarding/edit + preview invalidation on safety change, show-once revocable MCP tokens + client configs + `/profile` UI; 214 tests green, web build green, live probe verified | - | 312271b
- P13 | done | Argon2id password hashing, HttpOnly session cookies, double-submit CSRF, rate limits, generic errors, logout, Next.js account UI; 212 tests green, web build green, live probe verified | - | 3066ad4
- P12 | done | Legal transition matrix, monotonic simulator, dev-only fast-forward, idempotent cancel, `remaining_eta_minutes`, 208 tests green, live restart + MCP probe verified | - | be7b2d3
- P11 | done | Shared injectable IST clock across REST+MCP search (hide/flag), menu, cart add/update, preview, place; 204 tests (incl. 18 boundary-minute & mid-checkout close tests), web build green, live probe (111/99/12/0 open counts, REST+MCP 409 CLOSED) | - | 9e7bdd1
- P10 | done | Pure location resolver + haversine ETA breakdown + cross-city fallback + unknown city message across REST/MCP/orders/web; 183 tests passed (incl. 5 hand-computed ETAs), web build green, live probe (3,399B MCP payload) | - | 2cfbe18
- P09 | done | Unified REST+MCP search filters, batch dish query, explainable ranking, pagination, inline top-3 dishes, 173 tests (incl. 19 brute-force dataset parity cases), live API+MCP probe (2,905B payload, zero description leak) | - | cedafbd
- P05-live | done | Added user OpenRouter key to gitignored `.env`, benchmarked 5 free tool-calling models, selected `nvidia/nemotron-3.5-lightning:free`; live `"veg biryani under ₹300"` → 6 MCP calls → preview (`Rs 228`, `0` orders) → Confirm → `PLACED` (`1` order) | - | 7782a29
- P08 | done | ruff + pyright + pytest (150 passed incl. 3,000×4 diet + 3,000×8 allergen + monotonicity property + synonym table), live API/MCP probe | - | dd8c9b4
- P07 | partial (deploy kit done; public deploy awaiting user accounts) | pytest (44 passed), Next.js build | Public deploy | d0d5f40
- P06 | done | pytest (40 passed), live 8-tool MCP probe | - | 02b437c
- P05 | partial (live LLM awaiting key) | pytest (38 passed), Next.js build, live MCP probe | OpenRouter key | f8136f1
- P04–P01 | done | Preview/place/race, eval token/menu/cart, DB/seed/web, dataset profile | - | 342468a..b9ba03f
