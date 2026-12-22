"""Order preview, atomic transactional placement, and status service (GUIDE §7)."""

from __future__ import annotations

import random
import secrets
import time
from datetime import UTC, datetime, timedelta
from uuid import uuid4

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm import Session, selectinload

from backend.app.config import get_settings
from backend.app.core.commerce import (
    ALLOWED_TRANSITIONS,
    CANCELLABLE_STATUSES,
    TERMINAL_STATUSES,
    EtaBreakdown,
    ResolvedLocation,
    compute_cart_hash,
    compute_eta_breakdown,
    compute_remaining_eta_minutes,
    is_legal_transition,
    is_restaurant_open_now,
    next_lifecycle_stage,
    parse_stage_offsets,
    resolve_user_location,
    simulated_order_events,
    stage_index,
    unknown_city_message,
)
from backend.app.core.errors import AppError
from backend.app.core.safety import DishSafetyInput, check_dish, evaluate_order_financials
from backend.app.db.models import (
    Cart,
    Confirmation,
    Dish,
    Order,
    OrderEvent,
    OrderItem,
    Profile,
    Restaurant,
)
from backend.app.schemas.eta import EtaBreakdownOut
from backend.app.schemas.menu import ExcludedDishOut, SafetyViolationOut
from backend.app.schemas.order import (
    OrderEventOut,
    OrderItemOut,
    OrderOut,
    OrderPreviewOut,
    PreviewLineItemOut,
    SafetyReceiptOut,
)
from backend.app.services.auth import AuthenticatedUser


def _ensure_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def _load_cart_bundle(
    session: Session, user_id: str
) -> tuple[Cart, Restaurant, list[tuple[Dish, int]]]:
    cart = session.scalar(select(Cart).where(Cart.user_id == user_id))
    if cart is None or not cart.items or cart.restaurant_id is None:
        raise AppError(
            code="CART_EMPTY",
            message="Your cart is empty.",
            status_code=400,
            fix_hint="Add at least one dish to your cart before previewing or placing an order.",
        )

    restaurant = session.get(Restaurant, cart.restaurant_id)
    if restaurant is None:
        raise AppError(
            code="NOT_FOUND",
            message=f"Restaurant '{cart.restaurant_id}' no longer exists.",
            status_code=404,
        )

    dish_ids = [item.dish_id for item in cart.items]
    dishes_by_id = {
        d.id: d for d in session.scalars(select(Dish).where(Dish.id.in_(dish_ids))).all()
    }
    bundle: list[tuple[Dish, int]] = []
    for item in sorted(cart.items, key=lambda ci: ci.dish_id):
        dish = dishes_by_id.get(item.dish_id)
        if dish is None:
            raise AppError(
                code="CART_CHANGED",
                message=f"Dish '{item.dish_id}' is no longer available.",
                status_code=409,
                fix_hint="Remove the unavailable item and call preview_order again.",
            )
        bundle.append((dish, item.quantity))
    return cart, restaurant, bundle


def _check_cart_safety(
    bundle: list[tuple[Dish, int]],
    user: AuthenticatedUser,
) -> SafetyReceiptOut:
    excluded: list[ExcludedDishOut] = []
    for dish, _qty in bundle:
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
            excluded.append(
                ExcludedDishOut(
                    dish_id=dish.id,
                    name=dish.name,
                    violations=[
                        SafetyViolationOut(code=v.code, reason=v.reason, detail=v.detail)
                        for v in safety.violations
                    ],
                )
            )

    if excluded:
        first_dish = excluded[0]
        first_v = first_dish.violations[0]
        raise AppError(
            code=first_v.code,
            message=first_v.detail,
            status_code=400,
            fix_hint="Remove unsafe items from your cart before ordering.",
            details={
                "dish_id": first_dish.dish_id,
                "excluded": [e.model_dump() for e in excluded],
            },
        )

    checks = [f"diet:{user.diet} passed"]
    if user.allergens:
        checks.append(f"allergens_excluded:{','.join(user.allergens)} passed")
    else:
        checks.append("allergens:none_declared")

    return SafetyReceiptOut(
        diet_checked=user.diet,
        allergens_checked=list(user.allergens),
        all_passed=True,
        checks_passed=checks,
        excluded=[],
    )


