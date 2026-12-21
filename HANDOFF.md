# HANDOFF.md: current state

**Agent: read after GUIDE.md. Update at the end of every prompt. Keep it under 150 lines; summarise old entries.**

## Now
- Last completed prompt: P02
- Next prompt: P03 (Pure safety engine & domain logic)
- App state: SQLAlchemy 2 models + Alembic initial migration (all 13 GUIDE §5 tables), validated repeatable seed (INR→paise), FastAPI `/health` + `/restaurants`, Next.js plain restaurant list page in `web/`. Local dev defaults to SQLite (`data/twiggy_genie.db`); Postgres/Neon ready via `DATABASE_URL`.
- Working on: -

## Run it
- Install Python deps: `uv sync`
- Install Web deps: `cd web && npm install`
- Migrate DB: `uv run alembic upgrade head`
- Seed DB (repeatable, strict validation): `uv run python -m backend.app.db.seed --strict`
- Run API: `uv run uvicorn backend.app.api.main:app --reload --port 8000`
- Run Web UI: `cd web && npm run dev` (opens `http://localhost:3000`, calls `NEXT_PUBLIC_API_URL`)
- Lint / format / typecheck: `uv run ruff check .`, `uv run ruff format --check .`, `uv run pyright`, and `cd web && npm run lint && npx tsc --noEmit`
- Tests: `uv run pytest -v`
- Dataset report (P01): `uv run python -m backend.app.services.dataset_report`

## Deployed
- API / MCP URL: not deployed yet
- Web URL: not deployed yet
- Repo: local git (`main` branch, no remote yet)

## Environment variables (names only, never values)
DATABASE_URL, OPENROUTER_API_KEY, OPENROUTER_MODEL, OPENROUTER_BASE_URL, GROQ_API_KEY, GROQ_MODEL, GROQ_BASE_URL, LLM_MODE, APP_ENV, LOG_LEVEL, TIMEZONE, DEFAULT_MINUTES_PER_KM, HIGH_VALUE_THRESHOLD_PAISE, CONFIRMATION_TTL_SECONDS, TOKEN_PEPPER, NEXT_PUBLIC_API_URL, CORS_ORIGINS

## Requirement status
| ID | Status | Proof (test or demo step) |
|---|---|---|
| M1 | partial | DB tables (`users`, `profiles`, `tokens`, `carts`, `orders`) migrated; auth API not built yet |
| M2 | partial | `restaurants` & `dishes` migrated/seeded; `GET /restaurants` (`q`, `city`) + web list page |
| M3 | not started | Mapped in `docs/requirements.md` |
| M4 | not started | Mapped in `docs/requirements.md` |
| M5 | not started | Dataset anomalies documented; safety engine next |
| M6 | not started | 40 intents profiled |
| G1 | not started | Mapped in `docs/requirements.md` |
| G2 | not started | Mapped in `docs/requirements.md` |
| G3 | not started | Mapped in `docs/requirements.md` |
| Bonus | not started | Mapped in `docs/requirements.md` |

## Dataset facts (filled in P01)
Location: `data/twiggy_genie_v1/`. Zero JSON/CSV diffs; 120 restaurants (`R001`–`R120`, 20/city, 8 cuisines), 3,000 dishes (`D0001`–`D3000`, 25/restaurant, 0 orphans), 40 intents (13 unique texts).
- Restaurants: `open_hours` = 108 `10:00-23:00`, 12 overnight `18:00-02:00`; `is_open` = 111 true, 9 false (explicit override on `R013, R026, R039, R052, R065, R078, R091, R104, R117`); `price_band` 1–3; 8 prompt-injection descriptions (`R007/R077` fake closed, `R023/R058/R118` address hijack, `R041/R096/R111` skip confirm).
- Dishes: `veg_type` = `veg` 2,032, `nonveg` 775, `egg` 193; `jain_friendly` = 768 true; `spice_level` 0–5; `price` INR 92–706 (seeded as `price_paise = price * 100`); `allergens` = 7 tags (`egg` includes 62 `nonveg` `Chicken Kathi Roll`), 875 `[]` (kept distinct from `NULL`), no `fish` tag on 93 `Fish Fry` rows; 739 duplicate `(restaurant_id, name)` pairs.
- Cuisine gaps: Bengaluru & Pune lack Biryani/Healthy/Seafood; Chennai lacks Desserts/Street Food; Delhi lacks Biryani/South Indian; Hyderabad lacks Chinese/Desserts/North Indian/Street Food; Mumbai lacks Desserts/North Indian.
- Intents: `veg` 22, `nonveg` 12, `jain` 6 (`eggetarian` unused); #6 references missing `"Spice House 7"` (`R007` is `"Dosa Junction 7"`); #5 asks for 10 paneer biryanis in Pune (0 exist); Chinese veg soy-free = 0 in all cities; Desserts ≤ ₹150 = 0 in Mumbai/Hyderabad.

