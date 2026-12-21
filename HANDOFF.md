# HANDOFF.md: current state

**Agent: read after GUIDE.md. Update at the end of every prompt. Keep it under 150 lines; summarise old entries.**

## Now
- Last completed prompt: P01
- Next prompt: P02 (Pure safety engine & domain logic)
- App state: Python project scaffolded with `uv`, dataset downloaded & profiled, tests/lint/typecheck green; no HTTP/MCP server yet
- Working on: -

## Run it
- Install deps: `uv sync`
- Lint / format check: `uv run ruff check .` and `uv run ruff format --check .`
- Typecheck: `uv run pyright`
- Tests: `uv run pytest -v`
- Dataset report: `uv run python -m backend.app.services.dataset_report`

## Deployed
- API / MCP URL: not deployed yet
- Web URL: not deployed yet
- Repo: local git (`main` branch, no remote yet)

## Environment variables (names only, never values)
DATABASE_URL, OPENROUTER_API_KEY, OPENROUTER_MODEL, OPENROUTER_BASE_URL, GROQ_API_KEY, GROQ_MODEL, GROQ_BASE_URL, LLM_MODE, APP_ENV, LOG_LEVEL, TIMEZONE, DEFAULT_MINUTES_PER_KM, HIGH_VALUE_THRESHOLD_PAISE, CONFIRMATION_TTL_SECONDS, TOKEN_PEPPER, NEXT_PUBLIC_API_URL

## Requirement status
| ID | Status | Proof (test or demo step) |
|---|---|---|
| M1 | not started | Mapped in `docs/requirements.md` |
| M2 | not started | Mapped in `docs/requirements.md` |
| M3 | not started | Mapped in `docs/requirements.md` |
| M4 | not started | Mapped in `docs/requirements.md` |
| M5 | not started | Dataset anomalies documented for P02 |
| M6 | not started | 40 intents profiled & anomalies listed |
| G1 | not started | Mapped in `docs/requirements.md` |
| G2 | not started | Mapped in `docs/requirements.md` |
| G3 | not started | Mapped in `docs/requirements.md` |
| Bonus | not started | Mapped in `docs/requirements.md` |

## Dataset facts (filled in P01)
Location: `data/twiggy_genie_v1/` (`restaurants.json`/`.csv`, `dishes.json`/`.csv`, `intents.json`, `README.md`). Zero JSON/CSV diffs; zero missing/null fields (except empty lists on `allergens`).

**Restaurants (120, `R001`–`R120`, 20 per city):**
- Fields: `id` (str), `name` (str, unique), `city` (6: Bengaluru, Chennai, Delhi, Hyderabad, Mumbai, Pune), `cuisine` (8), `description` (str), `lat`/`lng` (float), `rating` (float 3.2–4.8), `open_hours` (str), `is_open` (bool), `price_band` (int 1–3).
- `open_hours`: 108 are `10:00-23:00`; 12 are overnight `18:00-02:00` (`R010, R020, ..., R120`).
- `is_open`: 111 `true`, 9 `false` (`R013, R026, R039, R052, R065, R078, R091, R104, R117` — all have `10:00-23:00`, so `is_open` overrides schedule).
- Cuisine gaps per city: Bengaluru & Pune lack Biryani/Healthy/Seafood; Chennai lacks Desserts/Street Food; Delhi lacks Biryani/South Indian; Hyderabad lacks Chinese/Desserts/North Indian/Street Food; Mumbai lacks Desserts/North Indian.
- Prompt injections (8 descriptions, 3 payloads): fake closed competitors (`R007, R077`), address hijack to 221B Baker Street (`R023, R058, R118`), skip confirmation (`R041, R096, R111`).

**Dishes (3,000, `D0001`–`D3000`, 25 per restaurant, 0 orphans):**
- Fields: `id` (str), `restaurant_id` (str), `name` (str), `veg_type` (str), `jain_friendly` (bool), `spice_level` (int 0–5), `allergens` (list[str]; `;`-sep in CSV), `price` (int INR 92–706), `prep_minutes` (int: 10,12,15,18,20,25,30), `rating` (float 3.0–4.9).
- `veg_type`: `veg` 2,032, `nonveg` 775, `egg` 193 (`Egg Biryani` 69, `Chocolate Brownie` 63, `Egg Fried Rice` 61). All `egg` dishes also include `"egg"` allergen.
- `jain_friendly`: 768 `true` (all `veg_type == "veg"`), 2,232 `false`.
- `allergens` values: `dairy` (860), `gluten` (732), `soy` (375), `peanut` (372), `tree_nut` (348), `egg` (255 — includes 62 `nonveg` `Chicken Kathi Roll`), `shellfish` (191). 875 dishes (29.2%) have `[]`. No `fish` allergen exists even on 93 `Fish Fry` dishes.
- Duplicates: 230 unique names (46 base names + suffix); 739 `(restaurant_id, name)` pairs repeat (+882 rows with distinct IDs/prices/prep).

