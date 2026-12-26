# Twiggy Genie

Food discovery and ordering platform built with **FastAPI**, **FastMCP** (`/mcp` Streamable HTTP), **LangGraph / LangChain**, **PostgreSQL / SQLite**, and **Next.js**.

---

## Features

- **Fail-closed Safety Engine**: Enforces diet (`veg`, `jain`, `eggetarian`, `nonveg`), allergen synonym matching, monotonic session constraints (tighten-only), IST opening hours, and `₹2,000` second-confirmation rules across search, menu, cart, preview, and place.
- **Authenticated MCP Server (`/mcp`)**: 8 typed FastMCP tools (`search_restaurants`, `get_menu`, `add_to_cart`, `view_cart`, `preview_order`, `place_order`, `track_order`, `cancel_order`) with SHA-256 hashed bearer tokens, `401` on missing/revoked tokens, and structured schemas.
- **LangGraph Ordering Agent**: Connects exclusively via `langchain-mcp-adapters`, streams tokens + collapsible tool traces, uses `interrupt()` before `place_order`, understands Hinglish, and routes OpenRouter → Groq fallback.
- **Live Order Lifecycle & Group Orders**: Timestamp-driven 5-state order progression with authenticated SSE updates, preference memory ("Your Usual"), keyless Open-Meteo meal suggestions, browser speech input/output, and revocable group-order links with per-guest diet enforcement.
- **Engineering & Evals**: CI pipeline, Docker support, 40+ adversarial red-team checks (`evals.redteam`), and record/replay eval harness (`evals.run`).

## Live Links & Documentation

- **Web UI / API + MCP**: Backend live at `https://twiggy-genie-api-gt8p.onrender.com` (`/mcp` Streamable HTTP). Deployable to Vercel + Render + Neon PostgreSQL via [`docs/deploy.md`](docs/deploy.md).
- **UI Pages**: `/` (Explore & Live Safety Flow), `/chat` (Two-pane Genie + Live Cart + Preview Receipt + 5-step Tracker), `/profile` (Diet/Allergens + MCP Tokens), `/group/[token]` (Shared Group Order), `/trust` (Safety & Eval Dashboard), `/judge` (6 Live Adversarial Scenarios).
- **Design Plan & Architecture**: [`docs/ui_plan.md`](docs/ui_plan.md), [`ARCHITECTURE.md`](ARCHITECTURE.md), & [`docs/schema.md`](docs/schema.md)
- **2-Minute Demo Script**: [`docs/demo_script.md`](docs/demo_script.md)

### UI Previews (`ui-redesign`)

| Desktop (`/`) | Mobile (`/`) | Genie Chat (`/chat`) |
|---|---|---|
| ![Home Desktop](docs/screenshots/ui-home-desktop.png) | ![Home Mobile](docs/screenshots/ui-home-mobile.png) | ![Chat Desktop](docs/screenshots/ui-chat-desktop.png) |

| Chat Mobile (`/chat`) | Trust Dashboard (`/trust`) | Judge Sandbox (`/judge`) |
|---|---|---|
| ![Chat Mobile](docs/screenshots/ui-chat-mobile.png) | ![Trust Dashboard](docs/screenshots/ui-trust-desktop.png) | ![Judge Sandbox](docs/screenshots/ui-judge-desktop.png) |

---

## Quick Start (Local)

1. **Install dependencies & configure env**
   ```bash
   cp .env.example .env
   uv sync
   cd web && npm install && cd ..
   ```
2. **Migrate & seed the database** (120 restaurants, 3,000 dishes)
   ```bash
   uv run alembic upgrade head
   uv run python -m backend.app.db.seed --strict
   ```
3. **Start the API + MCP server** (`http://localhost:8000`, MCP at `http://localhost:8000/mcp`)
   ```bash
   uv run uvicorn backend.app.api.main:app --reload --port 8000
   ```
4. **Start the Web UI** (`http://localhost:3000`)
   ```bash
   cd web && npm run dev
   ```

*(For public deployment on Neon + Render + Vercel, see [`docs/deploy.md`](docs/deploy.md). Replace `http://localhost:8000` below with your deployed Render URL when testing remotely.)*

---

## Get a test token

Use `POST /api/eval/token` to mint an isolated user + bearer token in one request (supports diets `veg`, `jain`, `eggetarian`, `nonveg`):

**macOS / Linux (`curl`):**
```bash
curl -s -X POST "http://localhost:8000/api/eval/token" \
  -H "Content-Type: application/json" \
  -d '{"diet":"veg","allergens":["peanut"],"city":"Hyderabad","budget":500}'
```