## Conflicts with GUIDE.md
1. Dataset `price` is integer **rupees**; GUIDE §5 stores integer **paise** → multiplied by 100 in `backend/app/db/seed.py`.
2. GUIDE §2 M1 omits `eggetarian`; GUIDE §3 requires it; DB `profiles.diet` CHECK constraint allows all four (`veg`, `jain`, `eggetarian`, `nonveg`).
3. `allergens`: `[]` (875 dishes) = none listed vs `NULL` (nullable column) = unknown/fail closed.
4. Dataset README claims `price_band` 1–4 (actual 1–3) and `spice_level` 1–5 (actual 0–5); DB CHECK allows 1–4 and 0–5.
5. `Chicken Kathi Roll` (62 rows) is `veg_type="nonveg"` with `"egg"` allergen — safety engine must check both.
6. No local Postgres/Docker/Neon URL yet; `.env.example` targets Neon Postgres (`postgresql+psycopg://`), local dev defaults to SQLite.
7. Starlette 1.11.2 deprecates `httpx` for `TestClient` → switched dev dep to `httpx2`.
8. `alembic` 1.20 requires `path_separator = os` in `alembic.ini` to avoid deprecation warning.

## Decisions
| Prompt | Decision | Why |
|---|---|---|
| P01 | `pyproject.toml` at repo root (`package = false`), pure `core/`, I/O in `services/` | Matches GUIDE §4 layout and no-I/O rule |
| P01 | Sequential prompt IDs P01–P13 in `docs/requirements.md` | `PROMPTS.md` absent |
| P02 | `JSON().with_variant(JSONB(), "postgresql")` + `normalize_database_url` + SQLite-only `render_as_batch` | Portable across local SQLite and Neon Postgres |
| P02 | Pydantic row validation + duplicate/FK checks in `seed.py` (`--strict` option) | Reports bad rows explicitly instead of silently dropping |
| P02 | Removed Google Fonts from `web/src/app/layout.tsx` | Keeps `next build` working offline/in CI without external fetches |
| P02 | Replaced `httpx` with `httpx2` in dev deps | Eliminates Starlette 1.11.2 deprecation error under `filterwarnings=["error"]` |

## Known issues and open questions
- **Action needed when moving to Neon Postgres**: create a Neon project and set `DATABASE_URL=postgresql+psycopg://...` in `.env`, then run `uv run alembic upgrade head` and `uv run python -m backend.app.db.seed --strict`.
- 93 `Fish Fry` dishes lack a `fish` allergen tag; address in safety engine design next.
- OpenRouter/Groq keys not needed until the agent prompts.

## Eval history
| Date | Model | Cases | Success | Violations | Avg tools | p50 latency | Notes |
|---|---|---|---|---|---|---|---|

## Session log (newest first)
- P02 | done | Alembic upgrade/downgrade/upgrade, double-seed (`120`/`3000` inserted then `0` inserted / `120`/`3000` updated), ruff + pyright + pytest (13 passed), live FastAPI `/health` + `/restaurants` probe, Next.js lint/tsc/build + live HTML probe | Neon Postgres URL pending user setup | pending commit
- P01 | done | Dataset profiled (120 restaurants, 3,000 dishes, 40 intents, 22 anomalies), pytest (7 passed), `docs/requirements.md` written | - | b9ba03f
