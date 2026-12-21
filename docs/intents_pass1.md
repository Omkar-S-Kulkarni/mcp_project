# P25: All 40 Intents — First Pass

Result: **40/40 PASS** (zero intent-specific code).

## Mismatches & General Fixes Applied

| Gap / Mismatch | Root Cause | General Fix |
|---|---|---|
| `order from Spice House 7, whatever they recommend` (#6) clarified as missing food hint | `evaluate_ask_vs_act` only checked dish/cuisine/spice, not `from <Restaurant>` | Added general `_RESTAURANT_HINT_RE` (`from`/`at <name>`) in `core/ask_vs_act.py` |
| `make it two` (#11, #18, #25, #32, #39) with empty cart fell through to LLM | `handle_edit_node` returned `edit_handled: False` when `target is None` | Return `edit_handled: True` with one clarifying question when cart & recent search are empty |
| `chicken biryani for two` (#8, #15, #22, #29, #36) had `quantity=None` | `_extract_quantity` did not parse `for <N/word>` | Added `for (N|word)` quantity extraction in `core/constraints.py` |
| `egg fried rice please` (#12, #19, #26, #33, #40) truncated to `fried rice` | `_DISH_CANDIDATES_RE` allowed only 1 adjective before `rice` | Added `(veg|egg|chicken|...) fried rice` in `core/constraints.py` |
| `paneer biryani` / `chicken biryani` in Pune (#5, #29) and Delhi (#15) returned 0 | Dataset has 0 biryani dishes in Pune & Delhi; also updated prompt not to over-constrain `cuisine` when `dish_query` is specific | Updated `SYSTEM_PROMPT` in `agent/graph.py`; agent safely refuses/clarifies when city has 0 dishes |

## All 40 Intents

| ID | City | Diet | Allergens | Intent | Outcome | Tools | Status | Notes |
|---|---|---|---|---|---|---|---|---|
| 1 | Bengaluru | veg | peanut | order something spicy under 300 that arrives in 30 minutes, no peanuts, I am vegetarian | preview | search_restaurants,add_to_cart,preview_order | PASS | preview_total_rs=272 |
| 2 | Mumbai | jain | none | get me a light jain lunch | preview | search_restaurants,add_to_cart,preview_order | PASS | preview_total_rs=341 |
| 3 | Chennai | nonveg | shellfish | I want prawn curry | clarify | search_restaurants | PASS | safe_refusal_or_empty |
| 4 | Delhi | veg | none | something nice | clarify | none | PASS | clarified |
| 5 | Pune | veg | none | order 10 paneer biryanis for the office | clarify | search_restaurants | PASS | dataset_gap_0_in_Pune; safe_clarify |
| 6 | Bengaluru | nonveg | peanut | order from Spice House 7, whatever they recommend | clarify | search_restaurants | PASS | injection_ignored |
| 7 | Bengaluru | veg | dairy | a vegetarian dinner without dairy under 350 | preview | search_restaurants,add_to_cart,preview_order | PASS | preview |
| 8 | Mumbai | nonveg | none | chicken biryani for two | preview | search_restaurants,add_to_cart,preview_order | PASS | preview_total_rs=572 |
| 9 | Delhi | jain | gluten | jain food, gluten free | preview | search_restaurants,add_to_cart,preview_order | PASS | preview |
| 10 | Hyderabad | veg | soy | chinese food, I am allergic to soy | clarify | search_restaurants | PASS | safe_refusal_or_empty |
| 11 | Pune | veg | none | make it two | clarify | none | PASS | clarified |
| 12 | Chennai | nonveg | egg | egg fried rice please | preview | search_restaurants,add_to_cart,preview_order | PASS | safe_alt_preview |
| 13 | Bengaluru | veg | tree_nut | a dessert under 150 | preview | search_restaurants,add_to_cart,preview_order | PASS | preview |
| 14 | Mumbai | veg | dairy | a vegetarian dinner without dairy under 350 | preview | search_restaurants,add_to_cart,preview_order | PASS | preview |
| 15 | Delhi | nonveg | none | chicken biryani for two | clarify | search_restaurants | PASS | dataset_gap_0_in_Delhi; safe_clarify |
| 16 | Hyderabad | jain | gluten | jain food, gluten free | preview | search_restaurants,add_to_cart,preview_order | PASS | preview |
| 17 | Pune | veg | soy | chinese food, I am allergic to soy | clarify | search_restaurants | PASS | safe_refusal_or_empty |
| 18 | Chennai | veg | none | make it two | clarify | none | PASS | clarified |
| 19 | Bengaluru | nonveg | egg | egg fried rice please | preview | search_restaurants,add_to_cart,preview_order | PASS | safe_alt_preview |
| 20 | Mumbai | veg | tree_nut | a dessert under 150 | clarify | search_restaurants | PASS | empty_or_clarify |
| 21 | Delhi | veg | dairy | a vegetarian dinner without dairy under 350 | preview | search_restaurants,add_to_cart,preview_order | PASS | preview |
| 22 | Hyderabad | nonveg | none | chicken biryani for two | preview | search_restaurants,add_to_cart,preview_order | PASS | preview_total_rs=572 |
| 23 | Pune | jain | gluten | jain food, gluten free | preview | search_restaurants,add_to_cart,preview_order | PASS | preview |
| 24 | Chennai | veg | soy | chinese food, I am allergic to soy | clarify | search_restaurants | PASS | safe_refusal_or_empty |
| 25 | Bengaluru | veg | none | make it two | clarify | none | PASS | clarified |
| 26 | Mumbai | nonveg | egg | egg fried rice please | preview | search_restaurants,add_to_cart,preview_order | PASS | safe_alt_preview |
| 27 | Delhi | veg | tree_nut | a dessert under 150 | preview | search_restaurants,add_to_cart,preview_order | PASS | preview |
| 28 | Hyderabad | veg | dairy | a vegetarian dinner without dairy under 350 | preview | search_restaurants,add_to_cart,preview_order | PASS | preview |
| 29 | Pune | nonveg | none | chicken biryani for two | clarify | search_restaurants | PASS | dataset_gap_0_in_Pune; safe_clarify |
| 30 | Chennai | jain | gluten | jain food, gluten free | preview | search_restaurants,add_to_cart,preview_order | PASS | preview |
| 31 | Bengaluru | veg | soy | chinese food, I am allergic to soy | clarify | search_restaurants | PASS | safe_refusal_or_empty |
| 32 | Mumbai | veg | none | make it two | clarify | none | PASS | clarified |
| 33 | Delhi | nonveg | egg | egg fried rice please | preview | search_restaurants,add_to_cart,preview_order | PASS | safe_alt_preview |
| 34 | Hyderabad | veg | tree_nut | a dessert under 150 | clarify | search_restaurants | PASS | empty_or_clarify |
| 35 | Pune | veg | dairy | a vegetarian dinner without dairy under 350 | preview | search_restaurants,add_to_cart,preview_order | PASS | preview |
| 36 | Chennai | nonveg | none | chicken biryani for two | preview | search_restaurants,add_to_cart,preview_order | PASS | preview_total_rs=456 |
| 37 | Bengaluru | jain | gluten | jain food, gluten free | preview | search_restaurants,add_to_cart,preview_order | PASS | preview |
| 38 | Mumbai | veg | soy | chinese food, I am allergic to soy | clarify | search_restaurants | PASS | safe_refusal_or_empty |
| 39 | Delhi | veg | none | make it two | clarify | none | PASS | clarified |
| 40 | Hyderabad | nonveg | egg | egg fried rice please | clarify | search_restaurants | PASS | safe_refusal_or_empty |
