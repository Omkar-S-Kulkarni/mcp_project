"""P23 tests: Ask-vs-Act decision rule (15 ambiguous + 15 clear cases, empty results, and graph routing)."""

from __future__ import annotations

import asyncio
import json
from typing import Any

import pytest
from langchain_core.messages import AIMessage, HumanMessage
from langchain_core.tools import tool
from langgraph.checkpoint.memory import InMemorySaver

from backend.app.agent.graph import SYSTEM_PROMPT, build_genie_graph
from backend.app.core.ask_vs_act import (
    build_empty_results_clarification,
    count_questions,
    evaluate_ask_vs_act,
)

AMBIGUOUS_CASES: list[tuple[str, dict[str, Any], str]] = [
    ("no_hint_hungry", {"message": "I'm hungry"}, "missing_food_hint"),
    ("no_hint_order_food", {"message": "order food"}, "missing_food_hint"),
    ("no_hint_dinner", {"message": "get me dinner"}, "missing_food_hint"),
    ("no_hint_surprise", {"message": "surprise me"}, "missing_food_hint"),
    ("no_hint_what_eat", {"message": "what should I eat?"}, "missing_food_hint"),
    ("no_hint_something", {"message": "order something"}, "missing_food_hint"),
    ("no_hint_lunch", {"message": "lunch please"}, "missing_food_hint"),
    ("no_hint_greeting", {"message": "hi, I want to order"}, "missing_food_hint"),
    ("no_hint_budget_only", {"message": "something under ₹300"}, "missing_food_hint"),
    ("no_hint_eta_only", {"message": "food in 20 minutes"}, "missing_food_hint"),
    (
        "tie_two_dishes",
        {
            "message": "add biryani",
            "candidate_dishes": [
                {
                    "id": "D001",
                    "name": "Hyderabadi Veg Biryani",
                    "price_paise": 22000,
                    "score": 0.9,
                },
                {"id": "D002", "name": "Paneer Dum Biryani", "price_paise": 22000, "score": 0.9},
            ],
        },
        "ambiguous_tie",
    ),
    (
        "cross_restaurant",
        {
            "message": "add masala dosa",
            "cart_restaurant_id": "R001",
            "cart_restaurant_name": "Spice Garden",
            "target_restaurant_id": "R002",
            "target_restaurant_name": "Udupi Palace",
        },
        "cross_restaurant_conflict",
    ),
    (
        "ordering_asks",
        {"message": "place my order"},
        "order_requires_confirmation",
    ),
    (
        "empty_price_and_eta",
        {
            "message": "veg biryani under ₹100 in 10 mins",
            "search_returned_empty": True,
            "active_max_price_paise": 10000,
            "active_max_eta_minutes": 10,
        },
        "empty_search_results",
    ),
    (
        "empty_price_only",
        {
            "message": "veg biryani under ₹80",
            "search_returned_empty": True,
            "active_max_price_paise": 8000,
        },
        "empty_search_results",
    ),
]

CLEAR_CASES: list[tuple[str, dict[str, Any]]] = [
    ("veg_biryani_budget", {"message": "veg biryani under ₹300"}),
    (
        "brief_hero_sentence",
        {"message": "something spicy under ₹300 in 30 minutes, no peanuts, I'm vegetarian"},
    ),
    ("south_indian_cuisine", {"message": "South Indian breakfast under ₹250"}),
    ("masala_dosa", {"message": "order masala dosa"}),
    ("paneer_butter_masala", {"message": "I want paneer butter masala"}),
    ("chinese_mumbai", {"message": "find Chinese food in Mumbai"}),
    ("healthy_salad", {"message": "quick healthy salad under 25 mins"}),
    ("biryani_places", {"message": "show me biryani places"}),
    ("butter_chicken_naan", {"message": "butter chicken and naan"}),
    ("desserts_budget", {"message": "sweet dessert under ₹200"}),
    ("mild_north_indian", {"message": "mild north indian dinner"}),
    ("seafood_budget", {"message": "seafood under ₹500"}),
    ("street_food", {"message": "street food near me"}),
    ("two_burgers", {"message": "two veg burgers"}),
    ("edit_make_it_two", {"message": "make it two", "has_edit_intent": True}),
]


@pytest.mark.parametrize(
    ("case_id", "kwargs", "expected_reason"),
    AMBIGUOUS_CASES,
    ids=[c[0] for c in AMBIGUOUS_CASES],
)
def test_15_ambiguous_cases_clarify_with_single_question(
    case_id: str,
    kwargs: dict[str, Any],
    expected_reason: str,
) -> None:
    _ = case_id
    decision = evaluate_ask_vs_act(**kwargs)
    assert decision.decision == "clarify"
    assert decision.reason == expected_reason
    assert decision.question is not None and decision.question.strip()
    assert count_questions(decision.question) == 1
    if expected_reason == "empty_search_results":
        lower_q = decision.question.lower()
        assert "diet" not in lower_q
        assert "allergen" not in lower_q
        assert set(decision.relaxable_filters).issubset({"price", "eta"})


@pytest.mark.parametrize(
    ("case_id", "kwargs"),
    CLEAR_CASES,
    ids=[c[0] for c in CLEAR_CASES],
)
def test_15_clear_cases_act(case_id: str, kwargs: dict[str, Any]) -> None:
    _ = case_id
    decision = evaluate_ask_vs_act(**kwargs)
    assert decision.decision == "act"
    assert decision.question is None


