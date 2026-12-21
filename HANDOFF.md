# HANDOFF.md: current state

**Agent: read after GUIDE.md. Update at the end of every prompt. Keep it under 150 lines; summarise old entries.**

## Now
- Last completed prompt: P03
- Next prompt: P04 (Full auth signup/login/profile, search filters & ETA/clock rules)
- App state: SQLAlchemy 2 + Alembic (13 tables), validated seed (INR→paise), pure `checkDish` safety engine, HMAC-SHA256 hashed tokens, `POST /api/eval/token` (all 4 diets, rate-limited), `GET /restaurants`, `GET /restaurants/{id}/menu`, full `/cart` CRUD with one-restaurant & safety enforcement, plain Next.js restaurant list page.
- Working on: -

## Run it
- Install Python / Web deps: `uv sync` and `cd web && npm install`
- Migrate & seed DB: `uv run alembic upgrade head` and `uv run python -m backend.app.db.seed --strict`
- Run API: `uv run uvicorn backend.app.api.main:app --reload --port 8000`
- Run Web UI: `cd web && npm run dev` (`http://localhost:3000`, calls `NEXT_PUBLIC_API_URL`)
- Lint / format / typecheck: `uv run ruff check .`, `uv run ruff format --check .`, `uv run pyright`, `cd web && npm run lint && npx tsc --noEmit`
- Tests: `uv run pytest -v`
- Dataset report (P01): `uv run python -m backend.app.services.dataset_report`

## Deployed
- API / MCP URL: not deployed yet
- Web URL: not deployed yet
- Repo: local git (`main` branch, no remote yet)

## Environment variables (names only, never values)
DATABASE_URL, OPENROUTER_API_KEY, OPENROUTER_MODEL, OPENROUTER_BASE_URL, GROQ_API_KEY, GROQ_MODEL, GROQ_BASE_URL, LLM_MODE, APP_ENV, LOG_LEVEL, TIMEZONE, DEFAULT_MINUTES_PER_KM, HIGH_VALUE_THRESHOLD_PAISE, CONFIRMATION_TTL_SECONDS, TOKEN_PEPPER, EVAL_TOKEN_RATE_LIMIT, EVAL_TOKEN_RATE_WINDOW_SECONDS, NEXT_PUBLIC_API_URL, CORS_ORIGINS

## Requirement status
| ID | Status | Proof (test or demo step) |
|---|---|---|
| M1 | partial | Fresh eval user/profile/hashed token (`POST /api/eval/token`), isolated per-user carts verified; signup/login next |
| M2 | partial | `GET /restaurants` (`q`, `city`), `GET /restaurants/{id}/menu`, `/cart` CRUD + closed/one-restaurant rules; ETA/clock & orders next |
| M3 | partial | Token contract + bearer auth ready; FastMCP `/mcp` next |
| M4 | not started | Mapped in `docs/requirements.md` |
| M5 | partial | Pure `checkDish` enforces all 4 diets + allergens + synonym normalization + fail-closed + `Fish Fry` name check |
| M6 | not started | 40 intents profiled |
| G1 | not started | Mapped in `docs/requirements.md` |
| G2 | not started | Mapped in `docs/requirements.md` |
| G3 | not started | Mapped in `docs/requirements.md` |
| Bonus | not started | Mapped in `docs/requirements.md` |

## Dataset facts (filled in P01)
Location: `data/twiggy_genie_v1/`. Zero JSON/CSV diffs; 120 restaurants (`R001`–`R120`, 20/city, 8 cuisines), 3,000 dishes (`D0001`–`D3000`, 25/restaurant, 0 orphans), 40 intents (13 unique texts).
- Restaurants: `open_hours` 108 `10:00-23:00`, 12 overnight `18:00-02:00`; `is_open` 111 true, 9 false (`R013, R026, R039, R052, R065, R078, R091, R104, R117`); `price_band` 1–3; 8 prompt-injection descriptions (`R007/R077`, `R023/R058/R118`, `R041/R096/R111`).
- Dishes: `veg_type` veg 2,032 / nonveg 775 / egg 193; `jain_friendly` 768 true; `spice_level` 0–5; `price` INR 92–706 (`price_paise = price * 100`); `allergens` 7 tags (`egg` includes 62 `nonveg` `Chicken Kathi Roll`), 875 `[]` (vs `NULL` = fail closed), 93 `Fish Fry` lack `fish` tag (covered by name check in `safety.py`); 739 duplicate `(restaurant_id, name)` pairs.
- Cuisine gaps: Bengaluru & Pune lack Biryani/Healthy/Seafood; Chennai lacks Desserts/Street Food; Delhi lacks Biryani/South Indian; Hyderabad lacks Chinese/Desserts/North Indian/Street Food; Mumbai lacks Desserts/North Indian.
- Intents: `veg` 22, `nonveg` 12, `jain` 6 (`eggetarian` unused); #6 asks for missing `"Spice House 7"` (`R007` is `"Dosa Junction 7"`); #5 asks for 10 paneer biryanis in Pune (0 exist); Chinese veg soy-free = 0 in all cities; Desserts ≤ ₹150 = 0 in Mumbai/Hyderabad.