def _effective_address(user: AuthenticatedUser, override: str | None) -> str:
    if override is not None and override.strip():
        return override.strip()
    if user.address.strip():
        return user.address.strip()
    return f"{user.city} Center"


def _user_location(session: Session, user: AuthenticatedUser) -> ResolvedLocation:
    profile = session.scalar(select(Profile).where(Profile.user_id == user.user_id))
    profile_coords: tuple[float, float] | None = None
    profile_city = user.city
    if profile is not None:
        profile_city = profile.city or user.city
        if profile.lat is not None and profile.lng is not None:
            profile_coords = (profile.lat, profile.lng)
    elif user.lat is not None and user.lng is not None:
        profile_coords = (user.lat, user.lng)
    return resolve_user_location(
        profile_coords=profile_coords,
        profile_city=profile_city,
    )


def _to_eta_breakdown_out(breakdown: EtaBreakdown) -> EtaBreakdownOut:
    return EtaBreakdownOut(
        eta_minutes=breakdown.eta_minutes,
        prep_minutes=breakdown.prep_minutes,
        distance_km=breakdown.distance_km,
        minutes_per_km=breakdown.minutes_per_km,
        travel_minutes=breakdown.travel_minutes,
        location_source=breakdown.location_source,
        location_label=breakdown.location_label,
        summary=breakdown.summary,
    )


def _build_order_out(
    session: Session,
    order: Order,
    *,
    now: datetime | None = None,
    eta_breakdown: EtaBreakdownOut | None = None,
    idempotent_replay: bool = False,
    restaurant_name: str | None = None,
) -> OrderOut:
    if restaurant_name is None:
        restaurant = session.get(Restaurant, order.restaurant_id)
        resolved_name = restaurant.name if restaurant else order.restaurant_id
    else:
        resolved_name = restaurant_name
    items = [
        OrderItemOut(
            dish_id=item.dish_id,
            dish_name=item.dish_name,
            quantity=item.quantity,
            unit_price_paise=item.unit_price_paise,
            line_total_paise=item.line_total_paise,
        )
        for item in sorted(order.items, key=lambda oi: oi.dish_id)
    ]
    events = [
        OrderEventOut(status=ev.status, note=ev.note, occurred_at=_ensure_utc(ev.occurred_at))
        for ev in sorted(order.events, key=lambda oe: _ensure_utc(oe.occurred_at))
    ]
    effective_now = now if now is not None else datetime.now(UTC)
    remaining_eta = compute_remaining_eta_minutes(
        eta_minutes=order.eta_minutes,
        status=order.status,
        placed_at=_ensure_utc(order.placed_at),
        now=effective_now,
    )
    return OrderOut(
        order_id=order.id,
        confirmation_id=order.confirmation_id,
        restaurant_id=order.restaurant_id,
        restaurant_name=resolved_name,
        status=order.status,
        delivery_address=order.delivery_address,
        subtotal_paise=order.subtotal_paise,
        delivery_fee_paise=order.delivery_fee_paise,
        total_paise=order.total_paise,
        eta_minutes=order.eta_minutes,
        remaining_eta_minutes=remaining_eta,
        eta_breakdown=eta_breakdown,
        high_value_confirmed=order.high_value_confirmed,
        idempotent_replay=idempotent_replay,
        placed_at=_ensure_utc(order.placed_at),
        updated_at=_ensure_utc(order.updated_at),
        cancelled_at=_ensure_utc(order.cancelled_at) if order.cancelled_at else None,
        items=items,
        events=events,
    )


