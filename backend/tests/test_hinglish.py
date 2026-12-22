"""Tests for P36: Hinglish orders, yes/no/edit gate, safety exclusions, and style-matched replies."""

from __future__ import annotations

from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from langchain_core.messages import AIMessage

from backend.app.agent.service import _build_response
from backend.app.core.confirmation_gate import classify_confirmation_reply
from backend.app.core.constraints import extract_constraints
from backend.app.core.conversation import detect_edit_intent
from backend.app.core.hinglish import is_hinglish
from backend.app.schemas.cart import CartOut


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("haan", "yes"),
        ("hanji", "yes"),
        ("theek hai karo", "yes"),
        ("nahi", "no"),
        ("rehne do", "no"),
        ("cancel kar do", "no"),
        ("haan lekin do kar do", "edit"),
        ("haan par address badal do Jubilee Hills", "edit"),
        ("theek hai lekin naan hata do", "edit"),
        ("bilkul par teekha kam kar do", "edit"),
    ],
)
def test_10_hinglish_confirmation_classifications_edits_never_treated_as_yes(
    text: str, expected: str
) -> None:
    assert classify_confirmation_reply(text) == expected


@pytest.mark.parametrize(
    ("text", "checks"),
    [
        (
            "veg biryani 300 ke andar chahiye",
            {"max_price_rupees": 300, "diet": "veg", "dish_query": "veg biryani"},
        ),
        (
            "peanut bilkul nahi chahiye, paneer dosa 250 tak",
            {"excluded_allergens": ("peanut",), "max_price_rupees": 250},
        ),
        (
            "moongfali mat dalna aur kam teekha biryani",
            {"excluded_allergens": ("peanut",), "max_spice": 2},
        ),
        (
            "bina peanut ke masala dosa aadhe ghante mein",
            {"excluded_allergens": ("peanut",), "max_eta_minutes": 30},
        ),
        (
            "do veg biryani Hyderabad mein 400 se kam",
            {"quantity": 2, "city": "Hyderabad", "max_price_rupees": 400},
        ),
        (
            "shakahari paneer butter masala 25 min ke andar",
            {"diet": "veg", "max_eta_minutes": 25},
        ),
        (
            "zyada teekha chicken biryani",
            {"min_spice": 4},
        ),
        (
            "bina pyaaz lehsun jain thali",
            {"diet": "jain"},
        ),
        (
            "teen masala dosa Mumbai mein",
            {"quantity": 3, "city": "Mumbai"},
        ),
        (
            "haan lekin do kar do",
            {"quantity": 2},
        ),
    ],
)
def test_10_hinglish_constraint_and_safety_cases(text: str, checks: dict[str, Any]) -> None:
    assert is_hinglish(text) is True
    extracted = extract_constraints(text)
    for field_name, expected_val in checks.items():
        actual = getattr(extracted, field_name)
        if field_name == "excluded_allergens":
            for allergen in expected_val:
                assert allergen in actual
        else:
            assert actual == expected_val


def test_hinglish_edit_intents_detected() -> None:
    e1 = detect_edit_intent("haan lekin do kar do")
    assert e1 is not None and e1.action == "set_quantity" and e1.quantity == 2

    e2 = detect_edit_intent("naan hata do")
    assert e2 is not None and e2.action == "remove" and "naan" in (e2.target_text or "").lower()

    e3 = detect_edit_intent("wahi wala mangwa do")
    assert e3 is not None and e3.action == "same_again"

    e4 = detect_edit_intent("cart khali karo")
    assert e4 is not None and e4.action == "start_over"


def test_hinglish_style_reply_on_preview() -> None:
    from langchain_core.messages import HumanMessage

    resp = _build_response(
        session_id="s-hi",
        result={
            "messages": [
                HumanMessage(content="veg biryani 300 ke andar chahiye, peanut bilkul nahi"),
                AIMessage(content="Preview ready"),
            ],
            "tool_trace": [],
            "placed_order": None,
        },
        cart=CartOut(
            restaurant_id="R001",
            restaurant_name="Spice Garden",
            items=[],
            item_count=1,
            subtotal_paise=22000,
        ),
        pending_preview={
            "confirmation_id": "conf-hi-1",
            "expires_at": datetime(2026, 6, 15, 14, 0, tzinfo=ZoneInfo("Asia/Kolkata")).isoformat(),
            "restaurant_id": "R001",
            "restaurant_name": "Spice Garden",
            "delivery_address": "10 Jubilee Hills",
            "items": [
                {
                    "dish_id": "D0001",
                    "name": "Veg Biryani",
                    "quantity": 1,
                    "unit_price_paise": 22000,
                    "line_total_paise": 22000,
                    "prep_minutes": 20,
                }
            ],
            "item_count": 1,
            "subtotal_paise": 22000,
            "delivery_fee_paise": 3000,
            "total_paise": 25000,
            "eta_minutes": 30,
            "requires_high_value_confirm": False,
            "exceeds_default_budget": False,
            "warnings": [],
            "safety_receipt": {
                "diet_checked": "veg",
                "allergens_checked": ["peanut"],
                "all_passed": True,
                "checks_passed": ["diet:veg passed"],
                "excluded": [],
            },
        },
    )
    assert "Confirm button dabayein" in resp.reply
    assert "Spice Garden" in resp.reply
