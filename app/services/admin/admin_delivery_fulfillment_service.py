"""管理端代标记：配送到家 / 门店自提「订阅日」扣次 + delivery_logs，不产生骑手待结算。"""

from datetime import date

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.delivery_calendar import is_subscription_delivery_day
from app.core.timeutil import today_shanghai
from app.models.balance_log import BalanceLog
from app.models.delivery_log import DeliveryLog
from app.models.enums import BalanceReason, DeliveryStatus, MealPeriod
from app.models.member import Member
from app.services.delivery.courier_service import eligible_members_for_delivery, eligible_members_for_store_pickup
from app.services.member.leave import is_absent_on_delivery_date
from app.services.meal_period.leave import is_absent_on_delivery_date_for_period
from app.services.meal_period.units import effective_daily_meal_units_for_period
from app.services.member.member_service import effective_daily_meal_units


def _normalize_meal_period(meal_period: str | None) -> str:
    """履约餐段：默认 lunch，与历史 delivery_logs 一致。"""
    p = (meal_period or MealPeriod.LUNCH.value).strip().lower()
    return MealPeriod.DINNER.value if p == MealPeriod.DINNER.value else MealPeriod.LUNCH.value


def _eligible_ids_home(
    db: Session,
    d: date,
    *,
    store_id: int,
    meal_period: str = MealPeriod.LUNCH.value,
) -> set[int]:
    period = _normalize_meal_period(meal_period)
    if period == MealPeriod.DINNER.value:
        from app.services.dinner.eligibility import eligible_members_for_dinner_delivery

        members, _ = eligible_members_for_dinner_delivery(
            db, delivery_date=d, delivery_region_id=None, store_id=int(store_id)
        )
    else:
        members, _ = eligible_members_for_delivery(
            db, delivery_date=d, delivery_region_id=None, store_id=int(store_id)
        )
    return {int(m.id) for m in members}


def _eligible_ids_pickup(
    db: Session,
    d: date,
    *,
    store_id: int,
    meal_period: str = MealPeriod.LUNCH.value,
) -> set[int]:
    period = _normalize_meal_period(meal_period)
    if period == MealPeriod.DINNER.value:
        from app.services.dinner.eligibility import eligible_members_for_dinner_store_pickup

        members, _ = eligible_members_for_dinner_store_pickup(
            db, delivery_date=d, store_id=int(store_id)
        )
    else:
<<<<<<< HEAD
        members, _ = eligible_members_for_store_pickup(
            db, delivery_date=d, store_id=int(store_id)
        )
=======
        members, _ = eligible_members_for_store_pickup(db, delivery_date=d, store_id=int(store_id))
>>>>>>> fdbe50f0bef0f18bb3d64c21906b699d3f6d3c76
    return {int(m.id) for m in members}


def _subscription_fulfilled_apply(
    db: Session,
    *,
    member_id: int,
    delivery_date: date,
    operator_tag: str,
    kind: str,
    ok_ids: set[int],
    meal_period: str = MealPeriod.LUNCH.value,
) -> tuple[Member, int] | None:
    """与 ``admin_mark_subscription_fulfilled`` 相同业务规则；不落库事务（由调用方 commit）。

    返回 ``(member, balance_before)`` 表示本次实际扣次，供 commit 后异步发续费提醒；已送达幂等跳过则返回 None。
    """
    if kind not in ("home", "pickup"):
        raise HTTPException(status_code=400, detail="类型无效")
    period = _normalize_meal_period(meal_period)
<<<<<<< HEAD
=======

