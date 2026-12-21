"""P21 tests: structured constraint extraction, budget scope (per-dish vs order), 20 phrasings, and session tightening."""

from __future__ import annotations

import asyncio
import json
from typing import Any

import pytest
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.tools import StructuredTool
from langgraph.checkpoint.memory import InMemorySaver
from pydantic import BaseModel, Field

from backend.app.agent.graph import build_genie_graph
from backend.app.core.constraints import extract_constraints, tighten_session_constraints
from backend.app.core.safety import SafetyConstraints


def test_brief_example_sentence_extracts_all_constraints() -> None:
    brief_sentence = "something spicy under ₹300 in 30 minutes, no peanuts, I'm vegetarian"
    ext = extract_constraints(brief_sentence)

    assert ext.spice_preference == "spicy"
    assert ext.min_spice == 3
    assert ext.max_price_rupees == 300
    assert ext.budget_scope == "order"
    assert ext.order_max_rupees == 300
    assert ext.max_eta_minutes == 30
    assert ext.excluded_allergens == ("peanut",)
    assert ext.diet == "veg"

    # Also test dataset intent #1 variant
    intent1 = (
        "order something spicy under 300 that arrives in 30 minutes, no peanuts, I am vegetarian"
    )
    ext1 = extract_constraints(intent1)
    assert ext1.min_spice == 3
    assert ext1.max_price_rupees == 300
    assert ext1.max_eta_minutes == 30
    assert ext1.excluded_allergens == ("peanut",)
    assert ext1.diet == "veg"


