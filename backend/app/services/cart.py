"""Cart service with per-user isolation, one-restaurant rule, and checkDish enforcement."""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.config import get_settings
from backend.app.core.commerce import is_restaurant_open_now
from backend.app.core.errors import AppError
from backend.app.core.safety import DishSafetyInput, check_dish
from backend.app.db.models import Cart, CartItem, Dish, Restaurant
from backend.app.schemas.cart import CartItemOut, CartOut
from backend.app.services.auth import AuthenticatedUser


def _get_or_create_cart(session: Session, user_id: str) -> Cart:
    cart = session.scalar(select(Cart).where(Cart.user_id == user_id))
    if cart is None:
        cart = Cart(id=str(uuid4()), user_id=user_id, restaurant_id=None)
        session.add(cart)
        session.flush()
    return cart


def _build_cart_out(session: Session, cart: Cart | None) -> CartOut:
    if cart is None or not cart.items:
        return CartOut(
            restaurant_id=None,
            restaurant_name=None,
            items=[],
            item_count=0,
            subtotal_paise=0,
        )

    restaurant = session.get(Restaurant, cart.restaurant_id) if cart.restaurant_id else None
    dish_ids = [item.dish_id for item in cart.items]
    dishes_by_id = {
        d.id: d for d in session.scalars(select(Dish).where(Dish.id.in_(dish_ids))).all()
    }

    items_out: list[CartItemOut] = []
    subtotal = 0
    item_count = 0
    for item in sorted(cart.items, key=lambda ci: ci.dish_id):
        dish = dishes_by_id.get(item.dish_id)
        if dish is None:
            continue
        line_total = item.unit_price_paise * item.quantity
        subtotal += line_total
        item_count += item.quantity
        items_out.append(
            CartItemOut(
                dish_id=item.dish_id,
                name=dish.name,
                veg_type=dish.veg_type,
                jain_friendly=dish.jain_friendly,
                quantity=item.quantity,
                unit_price_paise=item.unit_price_paise,
                line_total_paise=line_total,
            )
        )

    return CartOut(
        restaurant_id=cart.restaurant_id,
        restaurant_name=restaurant.name if restaurant else None,
        items=items_out,
        item_count=item_count,
        subtotal_paise=subtotal,
    )


def _safe_alternatives(
    session: Session, restaurant_id: str, exclude_dish_id: str, user: AuthenticatedUser
) -> list[dict[str, object]]:
    candidates = session.scalars(
        select(Dish)
        .where(Dish.restaurant_id == restaurant_id, Dish.id != exclude_dish_id)
        .order_by(Dish.rating.desc(), Dish.price_paise.asc())
    ).all()
    alts: list[dict[str, object]] = []
    for cand in candidates:
        res = check_dish(
            DishSafetyInput(
                id=cand.id,
                name=cand.name,
                veg_type=cand.veg_type,
                jain_friendly=cand.jain_friendly,
                allergens=cand.allergens,
            ),
            user.constraints,
        )
        if res.ok:
            alts.append(
                {
                    "dish_id": cand.id,
                    "name": cand.name,
                    "price_paise": cand.price_paise,
                }
            )
        if len(alts) >= 3:
            break
    return alts


def _assert_dish_safe(session: Session, dish: Dish, user: AuthenticatedUser) -> None:
    safety = check_dish(
        DishSafetyInput(
            id=dish.id,
            name=dish.name,
            veg_type=dish.veg_type,
            jain_friendly=dish.jain_friendly,
            allergens=dish.allergens,
        ),
        user.constraints,
    )
    if not safety.ok:
        first = safety.violations[0]
        alternatives = _safe_alternatives(session, dish.restaurant_id, dish.id, user)
        raise AppError(
            code=first.code,
            message=first.detail,
            status_code=400,
            fix_hint=(
                f"Pick a safe alternative such as '{alternatives[0]['name']}' ({alternatives[0]['dish_id']})."
                if alternatives
                else "Pick a safe alternative from another open restaurant."
            ),
            details={
                "dish_id": dish.id,
                "violations": [
                    {"code": v.code, "reason": v.reason, "detail": v.detail}
                    for v in safety.violations
                ],
                "safe_alternatives": alternatives,
            },
        )


def view_cart(session: Session, user: AuthenticatedUser) -> CartOut:
    cart = session.scalar(select(Cart).where(Cart.user_id == user.user_id))
    return _build_cart_out(session, cart)


