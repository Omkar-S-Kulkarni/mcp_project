"""Group order service: expiring revocable links, guest safety checks, per-person split, host-only checkout."""

from __future__ import annotations

from collections import defaultdict
from datetime import UTC, datetime, timedelta
from uuid import uuid4

from sqlalchemy import select, update
from sqlalchemy.orm import Session, selectinload

from backend.app.config import get_settings
from backend.app.core.commerce import (
    compute_cart_hash,
    compute_eta_breakdown,
    is_restaurant_open_now,
    resolve_user_location,
)
from backend.app.core.errors import AppError
from backend.app.core.safety import DishSafetyInput, SafetyConstraints, check_dish
from backend.app.core.security import generate_raw_token, hash_token
from backend.app.db.models import (
    Confirmation,
    Dish,
    GroupOrder,
    GroupOrderItem,
    Order,
    OrderEvent,
    OrderItem,
    Profile,
    Restaurant,
)
from backend.app.schemas.eta import EtaBreakdownOut
from backend.app.schemas.group_order import (
    GroupItemOut,
    GroupOrderCreateRequest,
    GroupOrderHostCreateOut,
    GroupOrderPlaceOut,
    GroupOrderPreviewOut,
    GroupOrderPublicOut,
    GuestItemAddRequest,
    PersonSplitOut,
)
from backend.app.schemas.order import (
    OrderOut,
    OrderPreviewOut,
    PreviewLineItemOut,
    SafetyReceiptOut,
)
from backend.app.services.auth import AuthenticatedUser
from backend.app.services.orders import _build_order_out


def _ensure_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def _assert_group_open(group: GroupOrder, *, now: datetime) -> None:
    if group.status == "REVOKED" or group.revoked_at is not None:
        raise AppError(
            code="GROUP_LINK_REVOKED",
            message="This group order link has been revoked by the host.",
            status_code=410,
            fix_hint="Ask the host for a new group order link.",
        )
    if group.status == "PLACED":
        raise AppError(
            code="GROUP_ALREADY_PLACED",
            message="This group order has already been placed by the host.",
            status_code=409,
        )
    if _ensure_utc(group.expires_at) <= _ensure_utc(now):
        raise AppError(
            code="GROUP_LINK_EXPIRED",
            message="This group order link has expired.",
            status_code=410,
            fix_hint="Ask the host to create a new group order link.",
        )


def _to_public_group(session: Session, group: GroupOrder) -> GroupOrderPublicOut:
    settings = get_settings()
    rest_name: str | None = None
    if group.restaurant_id:
        rest = session.get(Restaurant, group.restaurant_id)
        rest_name = rest.name if rest else group.restaurant_id

    items_out: list[GroupItemOut] = []
    grouped_split: dict[tuple[str, str], list[GroupItemOut]] = defaultdict(list)
    subtotal = 0
    for item in sorted(group.items, key=lambda it: _ensure_utc(it.created_at)):
        line_total = item.unit_price_paise * item.quantity
        subtotal += line_total
        role = "host" if item.participant_role == "host" else "guest"
        entry = GroupItemOut(
            id=item.id,
            participant_name=item.participant_name,
            participant_role=role,
            diet_checked=item.diet_checked,
            allergens_checked=list(item.allergens_checked or []),
            dish_id=item.dish_id,
            dish_name=item.dish_name,
            quantity=item.quantity,
            unit_price_paise=item.unit_price_paise,
            line_total_paise=line_total,
        )
        items_out.append(entry)
        grouped_split[(item.participant_name, role)].append(entry)

    splits = [
        PersonSplitOut(
            participant_name=pname,
            participant_role="host" if prole == "host" else "guest",
            subtotal_paise=sum(x.line_total_paise for x in pitems),
            item_count=sum(x.quantity for x in pitems),
            items=pitems,
        )
        for (pname, prole), pitems in grouped_split.items()
    ]
    delivery_fee = settings.delivery_fee_paise if items_out else 0
    return GroupOrderPublicOut(
        group_id=group.id,
        restaurant_id=group.restaurant_id,
        restaurant_name=rest_name,
        status=group.status,
        expires_at=_ensure_utc(group.expires_at),
        items=items_out,
        per_person_split=splits,
        subtotal_paise=subtotal,
        delivery_fee_paise=delivery_fee,
        total_paise=subtotal + delivery_fee,
    )