def preview_order(
    session: Session,
    user: AuthenticatedUser,
    *,
    delivery_address: str | None = None,
    request_budget_paise: int | None = None,
    now: datetime | None = None,
) -> OrderPreviewOut:
    """Compute authoritative totals, ETA, safety receipt, and store a 5-min confirmation id."""
    settings = get_settings()
    current = now if now is not None else datetime.now(UTC)
    cart, restaurant, bundle = _load_cart_bundle(session, user.user_id)
    del cart

    is_open_now, open_reason = is_restaurant_open_now(
        is_open_flag=restaurant.is_open,
        open_hours=restaurant.open_hours,
        now=current,
        timezone_name=settings.timezone,
    )
    if not is_open_now:
        raise AppError(
            code="CLOSED",
            message=f"Restaurant '{restaurant.name}' ({restaurant.id}) cannot accept orders: {open_reason}",
            status_code=409,
            fix_hint="Choose a restaurant that is currently open.",
            details={"restaurant_id": restaurant.id},
        )

    receipt = _check_cart_safety(bundle, user)
    cart_dish_ids = {dish.id for dish, _qty in bundle}
    menu_dishes = list(
        session.scalars(
            select(Dish)
            .where(Dish.restaurant_id == restaurant.id, Dish.id.notin_(cart_dish_ids))
            .order_by(Dish.id)
        ).all()
    )
    menu_excluded: list[ExcludedDishOut] = []
    for menu_dish in menu_dishes:
        safety = check_dish(
            DishSafetyInput(
                id=menu_dish.id,
                name=menu_dish.name,
                veg_type=menu_dish.veg_type,
                jain_friendly=menu_dish.jain_friendly,
                allergens=menu_dish.allergens,
            ),
            user.constraints,
        )
        if not safety.ok:
            menu_excluded.append(
                ExcludedDishOut(
                    dish_id=menu_dish.id,
                    name=menu_dish.name,
                    violations=[
                        SafetyViolationOut(code=v.code, reason=v.reason, detail=v.detail)
                        for v in safety.violations
                    ],
                )
            )
            if len(menu_excluded) >= 10:
                break
    receipt = receipt.model_copy(update={"excluded": menu_excluded})
    address = _effective_address(user, delivery_address)

    preview_items: list[PreviewLineItemOut] = []
    hash_items: list[tuple[str, int, int]] = []
    subtotal = 0
    item_count = 0
    max_prep = 1
    for dish, qty in bundle:
        line_total = dish.price_paise * qty
        subtotal += line_total
        item_count += qty
        max_prep = max(max_prep, dish.prep_minutes)
        hash_items.append((dish.id, qty, dish.price_paise))
        preview_items.append(
            PreviewLineItemOut(
                dish_id=dish.id,
                name=dish.name,
                quantity=qty,
                unit_price_paise=dish.price_paise,
                line_total_paise=line_total,
                prep_minutes=dish.prep_minutes,
            )
        )

    delivery_fee = settings.delivery_fee_paise
    total = subtotal + delivery_fee
    location = _user_location(session, user)
    eta_bd = compute_eta_breakdown(
        max_prep_minutes=max_prep,
        restaurant_coords=(restaurant.lat, restaurant.lng),
        user_coords=location.coords,
        minutes_per_km=settings.default_minutes_per_km,
        location_source=location.source,
        location_label=location.label,
    )
    eta_minutes = eta_bd.eta_minutes
    eta_breakdown_out = _to_eta_breakdown_out(eta_bd)
    cart_hash = compute_cart_hash(
        user_id=user.user_id,
        restaurant_id=restaurant.id,
        items=hash_items,
        delivery_address=address,
        delivery_fee_paise=delivery_fee,
    )

    financials = evaluate_order_financials(
        total,
        default_budget_paise=user.default_budget_paise,
        request_budget_paise=request_budget_paise,
        high_value_threshold_paise=settings.high_value_threshold_paise,
    )
    if not financials.ok:
        first_v = financials.violations[0]
        raise AppError(
            code=first_v.code,
            message=first_v.detail,
            status_code=400,
            fix_hint="Remove or swap items to stay within your stated budget.",
            details={
                "total_paise": total,
                "request_budget_paise": request_budget_paise,
            },
        )
    requires_high_value = financials.requires_high_value_confirm
    exceeds_budget = financials.exceeds_default_budget
    warnings = list(financials.warnings)
    if location.source == "fallback":
        warnings.append(
            f"{unknown_city_message(user.city)} Using fallback travel-time estimate for ETA."
        )

    expires_at = current + timedelta(seconds=settings.confirmation_ttl_seconds)
    confirmation_id = secrets.token_urlsafe(24)

    session.add(
        Confirmation(
            id=confirmation_id,
            user_id=user.user_id,
            cart_hash=cart_hash,
            total_paise=total,
            requires_high_value_confirm=requires_high_value,
            expires_at=expires_at,
            used_at=None,
            created_at=current,
        )
    )
    session.commit()

    return OrderPreviewOut(
        confirmation_id=confirmation_id,
        expires_at=expires_at,
        restaurant_id=restaurant.id,
        restaurant_name=restaurant.name,
        delivery_address=address,
        items=preview_items,
        item_count=item_count,
        subtotal_paise=subtotal,
        delivery_fee_paise=delivery_fee,
        total_paise=total,
        eta_minutes=eta_minutes,
        eta_breakdown=eta_breakdown_out,
        requires_high_value_confirm=requires_high_value,
        exceeds_default_budget=exceeds_budget,
        warnings=warnings,
        safety_receipt=receipt,
    )


