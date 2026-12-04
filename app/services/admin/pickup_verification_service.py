"""首页门店自提快速核销舱：轻量列表（订阅自提 + 单次零售自提，不构建完整配送大表）。"""

from __future__ import annotations

from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.constants import STUB_MEMBER_NAME
from app.core.delivery_calendar import is_subscription_delivery_day
from app.models.member import Member
from app.models.menu_dish import MenuDish
from app.models.single_meal_order import SingleMealOrder
from app.services.admin.menu_day_stock_service import SINGLE_RETAIL_INVENTORY_EXCLUDED_FULFILLMENT
from app.schemas.admin import (
    PickupVerificationListOut,
    PickupVerificationRetailRowOut,
    PickupVerificationSubscriptionRowOut,
)
from app.models.enums import MealPeriod
from app.services.delivery.courier_service import (
    eligible_members_for_store_pickup,
    extra_delivered_ineligible_subscribers,
)
from app.services.dinner.eligibility import eligible_members_for_dinner_store_pickup
from app.services.delivery.delivery_sheet_meal_units_service import DeliverySheetMealUnitsContext
from app.services.delivery.delivery_sheet_push_snapshot_service import DeliverySheetDaySnapshots
from app.services.delivery.delivery_sheet_service import _store_delivered_member_ids_on_date


def _retail_member_display_name(member: Member | None) -> str:
    """与订单管理单次零售列表一致：档案非占位时用 members.name。"""
    profile = ((member.name or "").strip() if member else "") or ""
    if profile and profile != STUB_MEMBER_NAME:
        return profile
    return profile


def _subscription_pickup_rows(
    db: Session,
    *,
    store_id: int,
    delivery_date: date,
    meal_period: str = MealPeriod.LUNCH.value,
) -> list[PickupVerificationSubscriptionRowOut]:
    """订阅门店自提会员：复用大表同源 eligible + 已扣次补录，但不构建到家分组。"""
    if not is_subscription_delivery_day(delivery_date):
        return []

    sid = int(store_id)
    d = delivery_date
    period = (meal_period or MealPeriod.LUNCH.value).strip().lower()
    if period == MealPeriod.DINNER.value:
        pu_members, _pu_defaults = eligible_members_for_dinner_store_pickup(
            db, delivery_date=d, store_id=sid
        )
    else:
        pu_members, _pu_defaults = eligible_members_for_store_pickup(
            db, delivery_date=d, store_id=sid
        )
    day_delivered_ids = _store_delivered_member_ids_on_date(
        db, store_id=sid, delivery_date=d, meal_period=period
    )
    _ex_h, _ex_dh, ex_pu, _ex_pud = extra_delivered_ineligible_subscribers(
        db,
        delivery_date=d,
        already_home=set(),
        already_pickup={int(m.id) for m in pu_members},
        delivery_region_id=None,
        store_id=sid,
        day_delivered_member_ids=day_delivered_ids,
    )
    all_pu = list(pu_members) + list(ex_pu)
    day_snap = DeliverySheetDaySnapshots.load(
        db, store_id=sid, delivery_date=d, meal_period=period
    )
    units_ctx = DeliverySheetMealUnitsContext.from_day_snapshots(day_snap, db=db)

    from app.services.meal_period.balance import balance_quota_for_sheet_period
    from app.services.meal_period.units import load_dinner_meal_period_states_map

    dinner_state_map = {}
    if period == MealPeriod.DINNER.value and all_pu:
        dinner_state_map = load_dinner_meal_period_states_map(db, [int(m.id) for m in all_pu])

    rows: list[PickupVerificationSubscriptionRowOut] = []
    for mem in sorted(all_pu, key=lambda x: (x.id in day_delivered_ids, (x.phone or ""))):
        bal, quota = balance_quota_for_sheet_period(
            mem,
            meal_period=period,
            state_row=dinner_state_map.get(int(mem.id)),
        )
        rows.append(
            PickupVerificationSubscriptionRowOut(
                member_id=int(mem.id),
                plan_type=(mem.plan_type or "").strip() or None,
                name=(mem.name or "").strip(),
                phone=(mem.phone or "").strip(),
                daily_meal_units=units_ctx.units_for(mem),
                balance=bal,
                meal_quota_total=quota,
                is_delivered=int(mem.id) in day_delivered_ids,
            )
        )
    return rows


def _retail_pickup_rows(
    db: Session,
    *,
    store_id: int,
    delivery_date: date,
    meal_period: str,
) -> list[PickupVerificationRetailRowOut]:
    """单次零售门店自提：按订单上的餐段过滤，不含分页 count 与地址加载。"""
    from app.services.meal_period.normalize import normalize_meal_period

    period = normalize_meal_period(meal_period)
    stmt = (
        select(SingleMealOrder, Member, MenuDish)
        .join(Member, Member.id == SingleMealOrder.member_id)
        .outerjoin(MenuDish, MenuDish.id == SingleMealOrder.dish_id)
        .where(
            SingleMealOrder.store_id == int(store_id),
            SingleMealOrder.delivery_date == delivery_date,
            SingleMealOrder.meal_period == period,
            SingleMealOrder.store_pickup.is_(True),
            SingleMealOrder.pay_status == "已支付",
            SingleMealOrder.fulfillment_status.notin_(SINGLE_RETAIL_INVENTORY_EXCLUDED_FULFILLMENT),
        )
    )
    rows: list[PickupVerificationRetailRowOut] = []
    for order, member, dish in db.execute(stmt).all():
        f = str(order.fulfillment_status or "").strip().lower()
        rows.append(
            PickupVerificationRetailRowOut(
                order_id=int(order.id),
                name=_retail_member_display_name(member),
                phone=(member.phone or "").strip(),
                dish_title=((dish.name if dish else (order.dish_name or "")) or "").strip() or "餐品",
                quantity=max(1, int(order.quantity or 1)),
                is_delivered=f == "delivered",
            )
        )
    rows.sort(key=lambda r: (r.is_delivered, r.phone))
    return rows