def _load_group_for_host(session: Session, user: AuthenticatedUser, group_id: str) -> GroupOrder:
    group = session.scalar(
        select(GroupOrder)
        .options(selectinload(GroupOrder.items))
        .where(GroupOrder.id == group_id, GroupOrder.host_user_id == user.user_id)
    )
    if group is None:
        raise AppError(
            code="NOT_FOUND",
            message="Group order not found.",
            status_code=404,
        )
    return group


def _load_group_by_token(session: Session, raw_token: str) -> GroupOrder:
    token_digest = hash_token(raw_token.strip())
    group = session.scalar(
        select(GroupOrder)
        .options(selectinload(GroupOrder.items))
        .where(GroupOrder.token_hash == token_digest)
    )
    if group is None:
        raise AppError(
            code="NOT_FOUND",
            message="Group order link is invalid.",
            status_code=404,
        )
    return group


def create_group_order(
    session: Session,
    host_user: AuthenticatedUser,
    req: GroupOrderCreateRequest,
    *,
    now: datetime | None = None,
) -> GroupOrderHostCreateOut:
    current = _ensure_utc(now) if now is not None else datetime.now(UTC)
    if req.restaurant_id is not None:
        rest = session.get(Restaurant, req.restaurant_id)
        if rest is None:
            raise AppError(
                code="NOT_FOUND",
                message=f"Restaurant '{req.restaurant_id}' not found.",
                status_code=404,
            )

    raw_token = f"grp_{generate_raw_token()}"
    group = GroupOrder(
        id=str(uuid4()),
        host_user_id=host_user.user_id,
        token_hash=hash_token(raw_token),
        restaurant_id=req.restaurant_id,
        status="OPEN",
        expires_at=current + timedelta(minutes=req.expires_in_minutes),
        created_at=current,
    )
    session.add(group)
    session.commit()
    session.refresh(group)
    return GroupOrderHostCreateOut(
        group=_to_public_group(session, group),
        join_token=raw_token,
        join_path=f"/group/{raw_token}",
    )


def get_group_order_public(
    session: Session,
    raw_token: str,
    *,
    now: datetime | None = None,
) -> GroupOrderPublicOut:
    current = _ensure_utc(now) if now is not None else datetime.now(UTC)
    group = _load_group_by_token(session, raw_token)
    _assert_group_open(group, now=current)
    return _to_public_group(session, group)


def _add_item_to_group(
    session: Session,
    group: GroupOrder,
    *,
    dish_id: str,
    quantity: int,
    participant_name: str,
    participant_role: str,
    constraints: SafetyConstraints,
    now: datetime,
) -> GroupOrderPublicOut:
    settings = get_settings()
    _assert_group_open(group, now=now)

    dish = session.get(Dish, dish_id)
    if dish is None:
        raise AppError(code="NOT_FOUND", message=f"Dish '{dish_id}' not found.", status_code=404)
    rest = session.get(Restaurant, dish.restaurant_id)
    if rest is None:
        raise AppError(
            code="NOT_FOUND",
            message=f"Restaurant '{dish.restaurant_id}' not found.",
            status_code=404,
        )

    is_open_now, open_reason = is_restaurant_open_now(
        is_open_flag=rest.is_open,
        open_hours=rest.open_hours,
        now=now,
        timezone_name=settings.timezone,
    )
    if not is_open_now:
        raise AppError(
            code="CLOSED",
            message=f"Restaurant '{rest.name}' is currently closed: {open_reason}",
            status_code=409,
        )

    if group.restaurant_id is not None and group.restaurant_id != dish.restaurant_id:
        raise AppError(
            code="DIFFERENT_RESTAURANT",
            message="Group order can only contain items from one restaurant.",
            status_code=409,
        )

    safety = check_dish(
        DishSafetyInput(
            id=dish.id,
            name=dish.name,
            veg_type=dish.veg_type,
            jain_friendly=dish.jain_friendly,
            allergens=dish.allergens,
        ),
        constraints,
    )
    if not safety.ok:
        first_v = safety.violations[0]
        raise AppError(
            code=first_v.code,
            message=first_v.detail,
            status_code=400,
            details={"dish_id": dish.id, "participant": participant_name},
        )

    if group.restaurant_id is None:
        group.restaurant_id = dish.restaurant_id

    item = GroupOrderItem(
        id=str(uuid4()),
        group_order_id=group.id,
        participant_name=participant_name,
        participant_role=participant_role,
        diet_checked=constraints.diet,
        allergens_checked=list(constraints.allergens),
        dish_id=dish.id,
        dish_name=dish.name,
        quantity=quantity,
        unit_price_paise=dish.price_paise,
        created_at=now,
    )
    session.add(item)
    group.items.append(item)
    session.commit()
    session.refresh(group)
    return _to_public_group(session, group)


