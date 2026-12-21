# HANDOFF.md: current state

**Agent: read after GUIDE.md. Update at the end of every prompt. Keep it under 150 lines; summarise old entries.**

## Now
- Last completed prompt: P06 (P05 code/MCP/UI also committed in `f8136f1`; live OpenRouter run still needs `OPENROUTER_API_KEY` + `OPENROUTER_MODEL` in `.env`)
- Next prompt: P07 (Auth signup/login/profile, SSE streaming, or live LLM eval once key is provided)
- App state: Hardened FastMCP server (`fastmcp==3.4.16` + `mcp==1.30.0`) mounted directly at `/mcp` with all **8 exact GUIDE §3 tools**, Pydantic input/output schemas, `structuredContent`, full `ToolAnnotations`, typed `isError` payloads, pagination, custom bearer `TokenVerifier`; timestamp-based order lifecycle simulator (`PLACED → ACCEPTED → PREPARING → OUT_FOR_DELIVERY → DELIVERED`) + `cancel_order`; LangGraph Genie agent (`langchain-mcp-adapters`, Confirm-only `place_order` gate); Next.js `/` & `/chat`.
- Working on: -

## Run it
- Install Python / Web deps: `uv sync` and `cd web && npm install`
- Migrate & seed DB: `uv run alembic upgrade head` and `uv run python -m backend.app.db.seed --strict`
- Run API + MCP: `uv run uvicorn backend.app.api.main:app --reload --port 8000` (MCP at `http://localhost:8000/mcp`)
- Run Web UI: `cd web && npm run dev` (`http://localhost:3000` and `http://localhost:3000/chat`)
- Lint / format / typecheck: `uv run ruff check .`, `uv run ruff format --check .`, `uv run pyright`, `cd web && npm run lint && npx tsc --noEmit && npm run build`
- Tests: `uv run pytest -v`
- Dataset report (P01): `uv run python -m backend.app.services.dataset_report`

## Deployed
- API / MCP URL: not deployed yet
- Web URL: not deployed yet
- Repo: local git (`main` branch, no remote yet)

## Environment variables (names only, never values)
DATABASE_URL, OPENROUTER_API_KEY, OPENROUTER_MODEL, OPENROUTER_BASE_URL, GROQ_API_KEY, GROQ_MODEL, GROQ_BASE_URL, LLM_MODE, APP_ENV, LOG_LEVEL, TIMEZONE, DEFAULT_MINUTES_PER_KM, DELIVERY_FEE_PAISE, HIGH_VALUE_THRESHOLD_PAISE, CONFIRMATION_TTL_SECONDS, ORDER_STAGE_SECONDS, TOKEN_PEPPER, EVAL_TOKEN_RATE_LIMIT, EVAL_TOKEN_RATE_WINDOW_SECONDS, NEXT_PUBLIC_API_URL, CORS_ORIGINS, MCP_SERVER_URL

## Requirement status
| ID | Status | Proof (test or demo step) |
|---|---|---|
| M1 | partial | Fresh eval user/profile/hashed token, isolated carts & orders; signup/login next |
| M2 | partial | Search (`q`, `city`, dish/price/rating/pagination), menu, cart, clock/open-hours, preview/place, lifecycle simulator & cancel |
| M3 | done (local) | All 8 exact MCP tools with input/output schemas, `structuredContent`, annotations, typed `isError`, 401 auth; external Inspector/Cursor/Claude docs pending |
| M4 | partial | LangGraph Genie via `langchain-mcp-adapters` + `interrupt()` Confirm button + `/chat` UI; live OpenRouter run pending key |
| M5 | partial | `checkDish` in menu/cart/preview/place/MCP, > ₹2,000 gate, no descriptions to model, `place_order` blocked from LLM |
| M6 | not started | 40 intents profiled |
| G1 | partial | Visible tool trace panel with latency per step; SSE streaming next |
| G2 | not started | Mapped in `docs/requirements.md` |
| G3 | not started | Mapped in `docs/requirements.md` |
| Bonus | not started | Mapped in `docs/requirements.md` |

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
6. `langchain-mcp-adapters==0.3.1` fails to import with `mcp>=2.0.0` → pinned `mcp>=1.24.0,<2.0.0` (`1.30.0`) and `fastmcp==3.4.16`.
7. Starlette 1.11.2 deprecates `httpx` in `TestClient` → dev dep uses `httpx2`.
8. `alembic` 1.20 requires `path_separator = os`; SQLAlchemy `UPDATE` uses `synchronize_session=False` for SQLite datetimes.

## Decisions
| Prompt | Decision | Why |
|---|---|---|
| P01–P04 | Root `pyproject.toml`, pure `core/`, portable `JSONB`, HMAC-SHA256 tokens, `checkDish`, atomic `UPDATE` confirm | Core safety & schema foundation |
| P05 | Pin `fastmcp==3.4.16` + `mcp>=1.24.0,<2.0.0`; mount `mcp.http_app(path="/mcp")` at `/` | Compatibility with `langchain-mcp-adapters` and zero `307` redirect |
| P05 | Withhold `place_order` from `model.bind_tools()`; block in `tools_node`; omit restaurant descriptions | Enforces Confirm gate & prompt-injection defence |
| P06 | Timestamp-based lifecycle simulator (`ORDER_STAGE_SECONDS=0,15,45,90,150`) persisted as `order_events` | Survives restarts; idempotent across reads; cancels allowed only in `PLACED`/`ACCEPTED` |
| P06 | Full `ToolAnnotations`, `outputSchema`, `structuredContent`, `offset`/`limit=8` pagination, `isError` JSON payloads | Matches GUIDE §3 & §9 completely |

## Known issues and open questions
- **Action needed from user for live P05 LLM run**: create `.env` from `.env.example`, add `OPENROUTER_API_KEY` and `OPENROUTER_MODEL`.
- **Optional (before deploy)**: add Neon Postgres `DATABASE_URL` and replace `InMemorySaver` with Postgres checkpointer.

## Eval history
| Date | Model | Cases | Success | Violations | Avg tools | p50 latency | Notes |
|---|---|---|---|---|---|---|---|

## Session log (newest first)
- P06 | done | ruff + pyright + pytest (40 passed), live 8-tool `fastmcp.Client` probe (schemas, annotations, 401, fake `place_order`, track, cancel) | - | pending commit
- P05 | partial (code/MCP/graph/UI done; live LLM awaiting key) | ruff + pyright + pytest (38 passed), Next.js build, live API+MCP+`/chat` probe | Needs `OPENROUTER_API_KEY` & `OPENROUTER_MODEL` | f8136f1
- P04 | done | ruff + pyright + pytest (32 passed incl. race), live probe | - | 342468a
- P03 | done | ruff + pyright + pytest (26 passed), live probe | - | ec34d81
- P02 | done | Alembic, double-seed (`120`/`3000`), pytest (13 passed), API & Next.js probes | Neon URL pending | 041b0bc
- P01 | done | Dataset profiled (120/3,000/40, 22 anomalies), pytest (7 passed) | - | b9ba03f