def _dinner_subscription_pickup_rows(
    db: Session,
    *,
    store_id: int,
    delivery_date: date,
) -> list[PickupVerificationSubscriptionRowOut]:
    """晚餐订阅门店自提。次数和已核销都只看晚餐，不读午餐余额。"""
    from app.services.delivery.delivery_sheet_meal_units_service import DeliverySheetMealUnitsContext
    from app.services.delivery.delivery_sheet_push_snapshot_service import DeliverySheetDaySnapshots
    from app.services.dinner.eligibility import eligible_members_for_dinner_store_pickup
    from app.services.meal_period.balance import dinner_balance_and_quota
    from app.services.meal_period.units import load_dinner_meal_period_states_map

    if not is_subscription_delivery_day(delivery_date):
        return []

    sid = int(store_id)
    d = delivery_date
    pu_members, _pu_defaults = eligible_members_for_dinner_store_pickup(
        db, delivery_date=d, store_id=sid
    )
    day_delivered_ids = _store_delivered_member_ids_on_date(
        db, store_id=sid, delivery_date=d, meal_period="dinner"
    )
    _ex_h, _ex_dh, ex_pu, _ex_pud = extra_delivered_ineligible_subscribers(
        db,
        delivery_date=d,
        already_home=set(),
        already_pickup={int(m.id) for m in pu_members},
        delivery_region_id=None,
        store_id=sid,
        day_delivered_member_ids=day_delivered_ids,
    )
    all_pu = list(pu_members) + list(ex_pu)
    day_snap = DeliverySheetDaySnapshots.load(
        db, store_id=sid, delivery_date=d, meal_period="dinner"
    )
    units_ctx = DeliverySheetMealUnitsContext.from_day_snapshots(day_snap, db=db)
    state_map = load_dinner_meal_period_states_map(db, [int(m.id) for m in all_pu])

    rows: list[PickupVerificationSubscriptionRowOut] = []
    for mem in sorted(all_pu, key=lambda x: (x.id in day_delivered_ids, (x.phone or ""))):
        bal, quota = dinner_balance_and_quota(state_map.get(int(mem.id)))
        rows.append(
            PickupVerificationSubscriptionRowOut(
                member_id=int(mem.id),
                plan_type=(mem.plan_type or "").strip() or None,
                name=(mem.name or "").strip(),
                phone=(mem.phone or "").strip(),
                daily_meal_units=units_ctx.units_for(mem),
                balance=bal,
                meal_quota_total=quota,
                is_delivered=int(mem.id) in day_delivered_ids,
            )
        )
    return rows


def list_pickup_verification_panel(
    db: Session,
    *,
    store_id: int,
    delivery_date: date,
    meal_period: str = "lunch",
) -> PickupVerificationListOut:
<<<<<<< HEAD
    """首页核销舱：午餐订阅自提看午餐次数，晚餐订阅自提看晚餐次数。两边都含对应餐段的零售自提。"""
    from app.models.enums import MealPeriod
    from app.services.meal_period.normalize import normalize_meal_period

    period = normalize_meal_period(meal_period)
    sub_rows = (
        _subscription_pickup_rows(db, store_id=store_id, delivery_date=delivery_date)
        if period == MealPeriod.LUNCH.value
        else _dinner_subscription_pickup_rows(
            db, store_id=store_id, delivery_date=delivery_date
        )
=======
    """首页核销舱：午餐/晚餐各含本餐段订阅自提 + 同餐段零售自提。"""
    from app.services.meal_period.normalize import normalize_meal_period

    period = normalize_meal_period(meal_period)
    sub_rows = _subscription_pickup_rows(
        db, store_id=store_id, delivery_date=delivery_date, meal_period=period
>>>>>>> fdbe50f0bef0f18bb3d64c21906b699d3f6d3c76
    )
    retail_rows = _retail_pickup_rows(
        db, store_id=store_id, delivery_date=delivery_date, meal_period=period
    )
    combined = [*sub_rows, *retail_rows]

    def _row_pending_units(row: PickupVerificationSubscriptionRowOut | PickupVerificationRetailRowOut) -> int:
        if row.is_delivered:
            return 0
        if isinstance(row, PickupVerificationRetailRowOut):
            return max(1, int(row.quantity))
        return max(1, int(row.daily_meal_units))

    pending = sum(_row_pending_units(r) for r in combined)
    return PickupVerificationListOut(
        delivery_date=delivery_date,
        pending_count=pending,
        rows=combined,
    )