def add_guest_item_by_token(
    session: Session,
    raw_token: str,
    req: GuestItemAddRequest,
    *,
    now: datetime | None = None,
) -> GroupOrderPublicOut:
    current = _ensure_utc(now) if now is not None else datetime.now(UTC)
    group = _load_group_by_token(session, raw_token)
    constraints = SafetyConstraints(
        diet=req.diet,
        allergens=tuple(req.allergens),
    )
    return _add_item_to_group(
        session,
        group,
        dish_id=req.dish_id,
        quantity=req.quantity,
        participant_name=req.guest_name,
        participant_role="guest",
        constraints=constraints,
        now=current,
    )


def add_host_item(
    session: Session,
    host_user: AuthenticatedUser,
    group_id: str,
    *,
    dish_id: str,
    quantity: int,
    now: datetime | None = None,
) -> GroupOrderPublicOut:
    current = _ensure_utc(now) if now is not None else datetime.now(UTC)
    group = _load_group_for_host(session, host_user, group_id)
    profile = session.scalar(select(Profile).where(Profile.user_id == host_user.user_id))
    host_label = (
        profile.display_name.strip()
        if profile and profile.display_name and profile.display_name.strip()
        else "Host"
    )
    return _add_item_to_group(
        session,
        group,
        dish_id=dish_id,
        quantity=quantity,
        participant_name=host_label,
        participant_role="host",
        constraints=host_user.constraints,
        now=current,
    )


def revoke_group_order(
    session: Session,
    host_user: AuthenticatedUser,
    group_id: str,
    *,
    now: datetime | None = None,
) -> GroupOrderPublicOut:
    current = _ensure_utc(now) if now is not None else datetime.now(UTC)
    group = _load_group_for_host(session, host_user, group_id)
    if group.status != "PLACED":
        group.status = "REVOKED"
        group.revoked_at = current
        session.commit()
        session.refresh(group)
    return _to_public_group(session, group)