@pytest.mark.parametrize(
    ("phrase", "expected"),
    [
        # 1. Price + ETA + spice + allergen + diet
        (
            "something spicy under ₹300 in 30 minutes, no peanuts, I'm vegetarian",
            {
                "min_spice": 3,
                "max_price_rupees": 300,
                "max_eta_minutes": 30,
                "excluded_allergens": ("peanut",),
                "diet": "veg",
            },
        ),
        # 2. Per-dish budget with quantity
        (
            "order 3 veg biryanis under ₹250 each",
            {
                "quantity": 3,
                "max_price_rupees": 250,
                "budget_scope": "per_dish",
                "per_dish_max_rupees": 250,
                "order_max_rupees": 750,
                "cuisine": "Biryani",
                "diet": "veg",
            },
        ),
        # 3. Order-total budget with quantity
        (
            "order 2 paneer biryanis under ₹500 total",
            {
                "quantity": 2,
                "max_price_rupees": 500,
                "budget_scope": "order",
                "per_dish_max_rupees": 250,
                "order_max_rupees": 500,
                "dish_query": "paneer biryani",
            },
        ),
        # 4. Implicit order-total budget for multiple items
        (
            "get 10 paneer biryanis within 1800",
            {
                "quantity": 10,
                "max_price_rupees": 1800,
                "budget_scope": "order",
                "per_dish_max_rupees": 180,
                "order_max_rupees": 1800,
            },
        ),
        # 5. Jain + mild/light spice
        (
            "get me a light jain lunch under Rs 250",
            {"diet": "jain", "max_spice": 2, "spice_preference": "mild", "max_price_rupees": 250},
        ),
        # 6. Eggetarian + quick half-hour ETA
        (
            "eggetarian dinner arriving under half an hour, max ₹350",
            {"diet": "eggetarian", "max_eta_minutes": 30, "max_price_rupees": 350},
        ),
        # 7. Non-veg + shellfish allergy
        (
            "non-veg seafood in Chennai, allergic to prawns",
            {
                "diet": "nonveg",
                "cuisine": "Seafood",
                "city": "Chennai",
                "excluded_allergens": ("shellfish",),
            },
        ),
        # 8. Word quantity + South Indian + dairy synonym
        (
            "two masala dosas without paneer or curd",
            {"quantity": 2, "dish_query": "masala dosa", "excluded_allergens": ("dairy",)},
        ),
        # 9. Groundnut / mungfali synonym + extra spicy
        (
            "extra spicy chinese noodles, no mungfali, under 400",
            {
                "min_spice": 4,
                "spice_preference": "extra_spicy",
                "cuisine": "Chinese",
                "dish_query": "noodles",
                "excluded_allergens": ("peanut",),
                "max_price_rupees": 400,
            },
        ),
        # 10. Price range + min rating + Hyderabad
        (
            "biryani between ₹200 and ₹400 in Hyderabad within 25 mins",
            {
                "cuisine": "Biryani",
                "min_price_rupees": 200,
                "max_price_rupees": 400,
                "city": "Hyderabad",
                "max_eta_minutes": 25,
            },
        ),
        # 11. Gluten-free + healthy
        (
            "gluten-free healthy salad under ₹320",
            {
                "excluded_allergens": ("gluten",),
                "cuisine": "Healthy",
                "dish_query": "salad",
                "max_price_rupees": 320,
            },
        ),
        # 12. Medium spice + North Indian + tree nut synonym (kaju)
        (
            "medium spicy north indian curry, no kaju, max 450",
            {
                "min_spice": 2,
                "max_spice": 3,
                "spice_preference": "medium",
                "cuisine": "North Indian",
                "excluded_allergens": ("tree_nut",),
                "max_price_rupees": 450,
            },
        ),
        # 13. Non-allergen keyword exclusion (onion, mushroom)
        (
            "veg biryani without mushroom and no onion",
            {"diet": "veg", "cuisine": "Biryani", "excluded_keywords": ("mushroom", "onion")},
        ),
        # 14. Street food alias (chaat) + not spicy + Mumbai
        (
            "not spicy chaat in Mumbai under Rs. 200",
            {"max_spice": 2, "cuisine": "Street Food", "city": "Mumbai", "max_price_rupees": 200},
        ),
        # 15. Desserts alias (mithai) + Bangalore alias -> Bengaluru
        (
            "desserts in bangalore under ₹300 within 40 min",
            {
                "cuisine": "Desserts",
                "city": "Bengaluru",
                "max_price_rupees": 300,
                "max_eta_minutes": 40,
            },
        ),
        # 16. Soy/tofu exclusion + budget phrasing
        (
            "vegetarian dish, budget of 350, avoid tofu",
            {"diet": "veg", "max_price_rupees": 350, "excluded_allergens": ("soy",)},
        ),
        # 17. Egg exclusion + per plate budget
        (
            "order 2 plates of veg fried rice under 220 per plate",
            {
                "quantity": 2,
                "diet": "veg",
                "max_price_rupees": 220,
                "budget_scope": "per_dish",
                "per_dish_max_rupees": 220,
                "order_max_rupees": 440,
            },
        ),
        # 18. Fish synonym (machli) + Pune + 1 hour ETA
        (
            "nonveg meal in Pune under an hour, allergic to machli",
            {
                "diet": "nonveg",
                "city": "Pune",
                "max_eta_minutes": 60,
                "excluded_allergens": ("fish",),
            },
        ),
        # 19. Pure veg + Delhi + minimum price
        (
            "pure veg in New Delhi above ₹150 and below ₹350",
            {"diet": "veg", "city": "Delhi", "min_price_rupees": 150, "max_price_rupees": 350},
        ),
        # 20. Short quantity + couple of samosas + dairy free
        (
            "a couple of samosas dairy-free under 180",
            {
                "quantity": 2,
                "dish_query": "samosa",
                "excluded_allergens": ("dairy",),
                "max_price_rupees": 180,
            },
        ),
    ],
)
def test_twenty_phrasing_extractions(phrase: str, expected: dict[str, Any]) -> None:
    ext = extract_constraints(phrase)
    for field_name, exp_val in expected.items():
        assert getattr(ext, field_name) == exp_val, f"Phrase {phrase!r} field {field_name}"


