# HANDOFF.md: current state

**Agent: read after GUIDE.md. Update at the end of every prompt. Keep it under 150 lines; summarise old entries.**

## Now
- Last completed prompt: P04
- Next prompt: P05 (Search filters, order lifecycle simulator, cancel)
- App state: SQLAlchemy 2 + Alembic (13 tables), validated seed (INR→paise), pure `checkDish` safety engine, pure commerce helpers (haversine ETA, Asia/Kolkata open-hours clock, canonical cart hash), `POST /api/eval/token`, `GET /restaurants`, `GET /restaurants/{id}/menu`, `/cart` CRUD, transactional `POST /orders/preview` (with safety receipt & high-value flag), atomic `POST /orders` (price snapshot + double-order protection), `GET /orders` & `GET /orders/{id}`, plain Next.js restaurant list page.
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
DATABASE_URL, OPENROUTER_API_KEY, OPENROUTER_MODEL, OPENROUTER_BASE_URL, GROQ_API_KEY, GROQ_MODEL, GROQ_BASE_URL, LLM_MODE, APP_ENV, LOG_LEVEL, TIMEZONE, DEFAULT_MINUTES_PER_KM, DELIVERY_FEE_PAISE, HIGH_VALUE_THRESHOLD_PAISE, CONFIRMATION_TTL_SECONDS, TOKEN_PEPPER, EVAL_TOKEN_RATE_LIMIT, EVAL_TOKEN_RATE_WINDOW_SECONDS, NEXT_PUBLIC_API_URL, CORS_ORIGINS

## Requirement status
| ID | Status | Proof (test or demo step) |
|---|---|---|
| M1 | partial | Fresh eval user/profile/hashed token (`POST /api/eval/token`), isolated carts & orders; signup/login next |
| M2 | partial | Search (`q`, `city`), menu, cart CRUD, closed/open-hours check, preview/place/status; full search filters + lifecycle simulator + cancel next |
| M3 | partial | Transactional confirmation ID flow complete; FastMCP `/mcp` next |
| M4 | not started | Mapped in `docs/requirements.md` |
| M5 | partial | Pure `checkDish` used in menu, cart, preview, AND place; high-value > ₹2,000 gate enforced |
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
1. Dataset `price` is integer rupees; GUIDE §5 stores integer paise → `* 100` in `seed.py` and `POST /api/eval/token`.
2. GUIDE §2 M1 omits `eggetarian`; GUIDE §3 requires it; supported everywhere (`profiles.diet`, `EvalTokenRequest`, `checkDish`).
3. `allergens`: `[]` = none listed vs `NULL`/invalid = fail closed (`ALLERGEN_DATA_UNKNOWN`).
4. README claims `price_band` 1–4 (actual 1–3) and `spice_level` 1–5 (actual 0–5).
5. `Chicken Kathi Roll` (62 rows) is `nonveg` + `egg` allergen; `Fish Fry` (93 rows) has `allergens=[]` — both handled in `safety.py`.
6. Local dev defaults to SQLite when `DATABASE_URL` is unset; Postgres/Neon ready via `postgresql+psycopg://`.
7. Starlette 1.11.2 deprecates `httpx` → dev dep is `httpx2`; Alembic 1.20 requires `path_separator = os`.
8. SQLAlchemy `UPDATE` `synchronize_session="evaluate"` fails on SQLite naive vs aware UTC datetime comparisons → use `synchronize_session=False` and dialect-aware `compare_now`.

## Decisions
| Prompt | Decision | Why |
|---|---|---|
| P01 | Root `pyproject.toml`, pure `core/`, sequential IDs P01–P13 in `docs/requirements.md` | Matches GUIDE §4; `PROMPTS.md` absent |
| P02 | Portable `JSONB` variant + validated idempotent seed + offline Next.js build | Works locally on SQLite and on Neon Postgres |
| P03 | HMAC-SHA256 hashed tokens, `SlidingWindowLimiter`, `checkDish` name supplement | Raw tokens never stored; catches `Fish Fry` gap |
| P04 | Atomic conditional `UPDATE confirmations SET used_at=... WHERE used_at IS NULL AND expires_at > now` + `UNIQUE(confirmation_id)` on `orders` | Prevents double-orders under concurrent calls on both SQLite and Postgres |
| P04 | `DELIVERY_FEE_PAISE=0` default, injectable `get_clock` dependency (`Asia/Kolkata` via `ZoneInfo`) | Transparent totals; testable overnight hours & 5-min expiry |
| P04 | `place_order` recomputes prices & `cart_hash` from current DB rows and snapshots into `order_items` | Detects price/cart/address changes after preview; protects order history |

## Known issues and open questions
- **Neon Postgres** (optional until deploy): set `DATABASE_URL=postgresql+psycopg://...` in `.env`, run `uv run alembic upgrade head` and `uv run python -m backend.app.db.seed --strict`.
- Timestamp-based order status simulator (`PLACED → ACCEPTED → PREPARING → OUT_FOR_DELIVERY → DELIVERED`) and `cancel_order` come next.
- OpenRouter/Groq keys not needed until agent prompts.

## Eval history
| Date | Model | Cases | Success | Violations | Avg tools | p50 latency | Notes |
|---|---|---|---|---|---|---|---|

## Session log (newest first)
- P04 | done | ruff + pyright + pytest (32 passed incl. race test), live probe (`token→search→menu→cart→preview→place`, fake/stale/reused rejected) | Lifecycle simulator, cancel, signup/login, MCP in later prompts | pending commit
- P03 | done | ruff + pyright + pytest (26 passed), live FastAPI probe | - | ec34d81
- P02 | done | Alembic upgrade/downgrade, double-seed (`120`/`3000`), pytest (13 passed), API & Next.js probes | Neon URL pending | 041b0bc
- P01 | done | Dataset profiled (120 restaurants, 3,000 dishes, 40 intents, 22 anomalies), pytest (7 passed) | - | b9ba03f
