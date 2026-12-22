# Twiggy Genie — 2-Minute Demo Script

Target duration: **2:00** (run locally at `http://localhost:3000` with API on `http://localhost:8000` or on the deployed URL).

---

### 0:00 – 0:20 | Setup & Safety Profile
- Open the web app (`/`) and click a **One-Click Demo Profile** (e.g., *Veg + Peanut Allergy, Hyderabad*).
- Point out the active safety badge (`veg`, `no peanut`) and note that **no dish containing peanuts or meat can ever be recommended, added, or ordered**, regardless of phrasing.

### 0:20 – 0:50 | Natural Language / Hinglish / Voice Search + Live Trace
- Type (or speak via the **Mic** button):
  > *"veg biryani under ₹300, peanut bilkul nahi"*
- Show **token streaming** and the collapsible **Tool Trace** (`search_restaurants` → `add_to_cart` → `preview_order`).
- Expand the **Safety Receipt** on the response: shows checks passed (diet, allergen synonyms, opening hours, budget) and any excluded dishes with reasons.

### 0:50 – 1:15 | Confirmation Gate & Preview Card
- Point out the **Preview Card** (items, server-computed total in ₹, delivery address, ETA breakdown) and the live **Cart Panel**.
- Demonstrate the safety gate:
  - Reply *"make it two"* (`"haan lekin do kar do"`): the agent **re-previews** instead of treating it as a `yes` (`confirmation_id` rotates).
  - Click **Confirm** (or say *"yes, place the order"*): unlocks `place_order` through the LangGraph `interrupt()` gate.

### 1:15 – 1:40 | Live Order Tracking & Group Order
- Watch the **SSE Live Order Tracker** progress through the 5 states (`placed → confirmed → preparing → out_for_delivery → delivered`), with **Dev Fast-Forward** to preview transitions live.
- Open **Group Order** (`/group`), create an invite link, and open it in a second browser/incognito window as a guest with a stricter diet (e.g., `jain`): guest adds an item under their own diet with no account, cannot see host details or place the order, and the host sees the per-person split.

### 1:40 – 2:00 | Real MCP Clients & Engineering Rigor
- Show the **Profile → MCP Tokens** page (create/copy-paste Cursor or Claude Desktop config).
- Mention the **MCP Inspector / Cursor** 8-tool contract (`search_restaurants` through `cancel_order`), `evals.redteam` (40+ adversarial attacks), and `evals.run` benchmark numbers in `README.md`.