def preview_group_order(
    session: Session,
    host_user: AuthenticatedUser,
    group_id: str,
    *,
    delivery_address: str | None = None,
    now: datetime | None = None,
) -> GroupOrderPreviewOut:
    settings = get_settings()
    current = _ensure_utc(now) if now is not None else datetime.now(UTC)
    group = _load_group_for_host(session, host_user, group_id)
    _assert_group_open(group, now=current)

    if not group.items or group.restaurant_id is None:
        raise AppError(
            code="GROUP_EMPTY",
            message="Add at least one item before previewing this group order.",
            status_code=400,
        )

    rest = session.get(Restaurant, group.restaurant_id)
    if rest is None:
        raise AppError(code="NOT_FOUND", message="Restaurant not found.", status_code=404)

    is_open_now, open_reason = is_restaurant_open_now(
        is_open_flag=rest.is_open,
        open_hours=rest.open_hours,
        now=current,
        timezone_name=settings.timezone,
    )
    if not is_open_now:
        raise AppError(
            code="CLOSED",
            message=f"Restaurant '{rest.name}' cannot accept orders: {open_reason}",
            status_code=409,
        )

    # Aggregate quantities by dish_id for the order preview & confirmation hash.
    dish_qty: dict[str, int] = defaultdict(int)
    for item in group.items:
        dish_qty[item.dish_id] += item.quantity

    dishes = {
        d.id: d for d in session.scalars(select(Dish).where(Dish.id.in_(dish_qty.keys()))).all()
    }
    preview_items: list[PreviewLineItemOut] = []
    hash_items: list[tuple[str, int, int]] = []
    subtotal = 0
    item_count = 0
    max_prep = 1
    for dish_id, qty in sorted(dish_qty.items()):
        dish = dishes.get(dish_id)
        if dish is None:
            raise AppError(code="NOT_FOUND", message=f"Dish '{dish_id}' missing.", status_code=404)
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

    address = (
        delivery_address.strip()
        if delivery_address and delivery_address.strip()
        else (host_user.address.strip() or f"{host_user.city} Center")
    )
    delivery_fee = settings.delivery_fee_paise
    total = subtotal + delivery_fee
    profile = session.scalar(select(Profile).where(Profile.user_id == host_user.user_id))
    location = resolve_user_location(
        profile_coords=(profile.lat, profile.lng)
        if profile and profile.lat and profile.lng
        else None,
        profile_city=profile.city if profile else host_user.city,
    )
    eta_bd = compute_eta_breakdown(
        max_prep_minutes=max_prep,
        restaurant_coords=(rest.lat, rest.lng),
        user_coords=location.coords,
        minutes_per_km=settings.default_minutes_per_km,
        location_source=location.source,
        location_label=location.label,
    )
    eta_out = EtaBreakdownOut(
        eta_minutes=eta_bd.eta_minutes,
        prep_minutes=eta_bd.prep_minutes,
        distance_km=eta_bd.distance_km,
        minutes_per_km=eta_bd.minutes_per_km,
        travel_minutes=eta_bd.travel_minutes,
        location_source=eta_bd.location_source,
        location_label=eta_bd.location_label,
        summary=eta_bd.summary,
    )
    cart_hash = compute_cart_hash(
        user_id=host_user.user_id,
        restaurant_id=rest.id,
        items=hash_items,
        delivery_address=address,
    )
    conf_id = f"grpconf_{generate_raw_token()[:24]}"
    expires_at = current + timedelta(seconds=settings.confirmation_ttl_seconds)
    conf = Confirmation(
        id=conf_id,
        user_id=host_user.user_id,
        cart_hash=cart_hash,
        total_paise=total,
        expires_at=expires_at,
        created_at=current,
    )
    session.add(conf)
    session.commit()

    preview = OrderPreviewOut(
        confirmation_id=conf_id,
        expires_at=expires_at,
        restaurant_id=rest.id,
        restaurant_name=rest.name,
        delivery_address=address,
        items=preview_items,
        item_count=item_count,
        subtotal_paise=subtotal,
        delivery_fee_paise=delivery_fee,
        total_paise=total,
        eta_minutes=eta_bd.eta_minutes,
        eta_breakdown=eta_out,
        requires_high_value_confirm=total > settings.high_value_threshold_paise,
        exceeds_default_budget=total > host_user.default_budget_paise,
        warnings=[],
        safety_receipt=SafetyReceiptOut(
            diet_checked=host_user.diet,
            allergens_checked=list(host_user.allergens),
            all_passed=True,
            checks_passed=["Per-participant diet & allergen checks passed"],
            excluded=[],
        ),
    )
    return GroupOrderPreviewOut(group=_to_public_group(session, group), preview=preview)


