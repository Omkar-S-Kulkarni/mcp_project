# Deployment Guide (Free Tier — Checked December 2026)

Architecture: **Vercel (Next.js UI)** → **Render (FastAPI + FastMCP `/mcp`)** → **Neon (PostgreSQL)**.

## Current Free Hosting Limits

| Provider | Free Tier Limits | Important Caveats |
|---|---|---|
| **Neon Postgres** | 1 GB storage/project, 100 CU-hours/mo, autoscales up to 2 CU, 5 GB egress/mo, up to 10 branches | Scales to zero after **5 min** inactivity (fast wake-up ~1–2 s). |
| **Render Web Service** | 750 free instance hrs/mo, 512 MB RAM, shared fractional CPU, outbound SMTP blocked | Spins down after **15 min** idle; cold start takes **~30–60 s**. Filesystem is **ephemeral** (never use SQLite in production). |
| **Vercel Hobby** | 100 GB bandwidth/mo, 1M CDN & function requests/mo, 4 CPU-hrs/mo, 300 s max function duration, 5,000 image optimizations/mo | **Non-commercial use only**; hard caps pause project until reset. |

## Environment Variables

Set these in Render (API + `/mcp`) and Vercel (`web/`). Never commit real values.

### Render (`twiggy-genie-api`)
| Name | Required | Notes |
|---|---|---|
| `DATABASE_URL` | yes | Neon Postgres URL (`postgresql+psycopg://...` or `postgresql://...`; app normalizes to `+psycopg`) |
| `TOKEN_PEPPER` | yes | Auto-generated secret used in HMAC-SHA256 token hashing |
| `CORS_ORIGINS` | yes | Comma-separated exact allowed web origins, e.g. `https://<app>.vercel.app,http://localhost:3000` |
| `CORS_ORIGIN_REGEX` | optional | Regex for preview deployments, e.g. `^https://.*\.vercel\.app$` |
| `OPENROUTER_API_KEY` | for `/chat` | Primary LLM provider key |
| `OPENROUTER_MODEL` | for `/chat` | Free tool-calling model id from OpenRouter |
| `OPENROUTER_BASE_URL` | optional | Defaults to `https://openrouter.ai/api/v1` |
| `GROQ_API_KEY` | optional | Fallback LLM provider key |
| `GROQ_MODEL` | optional | Fallback model id |
| `GROQ_BASE_URL` | optional | Defaults to `https://api.groq.com/openai/v1` |
| `MCP_SERVER_URL` | optional | Leave blank on Render — defaults to `http://127.0.0.1:${PORT}/mcp` |
| `TIMEZONE` | optional | Defaults to `Asia/Kolkata` |
| `DEFAULT_MINUTES_PER_KM` | optional | Defaults to `4.0` |
| `DELIVERY_FEE_PAISE` | optional | Defaults to `0` |
| `HIGH_VALUE_THRESHOLD_PAISE` | optional | Defaults to `200000` (₹2,000) |
| `CONFIRMATION_TTL_SECONDS` | optional | Defaults to `300` (5 min) |
| `ORDER_STAGE_SECONDS` | optional | Defaults to `0,15,45,90,150` |
| `EVAL_TOKEN_RATE_LIMIT` | optional | Defaults to `120` requests per window |
| `EVAL_TOKEN_RATE_WINDOW_SECONDS` | optional | Defaults to `60` seconds |

### Vercel (`web/`)
| Name | Required | Notes |
|---|---|---|
| `NEXT_PUBLIC_API_URL` | yes | Public Render URL, e.g. `https://twiggy-genie-api.onrender.com` (no trailing slash) |

## Step-by-Step Deployment

1. **Create a public GitHub repo** and push `main` (`git remote add origin ... && git push -u origin main`).
2. **Create Neon Postgres**:
   - Sign up at https://neon.tech → create a project (Free plan) → copy the connection string (with `sslmode=require`).
3. **Deploy API + `/mcp` on Render**:
   - Sign up at https://render.com → **New → Blueprint** → select your GitHub repo (`render.yaml` is detected automatically).
   - Fill in `DATABASE_URL`, `OPENROUTER_API_KEY`, `OPENROUTER_MODEL`, and `CORS_ORIGINS` (update `CORS_ORIGINS` with your Vercel URL once step 4 finishes).
   - On every deploy/start, `scripts/start.sh` automatically runs:
     1. `alembic upgrade head`
     2. `python -m backend.app.db.seed --strict` (idempotent; 120 restaurants, 3,000 dishes)
     3. `uvicorn backend.app.api.main:app --host 0.0.0.0 --port $PORT`
   - Wait for `GET https://<render-url>/health` to return `{"status":"ok","database":"ok"}`.
4. **Deploy Next.js UI on Vercel**:
   - Sign up at https://vercel.com → **Add New → Project** → import your GitHub repo.
   - Set **Root Directory** to `web`.
   - Set `NEXT_PUBLIC_API_URL=https://<render-url>`.
   - Deploy, then copy the live Vercel URL into Render's `CORS_ORIGINS`.
5. **Verify public URL & public `/mcp`**:
   - `curl https://<render-url>/health` → `{"status":"ok","database":"ok"}`
   - `POST https://<render-url>/api/eval/token` → get a bearer token
   - Connect MCP Inspector (`npx @modelcontextprotocol/inspector`) to `https://<render-url>/mcp` with header `Authorization: Bearer <token>` and call all 8 tools.
   - Place a test order from `https://<vercel-url>/chat` and note the cold-start banner if Render was asleep.

## Notes
- The current LangGraph checkpointer uses `InMemorySaver`; if Render sleeps between chat messages, paused chat threads reset until a Postgres checkpointer is wired in. Order state and lifecycle events are persisted in Postgres and survive sleeps.