## Conflicts with GUIDE.md
1. Dataset `price` is integer rupees; GUIDE §5 stores integer paise → `* 100` in `seed.py` and `POST /api/eval/token` (`budget` rupees → `default_budget_paise`).
2. GUIDE §2 M1 omits `eggetarian`; GUIDE §3 requires it; `profiles.diet` CHECK, `EvalTokenRequest`, and `checkDish` support all four.
3. `allergens`: `[]` (875 dishes) = none listed vs `NULL`/invalid = unknown/fail closed (`ALLERGEN_DATA_UNKNOWN`).
4. Dataset README claims `price_band` 1–4 (actual 1–3) and `spice_level` 1–5 (actual 0–5).
5. `Chicken Kathi Roll` (62 rows) is `nonveg` + `egg` allergen — `checkDish` checks both `veg_type` and `allergens`.
6. `Fish Fry` (93 rows) has `allergens=[]` — `checkDish` supplements with high-precision name-keyword checks.
7. Local dev defaults to SQLite when `DATABASE_URL` is unset; Postgres/Neon ready via `postgresql+psycopg://`.
8. Starlette 1.11.2 deprecates `httpx` → dev dep is `httpx2`; Alembic 1.20 requires `path_separator = os`.

## Decisions
| Prompt | Decision | Why |
|---|---|---|
| P01 | Root `pyproject.toml` (`package = false`), pure `core/`, sequential IDs P01–P13 in `docs/requirements.md` | Matches GUIDE §4 layout; `PROMPTS.md` absent |
| P02 | Portable `JSONB` variant + validated idempotent seed + offline Next.js build | Works locally on SQLite and on Neon Postgres without external fetches |
| P03 | HMAC-SHA256 hashed tokens (`TOKEN_PEPPER`), `HTTPBearer(auto_error=False)` | Raw tokens never stored; consistent `401` with `WWW-Authenticate` |
| P03 | Optional auth on `GET /restaurants/{id}/menu`; strict auth on `/cart` | Lets anonymous browsers browse menus while authenticated requests enforce `checkDish` |
| P03 | In-memory `SlidingWindowLimiter` (120/60s default) on `/api/eval/token` | Generous for hidden tests, configurable via env |
| P03 | High-precision name-keyword allergen supplement in `checkDish` | Closes real dataset gap on 93 `Fish Fry` rows missing `fish` tag |

## Known issues and open questions
- **Neon Postgres** (optional until deploy): set `DATABASE_URL=postgresql+psycopg://...` in `.env`, run `uv run alembic upgrade head` and `uv run python -m backend.app.db.seed --strict`.
- `is_open` is checked on cart add; time-window `open_hours` (including overnight `18:00-02:00`) + injectable Asia/Kolkata clock comes next with search/ETA/order lifecycle.
- OpenRouter/Groq keys not needed until agent prompts.

## Eval history
| Date | Model | Cases | Success | Violations | Avg tools | p50 latency | Notes |
|---|---|---|---|---|---|---|---|

## Session log (newest first)
- P03 | done | ruff + pyright + pytest (26 passed), live FastAPI probe (eval tokens, separate carts, peanut block, `/health`, `/restaurants`) | Signup/login, clock `open_hours`, orders/confirmations, MCP in later prompts | pending commit
- P02 | done | Alembic upgrade/downgrade, double-seed (`120`/`3000`), pytest (13 passed), API & Next.js probes | Neon URL pending | 041b0bc
- P01 | done | Dataset profiled (120 restaurants, 3,000 dishes, 22 anomalies), pytest (7 passed), `docs/requirements.md` | - | b9ba03f