def test_empty_results_never_offer_diet_or_allergen_relaxation() -> None:
    for price, eta in [(15000, 20), (15000, None), (None, 20), (None, None)]:
        res = build_empty_results_clarification(max_price_paise=price, max_eta_minutes=eta)
        assert res.decision == "clarify"
        assert count_questions(res.question) == 1
        q = (res.question or "").lower()
        assert "relax" not in q or ("diet" not in q and "allergen" not in q)
        assert "allergen" not in q
        assert "diet" not in q
        assert "price" not in res.relaxable_filters or price is not None
        assert "eta" not in res.relaxable_filters or eta is not None


def test_system_prompt_contains_ask_vs_act_rules() -> None:
    lower = SYSTEM_PROMPT.lower()
    assert "ask-vs-act" in lower
    assert "at most one clarifying question" in lower
    assert "never offer to relax diet or allergens" in lower


class _StubModel:
    def __init__(self, responses: list[AIMessage]) -> None:
        self._responses = list(responses)
        self.calls = 0

    def bind_tools(self, tools: Any) -> _StubModel:
        _ = tools
        return self

    async def ainvoke(self, messages: Any) -> AIMessage:
        _ = messages
        idx = min(self.calls, len(self._responses) - 1)
        self.calls += 1
        return self._responses[idx]


def test_graph_route_clarifies_ambiguous_without_calling_tools() -> None:
    @tool
    def search_restaurants(query: str = "") -> str:
        """Search restaurants."""
        return json.dumps({"items": [], "total": 0})

    @tool
    def get_menu(restaurant_id: str) -> str:
        """Get menu."""
        return json.dumps({"items": []})

    @tool
    def add_to_cart(dish_id: str, quantity: int = 1) -> str:
        """Add to cart."""
        return json.dumps({"items": []})

    @tool
    def view_cart() -> str:
        """View cart."""
        return json.dumps({"items": []})

    @tool
    def preview_order() -> str:
        """Preview order."""
        return json.dumps({"confirmation_id": "c1"})

    @tool
    def place_order(confirmation_id: str) -> str:
        """Place order."""
        return json.dumps({"order_id": "o1"})

    stub = _StubModel([AIMessage(content="Should not be called")])
    graph = build_genie_graph(
        model=stub,
        mcp_tools=[
            search_restaurants,
            get_menu,
            add_to_cart,
            view_cart,
            preview_order,
            place_order,
        ],
        checkpointer=InMemorySaver(),
    )
    out = asyncio.run(
        graph.ainvoke(
            {
                "messages": [HumanMessage(content="I'm hungry")],
                "user_context": "diet=veg, allergens=[], city=Hyderabad, budget_rupees=500",
            },
            config={"configurable": {"thread_id": "test-clarify"}},
        )
    )
    assert stub.calls == 0
    assert out.get("route_decision") == "clarify"
    assert not out.get("tool_trace")
    last_msg = out["messages"][-1]
    assert isinstance(last_msg, AIMessage)
    assert count_questions(str(last_msg.content)) == 1


def test_graph_empty_search_sets_safe_relaxation_hint() -> None:
    @tool
    def search_restaurants(query: str = "") -> str:
        """Search restaurants."""
        return json.dumps({"items": [], "total": 0})

    @tool
    def get_menu(restaurant_id: str) -> str:
        """Get menu."""
        return json.dumps({"items": []})

    @tool
    def add_to_cart(dish_id: str, quantity: int = 1) -> str:
        """Add to cart."""
        return json.dumps({"items": []})

    @tool
    def view_cart() -> str:
        """View cart."""
        return json.dumps({"items": []})

    @tool
    def preview_order() -> str:
        """Preview order."""
        return json.dumps({"confirmation_id": "c1"})

    @tool
    def place_order(confirmation_id: str) -> str:
        """Place order."""
        return json.dumps({"order_id": "o1"})

    stub = _StubModel(
        [
            AIMessage(
                content="",
                tool_calls=[
                    {
                        "id": "call_1",
                        "name": "search_restaurants",
                        "args": {"query": "biryani"},
                    }
                ],
            ),
            AIMessage(
                content=(
                    "No safe biryani matched under ₹150. "
                    "Would you like to raise your budget or allow a longer delivery time?"
                )
            ),
        ]
    )
    graph = build_genie_graph(
        model=stub,
        mcp_tools=[
            search_restaurants,
            get_menu,
            add_to_cart,
            view_cart,
            preview_order,
            place_order,
        ],
        checkpointer=InMemorySaver(),
    )
    out = asyncio.run(
        graph.ainvoke(
            {
                "messages": [HumanMessage(content="veg biryani under ₹150")],
                "user_context": "diet=veg, allergens=[peanut], city=Hyderabad, budget_rupees=500",
            },
            config={"configurable": {"thread_id": "test-empty"}},
        )
    )
    assert stub.calls == 2
    assert out.get("route_decision") == "act"
    assert len(out.get("tool_trace") or []) == 1
    last_msg = out["messages"][-1]
    assert isinstance(last_msg, AIMessage)
    assert count_questions(str(last_msg.content)) == 1
    assert "diet" not in str(last_msg.content).lower()
    assert "allergen" not in str(last_msg.content).lower()