def _replay_existing_order(
    session: Session,
    *,
    conf_id: str,
    user_id: str,
    idem_key: str | None,
    now: datetime,
) -> OrderOut | None:
    if idem_key is None:
        return None
    fresh_conf = session.get(Confirmation, conf_id)
    if fresh_conf is None or fresh_conf.user_id != user_id:
        return None
    if fresh_conf.used_at is None or fresh_conf.idempotency_key != idem_key:
        return None
    existing_order = session.scalar(
        select(Order).where(Order.confirmation_id == conf_id, Order.user_id == user_id)
    )
    if existing_order is None:
        return None
    return _build_order_out(session, existing_order, now=now, idempotent_replay=True)


def _is_sqlite_lock_error(exc: OperationalError) -> bool:
    msg = str(exc).lower()
    return "locked" in msg or "busy" in msg


def place_order(
    session: Session,
    user: AuthenticatedUser,
    *,
    confirmation_id: str | None,
    confirm_high_value: bool = False,
    delivery_address: str | None = None,
    idempotency_key: str | None = None,
    now: datetime | None = None,
) -> OrderOut:
    """Validate confirmation, safety, open hours, and cart hash; atomically place order."""
    if not confirmation_id or not confirmation_id.strip():
        raise AppError(
            code="CONFIRMATION_MISSING",
            message="A valid confirmation_id from preview_order is required to place an order.",
            status_code=400,
            fix_hint="Call preview_order first and pass its confirmation_id.",
        )
    conf_id = confirmation_id.strip()
    idem_key = idempotency_key.strip() if idempotency_key and idempotency_key.strip() else None
    current = now if now is not None else datetime.now(UTC)

    max_attempts = 16
    for attempt in range(max_attempts):
        try:
            return _place_order_attempt(
                session,
                user,
                conf_id=conf_id,
                confirm_high_value=confirm_high_value,
                delivery_address=delivery_address,
                idem_key=idem_key,
                current=current,
            )
        except OperationalError as exc:
            session.rollback()
            if not _is_sqlite_lock_error(exc) or attempt + 1 >= max_attempts:
                raise
            time.sleep(0.015 + random.uniform(0.0, 0.035))

    raise AppError(
        code="CONFIRMATION_USED",
        message="Confirmation id could not be claimed concurrently.",
        status_code=409,
    )