>>>>>>> fdbe50f0bef0f18bb3d64c21906b699d3f6d3c76
    d = delivery_date
    today = today_shanghai()
    if int(member_id) not in ok_ids:
        raise HTTPException(
            status_code=400,
            detail="该会员不在当日大表名单内或不符合条件（请假/余额/起送日/非配送日等）",
        )

    member = db.execute(select(Member).where(Member.id == member_id).with_for_update()).scalar_one_or_none()
    if not member or member.deleted_at is not None:
        raise HTTPException(status_code=404, detail="用户不存在")
    if bool(member.store_pickup) != (kind == "pickup"):
        raise HTTPException(
            status_code=400,
            detail="会员履约方式与标记类型不一致",
        )

    if period == MealPeriod.DINNER.value:
        deduct = effective_daily_meal_units_for_period(db, member, period)
        absent = is_absent_on_delivery_date_for_period(
            db, member, d, meal_period=period, today=today
        )
        from app.services.meal_period.balance import deduct_dinner_balance, dinner_balance_and_quota
        from app.models.member_meal_period_state import MemberMealPeriodState

        state_row = db.get(
            MemberMealPeriodState,
            {"member_id": int(member.id), "meal_period": MealPeriod.DINNER.value},
        )
        d_bal, _ = dinner_balance_and_quota(state_row)
        if not member.is_active or d_bal <= 0:
            raise HTTPException(status_code=400, detail="用户未激活或晚餐次数不足")
        if d_bal < deduct:
            raise HTTPException(status_code=400, detail="晚餐次数不足，无法满足当日份数扣减")
    else:
        deduct = effective_daily_meal_units(member)
        absent = is_absent_on_delivery_date(member, d, today=today)
        if not member.is_active or member.balance <= 0:
            raise HTTPException(status_code=400, detail="用户未激活或次数不足")
        if member.balance < deduct:
            raise HTTPException(status_code=400, detail="次数不足，无法满足当日份数扣减")
    if absent:
        raise HTTPException(status_code=400, detail="该日用户请假，无法确认")
    if member.delivery_start_date is not None and d < member.delivery_start_date:
        raise HTTPException(status_code=400, detail="未到约定的开始配送日，无法确认")
    if not is_subscription_delivery_day(d):
        raise HTTPException(status_code=400, detail="该日为周日或法定节假日，订阅配送不履约")

    # 按餐段隔离 delivery_logs，同会员同日午/晚可各扣一次
    log = db.execute(
        select(DeliveryLog)
        .where(
            DeliveryLog.member_id == member_id,
            DeliveryLog.delivery_date == d,
            DeliveryLog.meal_period == period,
        )
        .with_for_update()
    ).scalar_one_or_none()

    if log and log.status == DeliveryStatus.DELIVERED.value:
        return None
    if log and log.status == DeliveryStatus.LEAVE.value:
        raise HTTPException(status_code=400, detail="该日记录为请假状态")

    op_tag = (operator_tag or "admin:unknown").strip()[:50]

    if not log:
        log = DeliveryLog(
            member_id=member_id,
            delivery_date=d,
            meal_period=period,
            status=DeliveryStatus.DELIVERED.value,
            courier_id=None,
        )
        db.add(log)
    else:
        log.status = DeliveryStatus.DELIVERED.value
        log.courier_id = None

    if period == MealPeriod.DINNER.value:
        from app.services.meal_period.balance import deduct_dinner_balance

        balance_before = deduct_dinner_balance(
            db, member, deduct=deduct, operator=op_tag, reason=BalanceReason.DELIVERY
        )
    else:
        member.balance -= deduct
        balance_before = int(member.balance) + int(deduct)
        from app.services.meal_period.balance import sync_member_is_active_from_period_balances

        sync_member_is_active_from_period_balances(db, member)
        db.add(
            BalanceLog(
                member_id=member_id,
                meal_period=MealPeriod.LUNCH.value,
                change=-deduct,
                reason=BalanceReason.DELIVERY.value,
                operator=op_tag,
                detail=None,
            )
        )
        # 全餐「与午餐一起配送」：独立副作用，失败不回滚上面的午餐扣次
        from app.services.meal_period.combo_with_lunch import try_apply_dinner_deduction_with_lunch

        try_apply_dinner_deduction_with_lunch(
            db, member, delivery_date=d, operator=op_tag
        )
    return member, balance_before


def admin_mark_subscription_fulfilled(
    db: Session,
    *,
    member_id: int,
    delivery_date: date,
    admin_username: str,
    kind: str,
    store_id: int,
    meal_period: str = MealPeriod.LUNCH.value,
) -> None:
    """
    kind: ``"home"`` 配送到家 / ``"pickup"`` 门店自提。
    meal_period: ``lunch``（默认）/ ``dinner``（晚餐大表人工标记）。
    """
    d = delivery_date
    period = _normalize_meal_period(meal_period)
    if kind == "home":
        ok_ids = _eligible_ids_home(db, d, store_id=int(store_id), meal_period=period)
    else:
        ok_ids = _eligible_ids_pickup(db, d, store_id=int(store_id), meal_period=period)
    op = (admin_username or "admin").strip()[:44]
    op_tag = f"admin:{op}"[:50]
    renew = _subscription_fulfilled_apply(
        db,
        member_id=member_id,
        delivery_date=d,
        operator_tag=op_tag,
        kind=kind,
        ok_ids=ok_ids,
        meal_period=period,
    )
    db.commit()
    if renew is not None:
        from app.services.member.member_renew_subscribe_service import try_send_renew_remind_after_balance_change

        try_send_renew_remind_after_balance_change(
            db, renew[0], balance_before=renew[1], meal_period=period
        )
        if db.new or db.dirty or db.deleted:
            db.commit()