def place_group_order(
    session: Session,
    host_user: AuthenticatedUser,
    group_id: str,
    *,
    confirmation_id: str,
    confirm_high_value: bool = False,
    delivery_address: str | None = None,
    now: datetime | None = None,
) -> GroupOrderPlaceOut:
    settings = get_settings()
    current = _ensure_utc(now) if now is not None else datetime.now(UTC)
    group = _load_group_for_host(session, host_user, group_id)
    _assert_group_open(group, now=current)

    if not group.items or group.restaurant_id is None:
        raise AppError(code="GROUP_EMPTY", message="Group order has no items.", status_code=400)

    rest = session.get(Restaurant, group.restaurant_id)
    if rest is None:
        raise AppError(code="NOT_FOUND", message="Restaurant not found.", status_code=404)
    is_open_now, open_reason = is_restaurant_open_now(
        is_open_flag=rest.is_open,
        open_hours=rest.open_hours,
        now=current,
        timezone_name=settings.timezone,
    )
    if not is_open_now:
        raise AppError(
            code="CLOSED",
            message=f"Restaurant '{rest.name}' cannot accept orders: {open_reason}",
            status_code=409,
        )

    dish_qty: dict[str, int] = defaultdict(int)
    for item in group.items:
        dish_qty[item.dish_id] += item.quantity
    dishes = {
        d.id: d for d in session.scalars(select(Dish).where(Dish.id.in_(dish_qty.keys()))).all()
    }
    hash_items: list[tuple[str, int, int]] = []
    subtotal = 0
    max_prep = 1
    for dish_id, qty in sorted(dish_qty.items()):
        dish = dishes[dish_id]
        subtotal += dish.price_paise * qty
        max_prep = max(max_prep, dish.prep_minutes)
        hash_items.append((dish.id, qty, dish.price_paise))

    address = (
        delivery_address.strip()
        if delivery_address and delivery_address.strip()
        else (host_user.address.strip() or f"{host_user.city} Center")
    )
    delivery_fee = settings.delivery_fee_paise
    total = subtotal + delivery_fee
    if total > settings.high_value_threshold_paise and not confirm_high_value:
        raise AppError(
            code="HIGH_VALUE_CONFIRM_REQUIRED",
            message="Order exceeds ₹2,000 and requires explicit high-value confirmation.",
            status_code=400,
        )

    cart_hash = compute_cart_hash(
        user_id=host_user.user_id,
        restaurant_id=rest.id,
        items=hash_items,
        delivery_address=address,
    )
    upd = session.execute(
        update(Confirmation)
        .where(
            Confirmation.id == confirmation_id,
            Confirmation.user_id == host_user.user_id,
            Confirmation.used_at.is_(None),
            Confirmation.expires_at > current,
            Confirmation.cart_hash == cart_hash,
        )
        .values(used_at=current)
    )
    if (getattr(upd, "rowcount", 0) or 0) != 1:
        raise AppError(
            code="CONFIRMATION_INVALID",
            message="Confirmation is invalid, expired, used, or the group order changed.",
            status_code=409,
        )

    profile = session.scalar(select(Profile).where(Profile.user_id == host_user.user_id))
    location = resolve_user_location(
        profile_coords=(profile.lat, profile.lng)
        if profile and profile.lat and profile.lng
        else None,
        profile_city=profile.city if profile else host_user.city,
    )
    eta_bd = compute_eta_breakdown(
        max_prep_minutes=max_prep,
        restaurant_coords=(rest.lat, rest.lng),
        user_coords=location.coords,
        minutes_per_km=settings.default_minutes_per_km,
        location_source=location.source,
        location_label=location.label,
    )
    order = Order(
        id=str(uuid4()),
        user_id=host_user.user_id,
        restaurant_id=rest.id,
        confirmation_id=confirmation_id,
        status="PLACED",
        delivery_address=address,
        subtotal_paise=subtotal,
        delivery_fee_paise=delivery_fee,
        total_paise=total,
        eta_minutes=eta_bd.eta_minutes,
        high_value_confirmed=confirm_high_value,
        placed_at=current,
        updated_at=current,
    )
    session.add(order)
    session.flush()
    for dish_id, qty in sorted(dish_qty.items()):
        dish = dishes[dish_id]
        session.add(
            OrderItem(
                id=str(uuid4()),
                order_id=order.id,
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
            order_id=order.id,
            status="PLACED",
            note="Group order placed by host",
            occurred_at=current,
        )
    )
    group.status = "PLACED"
    group.order_id = order.id
    session.commit()
    session.refresh(order)
    session.refresh(group)

    order_out: OrderOut = _build_order_out(session, order, now=current, restaurant_name=rest.name)
    return GroupOrderPlaceOut(group=_to_public_group(session, group), order=order_out)