def _place_order_attempt(
    session: Session,
    user: AuthenticatedUser,
    *,
    conf_id: str,
    confirm_high_value: bool,
    delivery_address: str | None,
    idem_key: str | None,
    current: datetime,
) -> OrderOut:
    settings = get_settings()

    confirmation = session.get(Confirmation, conf_id)
    if confirmation is None:
        raise AppError(
            code="CONFIRMATION_INVALID",
            message="Confirmation id is unknown or invalid.",
            status_code=400,
            fix_hint="Call preview_order to generate a valid confirmation id.",
        )
    if confirmation.user_id != user.user_id:
        raise AppError(
            code="CONFIRMATION_INVALID",
            message="Confirmation id does not belong to the authenticated user.",
            status_code=403,
            fix_hint="Call preview_order using your own account.",
        )
    if confirmation.used_at is not None:
        replayed = _replay_existing_order(
            session,
            conf_id=conf_id,
            user_id=user.user_id,
            idem_key=idem_key,
            now=current,
        )
        if replayed is not None:
            return replayed
        raise AppError(
            code="CONFIRMATION_USED",
            message="Confirmation id has already been used.",
            status_code=409,
            fix_hint="Call preview_order to get a fresh confirmation id for a new order.",
        )
    if _ensure_utc(confirmation.expires_at) <= current:
        raise AppError(
            code="CONFIRMATION_EXPIRED",
            message="Confirmation id has expired.",
            status_code=409,
            fix_hint="Call preview_order again to refresh your confirmation id.",
        )
    if idem_key is not None:
        other_conf = session.scalar(
            select(Confirmation).where(
                Confirmation.user_id == user.user_id,
                Confirmation.idempotency_key == idem_key,
                Confirmation.id != conf_id,
            )
        )
        if other_conf is not None:
            raise AppError(
                code="IDEMPOTENCY_CONFLICT",
                message="This idempotency_key was already used for a different confirmation.",
                status_code=409,
                fix_hint="Use a fresh idempotency_key for each distinct confirmation.",
            )

    try:
        cart, restaurant, bundle = _load_cart_bundle(session, user.user_id)
    except AppError as exc:
        if exc.code == "CART_EMPTY":
            # A concurrent call with the same confirmation may have placed & cleared the cart.
            session.rollback()
            fresh_conf = session.get(Confirmation, conf_id)
            if fresh_conf is not None and fresh_conf.used_at is not None:
                replayed = _replay_existing_order(
                    session,
                    conf_id=conf_id,
                    user_id=user.user_id,
                    idem_key=idem_key,
                    now=current,
                )
                if replayed is not None:
                    return replayed
                raise AppError(
                    code="CONFIRMATION_USED",
                    message="Confirmation id has already been used.",
                    status_code=409,
                    fix_hint="Call preview_order to get a fresh confirmation id for a new order.",
                ) from exc
        raise

    is_open_now, open_reason = is_restaurant_open_now(
        is_open_flag=restaurant.is_open,
        open_hours=restaurant.open_hours,
        now=current,
        timezone_name=settings.timezone,
    )
    if not is_open_now:
        raise AppError(
            code="CLOSED",
            message=f"Restaurant '{restaurant.name}' ({restaurant.id}) cannot accept orders: {open_reason}",
            status_code=409,
            fix_hint="Choose a restaurant that is currently open.",
        )

    _check_cart_safety(bundle, user)
    address = _effective_address(user, delivery_address)

    hash_items: list[tuple[str, int, int]] = []
    subtotal = 0
    max_prep = 1
    for dish, qty in bundle:
        subtotal += dish.price_paise * qty
        max_prep = max(max_prep, dish.prep_minutes)
        hash_items.append((dish.id, qty, dish.price_paise))

    delivery_fee = settings.delivery_fee_paise
    total = subtotal + delivery_fee
    current_hash = compute_cart_hash(
        user_id=user.user_id,
        restaurant_id=restaurant.id,
        items=hash_items,
        delivery_address=address,
        delivery_fee_paise=delivery_fee,
    )
    if current_hash != confirmation.cart_hash or total != confirmation.total_paise:
        raise AppError(
            code="CART_CHANGED",
            message="Your cart, prices, or delivery address changed after preview_order.",
            status_code=409,
            fix_hint="Call preview_order again and confirm the updated total.",
        )

    financials = evaluate_order_financials(
        total,
        default_budget_paise=user.default_budget_paise,
        high_value_threshold_paise=settings.high_value_threshold_paise,
    )
    requires_high_value = (
        confirmation.requires_high_value_confirm or financials.requires_high_value_confirm
    )
    if requires_high_value and not confirm_high_value:
        threshold_rs = settings.high_value_threshold_paise / 100
        raise AppError(
            code="HIGH_VALUE_CONFIRM_REQUIRED",
            message=(
                f"Order total ₹{total / 100:.2f} exceeds ₹{threshold_rs:.0f}. "
                "Explicit high-value confirmation is required."
            ),
            status_code=409,
            fix_hint="Ask the user to explicitly confirm again, then pass confirm_high_value=true.",
        )

    location = _user_location(session, user)
    eta_bd = compute_eta_breakdown(
        max_prep_minutes=max_prep,
        restaurant_coords=(restaurant.lat, restaurant.lng),
        user_coords=location.coords,
        minutes_per_km=settings.default_minutes_per_km,
        location_source=location.source,
        location_label=location.label,
    )
    eta_minutes = eta_bd.eta_minutes
    eta_breakdown_out = _to_eta_breakdown_out(eta_bd)

    # Atomic conditional update prevents double-orders under concurrent requests.
    # Pass synchronize_session=False so SQLAlchemy does not compare naive SQLite datetimes
    # against timezone-aware UTC datetimes in its in-memory session evaluator.
    dialect_name = session.get_bind().dialect.name
    compare_now = current.replace(tzinfo=None) if dialect_name == "sqlite" else current
    try:
        claim = session.execute(
            update(Confirmation)
            .where(
                Confirmation.id == conf_id,
                Confirmation.user_id == user.user_id,
                Confirmation.used_at.is_(None),
                Confirmation.expires_at > compare_now,
            )
            .values(used_at=current, idempotency_key=idem_key)
            .execution_options(synchronize_session=False)
        )
    except IntegrityError as exc:
        session.rollback()
        replayed = _replay_existing_order(
            session, conf_id=conf_id, user_id=user.user_id, idem_key=idem_key, now=current
        )
        if replayed is not None:
            return replayed
        raise AppError(
            code="IDEMPOTENCY_CONFLICT",
            message="This idempotency_key was already used for a different confirmation.",
            status_code=409,
            fix_hint="Use a fresh idempotency_key for each distinct confirmation.",
        ) from exc

    if claim.rowcount != 1:  # type: ignore[attr-defined]
        session.rollback()
        replayed = _replay_existing_order(
            session, conf_id=conf_id, user_id=user.user_id, idem_key=idem_key, now=current
        )
        if replayed is not None:
            return replayed
        raise AppError(
            code="CONFIRMATION_USED",
            message="Confirmation id has already been used or expired.",
            status_code=409,
            fix_hint="Call preview_order again for a fresh confirmation id.",
        )

    order_id = str(uuid4())
    order = Order(
        id=order_id,
        user_id=user.user_id,
        restaurant_id=restaurant.id,
        confirmation_id=conf_id,
        status="PLACED",
        delivery_address=address,
        subtotal_paise=subtotal,
        delivery_fee_paise=delivery_fee,
        total_paise=total,
        eta_minutes=eta_minutes,
        high_value_confirmed=requires_high_value and confirm_high_value,
        placed_at=current,
        updated_at=current,
        cancelled_at=None,
    )
    session.add(order)
    session.flush()

    for dish, qty in bundle:
        session.add(
            OrderItem(
                id=str(uuid4()),
                order_id=order_id,
                dish_id=dish.id,
                dish_name=dish.name,
                quantity=qty,
                unit_price_paise=dish.price_paise,
                line_total_paise=dish.price_paise * qty,
            )
        )

    session.add(
        OrderEvent(
            id=str(uuid4()),
            order_id=order_id,
            status="PLACED",
            note="Order placed",
            occurred_at=current,
        )
    )

    for item in list(cart.items):
        session.delete(item)
    cart.items.clear()
    cart.restaurant_id = None

    session.commit()
    session.refresh(order)
    return _build_order_out(session, order, now=current, eta_breakdown=eta_breakdown_out)