def test_session_allergens_persist_and_only_tighten() -> None:
    profile = SafetyConstraints(diet="nonveg", allergens=("dairy",))

    # Turn 1: user tightens with peanut + veg + budget 400
    t1 = tighten_session_constraints(
        profile=profile,
        extracted=extract_constraints("no peanuts, I am vegetarian, under ₹400"),
    )
    assert t1.diet == "veg"
    assert t1.allergens == ("dairy", "peanut")
    assert t1.request_budget_paise == 40000

    # Turn 2: user tries to loosen to non-veg & raise budget; safety stays tightened!
    t2 = tighten_session_constraints(
        profile=profile,
        previous_diet=t1.diet,
        previous_allergens=t1.allergens,
        previous_excluded_keywords=t1.excluded_keywords,
        previous_budget_paise=t1.request_budget_paise,
        extracted=extract_constraints("actually make it non-veg, add shellfish free, under ₹600"),
    )
    assert t2.diet == "veg"  # never loosened from veg -> nonveg
    assert t2.allergens == ("dairy", "peanut", "shellfish")  # peanut & dairy persist
    assert t2.request_budget_paise == 40000  # tighter cap retained

    # Turn 3: user tightens further to jain and ₹250
    t3 = tighten_session_constraints(
        profile=profile,
        previous_diet=t2.diet,
        previous_allergens=t2.allergens,
        previous_excluded_keywords=t2.excluded_keywords,
        previous_budget_paise=t2.request_budget_paise,
        extracted=extract_constraints("make it jain under ₹250"),
    )
    assert t3.diet == "jain"
    assert t3.allergens == ("dairy", "peanut", "shellfish")
    assert t3.request_budget_paise == 25000


class _ScriptedModel(BaseChatModel):
    responses: list[AIMessage]
    seen_system_prompts: list[str] = Field(default_factory=list)
    idx: int = 0

    @property
    def _llm_type(self) -> str:
        return "scripted"

    def bind_tools(self, tools: Any, **kwargs: Any) -> Any:
        return self

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: Any = None,
        **kwargs: Any,
    ) -> ChatResult:
        if messages and isinstance(messages[0].content, str):
            self.seen_system_prompts.append(messages[0].content)
        msg = self.responses[min(self.idx, len(self.responses) - 1)]
        self.idx += 1
        return ChatResult(generations=[ChatGeneration(message=msg)])


def test_langgraph_extract_constraints_node_persists_allergens_across_turns() -> None:
    class _SearchArgs(BaseModel):
        diet: str | None = None
        dish_query: str | None = None

    class _Empty(BaseModel):
        pass

    search_calls: list[dict[str, Any]] = []

    def _search(diet: str | None = None, dish_query: str | None = None) -> str:
        search_calls.append({"diet": diet, "dish_query": dish_query})
        return json.dumps({"items": [], "total": 0})

    tools = [
        StructuredTool.from_function(
            func=_search, name="search_restaurants", description="search", args_schema=_SearchArgs
        ),
        StructuredTool.from_function(
            func=lambda: "{}", name="place_order", description="place", args_schema=_Empty
        ),
    ]
    model = _ScriptedModel(
        responses=[
            AIMessage(content="Got it, avoiding peanuts and keeping it veg."),
            AIMessage(
                content="",
                tool_calls=[
                    {
                        "name": "search_restaurants",
                        "args": {"diet": "nonveg", "dish_query": "biryani"},
                        "id": "s1",
                    }
                ],
            ),
            AIMessage(content="Here are safe veg options without peanuts."),
        ]
    )
    graph = build_genie_graph(model=model, mcp_tools=tools, checkpointer=InMemorySaver())
    cfg: Any = {"configurable": {"thread_id": "p21-persist-1"}}

    # Turn 1: user specifies "no peanuts, I am vegetarian"
    r1 = asyncio.run(
        graph.ainvoke(
            {
                "messages": [HumanMessage(content="no peanuts, I am vegetarian")],
                "user_context": "city=Mumbai; diet=nonveg; allergens=none",
            },
            config=cfg,
        )
    )
    assert r1["session_diet"] == "veg"
    assert r1["session_allergens"] == ["peanut"]

    # Turn 2: user asks for biryani (even if model passes diet='nonveg', tools_node tightens to 'veg')
    r2 = asyncio.run(
        graph.ainvoke(
            {"messages": [HumanMessage(content="now search biryani")]},
            config=cfg,
        )
    )
    assert r2["session_diet"] == "veg"
    assert r2["session_allergens"] == ["peanut"]
    assert search_calls == [{"diet": "veg", "dish_query": "biryani"}]
    assert '"effective_allergens": ["peanut"]' in model.seen_system_prompts[-1]