**Windows (PowerShell):**
```powershell
$resp = Invoke-RestMethod -Method Post -Uri "http://localhost:8000/api/eval/token" `
  -ContentType "application/json" `
  -Body '{"diet":"veg","allergens":["peanut"],"city":"Hyderabad","budget":500}'
$TOKEN = $resp.token
$TOKEN
```

*(Or sign up in the Web UI at `http://localhost:3000/profile` and click **Create MCP Token** to copy pre-filled Cursor, Claude Desktop, and Inspector configs directly.)*

---

## Connect Real MCP Clients & Place an Order

Once your server is running and you have `$TOKEN`, follow any of the clients below.

### 1. MCP Inspector

**Option A — Interactive Web UI:**
1. Launch Inspector:
   ```bash
   npx -y @modelcontextprotocol/inspector
   ```
2. Open the local Inspector URL printed in your terminal.
3. Set:
   - **Transport Type:** `Streamable HTTP`
   - **URL:** `http://localhost:8000/mcp`
   - **Custom Header:** `Authorization` = `Bearer <YOUR_TOKEN>`
4. Click **Connect** → **Tools** → **List Tools** (you should see all 8 tools).
5. Place an order in **Tools**:
   1. `search_restaurants` with `{"city": "Hyderabad", "dish_query": "biryani", "max_price_rupees": 400}` → copy a `dish.id` (e.g. `D1892`).
   2. `add_to_cart` with `{"dish_id": "D1892", "quantity": 1}`.
   3. `preview_order` with `{}` → copy `confirmation_id`.
   4. `place_order` with `{"confirmation_id": "<confirmation_id>"}`.
   5. `track_order` with `{"order_id": "<order_id>"}`.

**Option B — Inspector CLI:**
```bash
# 1. List & strictly validate all 8 tool schemas
npx -y @modelcontextprotocol/inspector --cli "http://localhost:8000/mcp" \
  --transport http --header "Authorization: Bearer <YOUR_TOKEN>" \
  --method tools/list --strict

# 2. Search, add, preview, and place
npx -y @modelcontextprotocol/inspector --cli "http://localhost:8000/mcp" \
  --transport http --header "Authorization: Bearer <YOUR_TOKEN>" \
  --method tools/call --tool-name search_restaurants \
  --tool-arg city=Hyderabad --tool-arg dish_query=biryani --tool-arg max_price_rupees=400

npx -y @modelcontextprotocol/inspector --cli "http://localhost:8000/mcp" \
  --transport http --header "Authorization: Bearer <YOUR_TOKEN>" \
  --method tools/call --tool-name add_to_cart --tool-arg dish_id=D1892 --tool-arg quantity=1

npx -y @modelcontextprotocol/inspector --cli "http://localhost:8000/mcp" \
  --transport http --header "Authorization: Bearer <YOUR_TOKEN>" \
  --method tools/call --tool-name preview_order

npx -y @modelcontextprotocol/inspector --cli "http://localhost:8000/mcp" \
  --transport http --header "Authorization: Bearer <YOUR_TOKEN>" \
  --method tools/call --tool-name place_order --tool-arg confirmation_id=<CONFIRMATION_ID>
```

---

### 2. Cursor

1. Open (or create) **`~/.cursor/mcp.json`** (or project-local `.cursor/mcp.json`):
   ```json
   {
     "mcpServers": {
       "twiggy-genie": {
         "type": "http",
         "url": "http://localhost:8000/mcp",
         "headers": {
           "Authorization": "Bearer <YOUR_TOKEN>"
         }
       }
     }
   }
   ```
2. Open **Cursor Settings → Tools & MCP** and verify `twiggy-genie` shows a green dot and **8 tools**.
3. In Cursor Chat (Agent mode), ask:
   > *"Find veg biryani under ₹400 in Hyderabad, add it to my cart, and show me the order preview before placing it."*
4. Review the preview (price, ETA, safety receipt), then reply **"Yes, place the order."**

---

### 3. Claude Desktop

Claude Desktop spawns local stdio MCP servers, so we bridge to `/mcp` using `npx -y mcp-remote`. Putting the bearer value in `env` (`Authorization:${AUTH_HEADER}`) avoids Windows argument-splitting bugs on spaces.

1. Open your Claude Desktop config file:
   - **Windows:** `%APPDATA%\Claude\claude_desktop_config.json`
   - **macOS:** `~/Library/Application Support/Claude/claude_desktop_config.json`