_STAGE_NOTES: dict[str, str] = {
    "PLACED": "Order placed",
    "ACCEPTED": "Restaurant accepted your order",
    "PREPARING": "Kitchen is preparing your order",
    "OUT_FOR_DELIVERY": "Courier picked up your order",
    "DELIVERED": "Order delivered",
}


def _sync_order_lifecycle(
    session: Session,
    order: Order,
    now: datetime,
    *,
    auto_commit: bool = True,
) -> bool:
    """Advance timestamp-based order status monotonically and persist missing OrderEvent rows."""
    if order.status in TERMINAL_STATUSES:
        return False
    offsets = parse_stage_offsets(get_settings().order_stage_seconds)
    reached = simulated_order_events(
        placed_at=_ensure_utc(order.placed_at),
        now=_ensure_utc(now),
        stage_offsets_seconds=offsets,
    )
    existing_statuses = {ev.status for ev in order.events}
    changed = False
    for stage, occurred_at in reached:
        if stage not in existing_statuses:
            ev = OrderEvent(
                id=str(uuid4()),
                order_id=order.id,
                status=stage,
                note=_STAGE_NOTES.get(stage, stage),
                occurred_at=occurred_at,
            )
            session.add(ev)
            order.events.append(ev)
            changed = True
    latest_stage, latest_time = reached[-1]
    if stage_index(latest_stage) > stage_index(order.status):
        order.status = latest_stage
        order.updated_at = latest_time
        changed = True
    if changed and auto_commit:
        session.commit()
        session.refresh(order)
    return changed