def _assert_restaurant_open(restaurant: Restaurant, now: datetime | None) -> None:
    settings = get_settings()
    current_time = now if now is not None else datetime.now(UTC)
    is_open_now, open_reason = is_restaurant_open_now(
        is_open_flag=restaurant.is_open,
        open_hours=restaurant.open_hours,
        now=current_time,
        timezone_name=settings.timezone,
    )
    if not is_open_now:
        raise AppError(
            code="CLOSED",
            message=f"Restaurant '{restaurant.name}' ({restaurant.id}) is currently closed: {open_reason}",
            status_code=409,
            fix_hint="Choose a restaurant that is currently open.",
            details={
                "restaurant_id": restaurant.id,
                "open_hours": restaurant.open_hours,
                "is_open_flag": restaurant.is_open,
            },
        )


def add_to_cart(
    session: Session,
    user: AuthenticatedUser,
    *,
    dish_id: str,
    quantity: int,
    now: datetime | None = None,
) -> CartOut:
    dish = session.get(Dish, dish_id)
    if dish is None:
        raise AppError(
            code="NOT_FOUND",
            message=f"Dish '{dish_id}' not found.",
            status_code=404,
            fix_hint="Use get_menu to pick a valid dish id.",
        )

    restaurant = session.get(Restaurant, dish.restaurant_id)
    if restaurant is None:
        raise AppError(
            code="NOT_FOUND",
            message=f"Restaurant '{dish.restaurant_id}' not found.",
            status_code=404,
        )

    _assert_restaurant_open(restaurant, now)

    _assert_dish_safe(session, dish, user)

    cart = _get_or_create_cart(session, user.user_id)
    if cart.restaurant_id is not None and cart.restaurant_id != dish.restaurant_id and cart.items:
        current_rest = session.get(Restaurant, cart.restaurant_id)
        current_name = current_rest.name if current_rest else cart.restaurant_id
        raise AppError(
            code="CART_RESTAURANT_CONFLICT",
            message=(
                f"Your cart already contains items from '{current_name}' ({cart.restaurant_id}). "
                f"Cannot add '{dish.name}' from '{restaurant.name}' ({restaurant.id})."
            ),
            status_code=409,
            fix_hint="Clear your cart explicitly before ordering from a different restaurant.",
            details={
                "cart_restaurant_id": cart.restaurant_id,
                "attempted_restaurant_id": restaurant.id,
            },
        )

    cart.restaurant_id = dish.restaurant_id
    existing = next((ci for ci in cart.items if ci.dish_id == dish.id), None)
    if existing is None:
        item = CartItem(
            id=str(uuid4()),
            cart_id=cart.id,
            dish_id=dish.id,
            quantity=quantity,
            unit_price_paise=dish.price_paise,
        )
        session.add(item)
        cart.items.append(item)
    else:
        existing.quantity += quantity
        existing.unit_price_paise = dish.price_paise

    session.commit()
    session.refresh(cart)
    return _build_cart_out(session, cart)


def update_cart_item(
    session: Session,
    user: AuthenticatedUser,
    *,
    dish_id: str,
    quantity: int,
    now: datetime | None = None,
) -> CartOut:
    cart = session.scalar(select(Cart).where(Cart.user_id == user.user_id))
    if cart is None:
        raise AppError(
            code="NOT_FOUND",
            message=f"Dish '{dish_id}' is not in your cart.",
            status_code=404,
        )

    existing = next((ci for ci in cart.items if ci.dish_id == dish_id), None)
    if existing is None:
        raise AppError(
            code="NOT_FOUND",
            message=f"Dish '{dish_id}' is not in your cart.",
            status_code=404,
        )

    if quantity == 0:
        session.delete(existing)
        cart.items.remove(existing)
        if not cart.items:
            cart.restaurant_id = None
    else:
        dish = session.get(Dish, dish_id)
        if dish is None:
            raise AppError(
                code="NOT_FOUND", message=f"Dish '{dish_id}' not found.", status_code=404
            )
        restaurant = session.get(Restaurant, dish.restaurant_id)
        if restaurant is not None:
            _assert_restaurant_open(restaurant, now)
        _assert_dish_safe(session, dish, user)
        existing.quantity = quantity
        existing.unit_price_paise = dish.price_paise

    session.commit()
    session.refresh(cart)
    return _build_cart_out(session, cart)


def remove_cart_item(
    session: Session,
    user: AuthenticatedUser,
    *,
    dish_id: str,
) -> CartOut:
    return update_cart_item(session, user, dish_id=dish_id, quantity=0)


def clear_cart(session: Session, user: AuthenticatedUser) -> CartOut:
    cart = session.scalar(select(Cart).where(Cart.user_id == user.user_id))
    if cart is not None:
        for item in list(cart.items):
            session.delete(item)
        cart.items.clear()
        cart.restaurant_id = None
        session.commit()
        session.refresh(cart)
    return _build_cart_out(session, cart)
