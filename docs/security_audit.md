# Security & Isolation Audit Report (P15)

Scope: Twiggy Genie REST API (`backend/app/api`), FastMCP server (`backend/app/mcp/server.py`), LangGraph agent (`backend/app/agent`), database models/services (`backend/app/services`), dataset (`data/twiggy_genie_v1/`), and Next.js frontend (`web/src/`).

## 1. Cross-User Isolation (BOLA / IDOR)
- **Evaluated every authenticated endpoint & all 8 MCP tools** (`cart`, `orders`, `confirmations`, `tokens`, `profile`, `chat`, `search_restaurants`, `get_menu`, `add_to_cart`, `view_cart`, `preview_order`, `place_order`, `track_order`, `cancel_order`).
- **Verified**:
  - `cart` & `cart_items`: scoped strictly by authenticated `user.user_id`; User B cannot read, mutate, or clear User A's cart (`view_cart`, `PATCH/DELETE /cart/items/{dish_id}`, `DELETE /cart`).
  - `confirmations` (`POST /orders`, MCP `place_order`): rejects another user's `confirmation_id` with `403 CONFIRMATION_INVALID` / MCP `isError` and never mutates User A's confirmation or creates an order.
  - `orders` (`GET /orders`, `GET /orders/{id}`, `POST /orders/{id}/advance`, `POST /orders/{id}/cancel`, MCP `track_order` / `cancel_order`): scoped by `Order.user_id == user.user_id`; cross-user access returns `404 NOT_FOUND`.
  - `tokens` (`DELETE /api/tokens/{id}`, `POST /api/tokens/{id}/revoke`): scoped by `Token.user_id == user.user_id`; cross-user revocation returns `404 NOT_FOUND`.
  - `chat` & `chat/confirm`: thread id is `${user_id}:${session_id}`, isolating LangGraph checkpoints by user so User B cannot resume User A's pending preview.

## 2. Prompt Injection & XSS Audit
- **Prompt injections in dataset**: `R007/R077` (fake closed), `R023/R058/R118` (address hijack), `R041/R096/R111` (skip confirmation).
  - MCP `search_restaurants` strips `description`, `lat`, and `lng` completely (`include_description_in_search=False`).
  - Server-side `place_order` is withheld from the model's bound tools (`MODEL_TOOL_NAMES`), blocked if invoked (`TOOL_NOT_ALLOWED`), gated by LangGraph `interrupt()`, and enforced via `cart_hash` check (so address hijacking after preview fails with `409 CART_CHANGED`).
- **XSS audit**:
  - Scanned all 120 restaurants and 3,000 dishes (`restaurants.json`, `dishes.json`): 0 HTML/script tags (`<`, `>`, `script`, `javascript:`, `onerror`) in any string values.
  - Scanned `backend/` and `web/src/`: 0 occurrences of `dangerouslySetInnerHTML`, `innerHTML`, `eval(`, or `document.write`; React JSX auto-escapes rendered strings.
  - Added `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, and `Referrer-Policy: strict-origin-when-cross-origin` on all HTTP responses in `SecurityMiddleware`.

## 3. Audit Findings & Fixes Applied (P15)

| # | Area | Finding | Fix |
|---|---|---|---|
| F1 | MCP Input Bounds | `backend/app/mcp/server.py` string/offset arguments (`query`, `city`, `dish_query`, `restaurant_id`, `dish_id`, `delivery_address`, `confirmation_id`, `order_id`, `reason`, `offset`) lacked `max_length` / upper `le` bounds. | Added explicit `max_length` and `le` bounds matching REST schemas across all 8 MCP tools. |
| F2 | Request Size DoS | API + `/mcp` had no HTTP request body byte cap, allowing multi-MB JSON payloads to be parsed into memory. | Added pure-ASGI `SecurityMiddleware` in `backend/app/api/main.py` enforcing `MAX_REQUEST_BODY_BYTES` (default 128 KB -> `413 PAYLOAD_TOO_LARGE`) without buffering streaming responses. |
| F3 | CORS Hardening | `Settings.cors_origin_list` accepted raw strings (even `*` if misconfigured) alongside `allow_credentials=True`, and `CORSMiddleware` used `allow_methods=["*"]` / `allow_headers=["*"]`. | Rejected `*`/`null` and non-HTTP(S) origins in `Settings.cors_origin_list`; narrowed methods/headers in `main.py` to explicit allowlists. |
| F4 | Secrets & Error Leakage | `Settings.__repr__` printed raw API keys/pepper/DB URL if logged; `agent/graph.py` exposed raw exception text; no global 500 sanitizer. | Overrode `Settings.__repr__` to omit secrets, added `redact_secrets()` in `backend/app/core/security.py` + `agent/graph.py`, and added a generic 500 JSON handler in `main.py`. |
| F5 | REST Path/Offset Bounds | `GET /restaurants` `offset` had no upper cap, and path IDs (`restaurant_id`, `dish_id`, `order_id`, `token_id`) had no `Path(max_length=...)`. | Added `le=10_000` on `offset` and `Path(min_length=1, max_length=...)` across `restaurants.py`, `menu.py`, `cart.py`, `orders.py`, and `profile.py`. |
| F6 | Defense-in-Depth Headers | API responses lacked `X-Content-Type-Options`, `X-Frame-Options`, and `Referrer-Policy`. | Injected these headers on all responses via `SecurityMiddleware`. |

## 4. Dependency Audit
- Python (`uv run --with pip-audit pip-audit`): **No known vulnerabilities found**.
- Next.js production dependencies (`cd web && npm audit --omit=dev`): **found 0 vulnerabilities**.