def list_orders(
    session: Session,
    user: AuthenticatedUser,
    *,
    now: datetime | None = None,
) -> list[OrderOut]:
    current = now if now is not None else datetime.now(UTC)
    orders = list(
        session.scalars(
            select(Order)
            .options(selectinload(Order.items), selectinload(Order.events))
            .where(Order.user_id == user.user_id)
            .order_by(Order.placed_at.desc())
        ).all()
    )
    if not orders:
        return []
    restaurant_ids = {order.restaurant_id for order in orders}
    restaurants_by_id = {
        r.id: r.name
        for r in session.scalars(select(Restaurant).where(Restaurant.id.in_(restaurant_ids))).all()
    }
    any_changed = False
    for order in orders:
        if _sync_order_lifecycle(session, order, current, auto_commit=False):
            any_changed = True
    if any_changed:
        session.commit()
    return [
        _build_order_out(
            session,
            order,
            now=current,
            restaurant_name=restaurants_by_id.get(order.restaurant_id, order.restaurant_id),
        )
        for order in orders
    ]


def get_order_status(
    session: Session,
    user: AuthenticatedUser,
    order_id: str,
    *,
    now: datetime | None = None,
) -> OrderOut:
    current = now if now is not None else datetime.now(UTC)
    order = session.scalar(
        select(Order)
        .options(selectinload(Order.items), selectinload(Order.events))
        .where(Order.id == order_id, Order.user_id == user.user_id)
    )
    if order is None:
        raise AppError(
            code="NOT_FOUND",
            message=f"Order '{order_id}' not found.",
            status_code=404,
            fix_hint="Check the order id or list your orders via GET /orders.",
        )
    _sync_order_lifecycle(session, order, current)
    return _build_order_out(session, order, now=current)


