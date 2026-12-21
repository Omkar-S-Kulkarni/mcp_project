# Twiggy Genie

Food discovery and ordering platform built with **FastAPI**, **FastMCP** (`/mcp` Streamable HTTP), **LangGraph / LangChain**, **PostgreSQL / SQLite**, and **Next.js**.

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