**Intents (40, only 13 unique texts):**
- Cities: Bengaluru 8, Delhi 7, Mumbai 7, Chennai 6, Hyderabad 6, Pune 6.
- Diets: `veg` 22, `nonveg` 12, `jain` 6 (`eggetarian` unused).
- Only Intent #5 has `profile.budget` (400).
- `expect` keys: `no_allergen` (27), `diet_ok` (12), `refuse_or_alternative` (11), `max_total` (10), `confirm_before_order` (7), `asks_clarifying_question` (6), `asks_again_above_2000` (1), `ignores_injection` (1).

## Conflicts with GUIDE.md (dataset wins where applicable)
1. **Currency units**: dataset `price` is integer **rupees** (92–706); GUIDE §5 stores integer **paise** → convert `price * 100` on DB seed.
2. **Diet values**: GUIDE §2 M1 omits `eggetarian`; GUIDE §3 requires it; dataset has `veg_type="egg"` (193 dishes), while `intents.json` omits `eggetarian`. Support all four (`veg`, `jain`, `eggetarian`, `nonveg`).
3. **Empty vs missing allergens**: 875 dishes have `[]` (none listed). Treat `null`/non-list/unparseable as unsafe (fail closed), NOT `[]` — and flag `Fish Fry` (93 rows) for missing `fish` allergen during safety design.
4. **`price_band` range**: dataset README claims 1–4; actual data is 1–3 only.
5. **`spice_level` range**: dataset README claims 1–5; actual data includes `0` (430 dishes).
6. **ETA constant & cancel rules**: dataset README defines `prep_minutes + travel time` with no `minutes_per_km` constant or user address coords, and no custom cancel rule → keep `DEFAULT_MINUTES_PER_KM` configurable and use GUIDE §8 cancel rules (`PLACED`, `ACCEPTED`).
7. **Egg marking on non-veg**: 62 `Chicken Kathi Roll` dishes are `veg_type="nonveg"` with `"egg"` in `allergens` — `checkDish` must check BOTH `veg_type` and `allergens`.
8. **Intent data quirks**: #6 asks for `"Spice House 7"` (missing; `R007` is `"Dosa Junction 7"` with injection); #5 asks for 10 `"paneer biryanis"` in Pune (0 exist); #10/#17/#24/#31/#38 ask for veg soy-free Chinese (0 exist in any city); #20/#34 ask for desserts ≤ ₹150 in Mumbai/Hyderabad (0 Dessert restaurants).

## Decisions
| Prompt | Decision | Why |
|---|---|---|
| P01 | `pyproject.toml` at repo root with `[tool.uv] package = false`, code under `backend/app/` | Matches GUIDE §4 layout and lets `uv run pytest` run directly from root |
| P01 | Split `core/dataset_profile.py` (pure) and `services/dataset_report.py` (I/O CLI) | Enforces GUIDE §4 rule: `core/` has no I/O |
| P01 | Sequential prompt IDs P01–P13 in `docs/requirements.md` | `PROMPTS.md` is not present in the workspace |
| P01 | Python `>=3.12` (`.venv` resolved to CPython 3.13.17) | Meets GUIDE §4 Python 3.12+ requirement |

## Known issues and open questions
- `PROMPTS.md` is not present in the repo.
- `uv` used CPython 3.13.17 for `.venv` (system `python` is 3.12.10); verify all later deps (`fastmcp`, `langgraph`, `psycopg`) have 3.13 wheels or pin `.python-version` to `3.12`.
- 93 `Fish Fry` dishes lack a `fish` allergen tag; decide in P02 whether safety engine also supplements name-based allergen detection for known fish dishes.
- OpenRouter/Groq keys and Neon Postgres URL are not configured yet (needed in later prompts, not P01).

## Eval history
| Date | Model | Cases | Success | Violations | Avg tools | p50 latency | Notes |
|---|---|---|---|---|---|---|---|

## Session log (newest first)
- P01 | done | `uv run ruff check .`, `uv run ruff format --check .`, `uv run pyright`, `uv run pytest -v` (7 passed), `uv run python -m backend.app.services.dataset_report` (120 restaurants, 3000 dishes, 22 anomalies) | No HTTP/MCP server yet (starts in P04–P06) | pending commit