def subscription_fulfilled_try_sf_home_no_commit(
    db: Session,
    *,
    member_id: int,
    delivery_date: date,
    operator_tag: str = "sf:order_complete",
    store_id: int | None = None,
    extra_ok_member_ids: set[int] | frozenset[int] | None = None,
    ok_ids: set[int] | None = None,
    meal_period: str = MealPeriod.LUNCH.value,
) -> tuple[Member, int] | None:
    """
    顺丰自动履约（到家）：与智能配送大表标记送达口径一致；
    operator 默认为 ``sf:order_complete``（订单完成）；配送状态推送妥投为 ``sf:delivery_status``；不产生独立 commit。

    ``extra_ok_member_ids``：推单快照中已锁定的会员，即使当前 SQL 应送名单未命中也允许扣次（顺丰已妥投）。
    """
    d = delivery_date
    from app.core.tenant_scope import require_store_id_for_service

    period = _normalize_meal_period(meal_period)
    sid = require_store_id_for_service(store_id, operation="订阅履约扣次")
    effective_ok_ids = ok_ids if ok_ids is not None else _eligible_ids_home(
        db, d, store_id=sid, meal_period=period
    )
    if extra_ok_member_ids:
        effective_ok_ids = set(effective_ok_ids) | {int(x) for x in extra_ok_member_ids}
    tag = (operator_tag or "sf:order_complete").strip()[:50] or "sf:order_complete"
    return _subscription_fulfilled_apply(
        db,
        member_id=member_id,
        delivery_date=d,
        operator_tag=tag,
        kind="home",
        ok_ids=effective_ok_ids,
        meal_period=period,
    )


def admin_reinstate_member_to_delivery_sheet(
    db: Session,
    *,
    phone: str,
    store_id: int,
    delivery_date: date | None = None,
    meal_period: str = MealPeriod.LUNCH.value,
    operator: str | None = None,
    ip_address: str | None = None,
) -> dict[str, object]:
    """
    管理端极端补送：推单冻结日后将会员补进当日配送大表快照。
    用于「推单时请假 → 后取消请假」等默认不加回场景。
    """
    from app.core.delivery_calendar import is_subscription_delivery_day
    from app.services.delivery.delivery_sheet_push_snapshot_service import (
        apply_admin_reinstate_member_to_frozen_delivery_sheet,
    )
    from app.services.dinner.schedule import member_on_dinner_delivery_schedule
    from app.services.meal_period.lunch_schedule import member_on_lunch_delivery_schedule
    from app.services.member.member_operation_log_service import (
        OP_ADMIN_REINSTATE_DELIVERY_SHEET,
        record_member_operation,
    )

    p = (phone or "").strip()
    if not p:
        raise HTTPException(status_code=400, detail="请填写手机号")
    m = db.scalar(
        select(Member).where(
            Member.phone == p,
            Member.store_id == int(store_id),
            Member.deleted_at.is_(None),
        )
    )
    if not m:
        raise HTTPException(status_code=404, detail="用户不存在")

    period = _normalize_meal_period(meal_period)
    d = delivery_date or today_shanghai()
    if not is_subscription_delivery_day(d):
        raise HTTPException(status_code=400, detail="该日非订阅配送业务日，无法补进大表")
    if not bool(m.is_active):
        raise HTTPException(status_code=400, detail="会员未激活，无法补进大表")
    if bool(m.store_pickup):
        raise HTTPException(status_code=400, detail="门店自提会员请走自提名单，无需补进到家大表")
    from app.services.member.member_delivery_state_service import pause_blocks_delivery_date

    if pause_blocks_delivery_date(m, d):
        raise HTTPException(status_code=400, detail="会员已暂停配送，无法补进大表")

    today = today_shanghai()
    if is_absent_on_delivery_date_for_period(
        db, m, d, meal_period=period, today=today
    ):
        raise HTTPException(
            status_code=400,
            detail="该会员当日仍请假中，请先取消请假后再补进大表",
        )

    on_schedule = (
        member_on_dinner_delivery_schedule(db, m, delivery_date=d, today=today)
        if period == MealPeriod.DINNER.value
        else member_on_lunch_delivery_schedule(db, m, delivery_date=d, today=today)
    )
    if not on_schedule:
        raise HTTPException(
            status_code=400,
            detail="该会员当日不符合订阅配送条件（余额/起送日/餐段资格等）",
        )

    ok = apply_admin_reinstate_member_to_frozen_delivery_sheet(
        db,
        store_id=int(store_id),
        delivery_date=d,
        member_id=int(m.id),
        meal_period=period,
    )
    if not ok:
        raise HTTPException(
            status_code=400,
            detail="当日尚未推单冻结，或缺少份数快照；推单前大表已实时反映取消请假，无需补进",
        )

    period_cn = "晚餐" if period == MealPeriod.DINNER.value else "午餐"
    record_member_operation(
        db,
        member_id=int(m.id),
        operation_type=OP_ADMIN_REINSTATE_DELIVERY_SHEET,
        summary=f"补进{period_cn}配送大表：{d.isoformat()}",
        before={},
        after={"delivery_date": d.isoformat(), "meal_period": period},
        ip_address=ip_address,
        source="admin",
        operator=(f"admin:{operator}" if operator else None),
    )
    db.commit()
    return {
        "member_id": int(m.id),
        "phone": str(m.phone or ""),
        "name": str(m.name or ""),
        "delivery_date": d.isoformat(),
        "meal_period": period,
    }