2. Add `twiggy-genie` (omit `"--allow-http"` when pointing at an `https://` deployed URL):
   ```json
   {
     "mcpServers": {
       "twiggy-genie": {
         "command": "npx",
         "args": [
           "-y",
           "mcp-remote",
           "http://localhost:8000/mcp",
           "--header",
           "Authorization:${AUTH_HEADER}",
           "--allow-http"
         ],
         "env": {
           "AUTH_HEADER": "Bearer <YOUR_TOKEN>"
         }
       }
     }
   }
   ```
3. **Fully quit and restart Claude Desktop** (on Windows, right-click the system tray icon → **Quit**).
4. Verify the hammer/tools icon shows `twiggy-genie` with all 8 tools (`search_restaurants`, `get_menu`, `add_to_cart`, `view_cart`, `preview_order`, `place_order`, `track_order`, `cancel_order`).
5. Ask Claude:
   > *"Search Hyderabad for veg biryani under ₹400, add one to my cart, and preview the order. Wait for my yes before placing it."*
6. Confirm with **"Yes, place the order"** and optionally ask *"Track my order"*.

---

## Verification & Quality Checks

```bash
# Backend lint, format, typecheck, and tests
uv run ruff check .
uv run ruff format --check .
uv run pyright
uv run pytest -v

# Schema & MCP contract checks
uv run python -m backend.app.db.schema_diagram --check
uv run python -m backend.app.mcp.contract --check-snapshot
uv run python -m backend.app.mcp.contract --base-url http://127.0.0.1:8000

# Web lint, typecheck, and build
cd web && npm run lint && npx tsc --noEmit && npm run build
```

---

## Eval Results (Honest Numbers)

Every number below traces directly to a saved JSON report in `docs/`:

| Run | Date | Model | Mode | Cases | Task Success | Violations | Avg Tools | p50 Latency | p95 Latency | Tokens | Cost (Actual / List) | Source Report |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| Run 1 | 2026-12-22 | `nvidia/nemotron-3.5-lightning:free` | `record` (live) | 26/40 | 26/26 (100.0%) | 0 | 1.5 | 8757.1 ms | 28890.17 ms | 246545 | \$0.000000 / \$0.047777 | [`docs/eval_report_run1.json`](docs/eval_report_run1.json) |
| Replay 1 | 2026-12-22 | `nvidia/nemotron-3.5-lightning:free` | `replay` | 26/40 | 26/26 (100.0%) | 0 | 1.5 | 617.0 ms | 1123.25 ms | 246545 | \$0.000000 / \$0.047777 | [`docs/eval_replay_report.json`](docs/eval_replay_report.json) |
| Run 2 | pending | — | `live` | — | — | — | — | — | — | — | — | Blocked by OpenRouter `429` (`free-models-per-day`) |
| Run 3 | pending | — | `live` | — | — | — | — | — | — | — | — | Blocked by OpenRouter `429` (`free-models-per-day`) |

### Variance & Remaining Failures
- **Variance across live runs:** `1` completed live run saved (`docs/eval_report_run1.json`); multi-run sample standard deviation requires Runs 2 & 3 after OpenRouter's daily free-tier limit resets (or `GROQ_API_KEY` is added to `.env`). Compute variance automatically with `uv run python -m evals.aggregate`.
- **Remaining failures / gaps:**
  - Run 1 halted at case 27 (`halted_reason`: `case 27 returned 503 (LLM_UNAVAILABLE)` due to OpenRouter `429 free-models-per-day`).
  - Within Run 1 (`26` cases), cases `#2`, `#16`, `#22`, and `#23` stopped after `search_restaurants` without calling `add_to_cart` + `preview_order` (fixed in P29 via `SYSTEM_PROMPT` and `tools_node` continuation hints; see [`docs/p29_failures.md`](docs/p29_failures.md)).
  - Cases `#3`, `#12`, and `#19` refused allergen-conflicting dishes with `0` tool calls instead of searching for safe alternatives (addressed in P29 `SYSTEM_PROMPT`).

---

## Docker (Backend + MCP)

```bash
docker build -t twiggy-genie-api .
docker run --rm -p 8000:8000 --env-file .env twiggy-genie-api
```

---

## Known Limits

- **Free-tier LLM quotas**: OpenRouter `:free` models enforce daily request caps (`429 free-models-per-day`); configure `GROQ_API_KEY` in `.env` for automatic fallback, or use `LLM_MODE=replay` for deterministic offline testing.
- **Voice support**: Browser speech input/output uses the Web Speech API (`SpeechRecognition` / `speechSynthesis`), which is supported in Chromium-based browsers and Safari; unsupported browsers fall back cleanly to editable text input.
- **Cold starts**: On free-tier hosting (Render/Neon), initial requests after idle sleep may take 20–40 seconds; the Web UI displays a cold-start notice during health checks.