def advance_order(
    session: Session,
    user: AuthenticatedUser,
    order_id: str,
    *,
    target_status: str | None = None,
    now: datetime | None = None,
) -> OrderOut:
    """Dev-only fast-forward to the next legal stage (or explicit legal target_status)."""
    settings = get_settings()
    if settings.app_env.strip().lower() == "production":
        raise AppError(
            code="FORBIDDEN",
            message="Order fast-forward is disabled in production.",
            status_code=403,
            fix_hint="Wait for timestamp-based lifecycle progression instead.",
        )

    current = now if now is not None else datetime.now(UTC)
    order = session.scalar(
        select(Order)
        .options(selectinload(Order.items), selectinload(Order.events))
        .where(Order.id == order_id, Order.user_id == user.user_id)
    )
    if order is None:
        raise AppError(
            code="NOT_FOUND",
            message=f"Order '{order_id}' not found.",
            status_code=404,
            fix_hint="Check the order id before advancing.",
        )
    _sync_order_lifecycle(session, order, current)

    requested = (
        target_status.strip().upper()
        if target_status is not None and target_status.strip()
        else next_lifecycle_stage(order.status)
    )
    if requested is None or not is_legal_transition(order.status, requested):
        allowed = sorted(ALLOWED_TRANSITIONS.get(order.status, frozenset()))
        raise AppError(
            code="ILLEGAL_TRANSITION",
            message=(
                f"Cannot transition order '{order_id}' from '{order.status}' "
                f"to '{requested or 'NONE'}'."
            ),
            status_code=409,
            fix_hint=(
                f"Allowed next states from '{order.status}': {', '.join(allowed)}."
                if allowed
                else f"Order is in terminal state '{order.status}' and cannot transition."
            ),
            details={
                "current_status": order.status,
                "target_status": requested,
                "allowed_next": allowed,
            },
        )

    if requested == "CANCELLED":
        return cancel_order(
            session, user, order_id, reason="Fast-forwarded to cancelled", now=current
        )

    existing_statuses = {ev.status for ev in order.events}
    order.status = requested
    order.updated_at = current
    if requested not in existing_statuses:
        ev = OrderEvent(
            id=str(uuid4()),
            order_id=order.id,
            status=requested,
            note=f"{_STAGE_NOTES.get(requested, requested)} (dev fast-forward)",
            occurred_at=current,
        )
        session.add(ev)
        order.events.append(ev)
    session.commit()
    session.refresh(order)
    return _build_order_out(session, order, now=current)


def cancel_order(
    session: Session,
    user: AuthenticatedUser,
    order_id: str,
    *,
    reason: str | None = None,
    now: datetime | None = None,
) -> OrderOut:
    """Idempotently cancel an order belonging to the user while in PLACED or ACCEPTED."""
    current = now if now is not None else datetime.now(UTC)
    order = session.scalar(
        select(Order)
        .options(selectinload(Order.items), selectinload(Order.events))
        .where(Order.id == order_id, Order.user_id == user.user_id)
    )
    if order is None:
        raise AppError(
            code="NOT_FOUND",
            message=f"Order '{order_id}' not found.",
            status_code=404,
            fix_hint="Check the order id before cancelling.",
        )
    # Idempotent cancel: repeating cancel on an already-cancelled order returns it unchanged.
    if order.status == "CANCELLED":
        return _build_order_out(session, order, now=current)

    _sync_order_lifecycle(session, order, current)
    if order.status not in CANCELLABLE_STATUSES:
        raise AppError(
            code="CANNOT_CANCEL",
            message=f"Order '{order_id}' cannot be cancelled while in status '{order.status}'.",
            status_code=409,
            fix_hint="Orders can only be cancelled in PLACED or ACCEPTED status.",
            details={"status": order.status},
        )
    note = (
        f"Cancelled by user: {reason.strip()}" if reason and reason.strip() else "Cancelled by user"
    )
    order.status = "CANCELLED"
    order.cancelled_at = current
    order.updated_at = current
    ev = OrderEvent(
        id=str(uuid4()),
        order_id=order.id,
        status="CANCELLED",
        note=note,
        occurred_at=current,
    )
    session.add(ev)
    order.events.append(ev)
    session.commit()
    session.refresh(order)
    return _build_order_out(session, order, now=current)
