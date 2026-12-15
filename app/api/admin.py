from datetime import date
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from sqlalchemy.orm import Session
from fastapi.responses import Response as PlainResponse

from app.core.admin_access import require_member_in_admin_store, require_sf_push_in_admin_tenant
from app.core.deps import (
    ADMIN_ACCOUNT_DELIVERY,
    ADMIN_ACCOUNT_SUPPORT,
    ADMIN_ACCOUNT_SYSTEM,
    ROLE_ADMIN,
    ROLE_ADMIN_DELIVERY,
    ROLE_ADMIN_SUPPORT,
    ROLE_ADMIN_SYSTEM,
    SessionDep,
    admin_full_subject,
    admin_or_delivery_staff_subject,
    admin_staff_subject,
    issue_admin_token,
    require_admin_tenant_id,
    require_admin_tenant_store,
)
from app.models.member import Member
from app.models.enums import PlanType
from app.core.config import get_settings
from app.core.limiter import limiter
from app.core.timeutil import today_shanghai
from app.schemas.member_address import MemberAddressCreateIn, MemberAddressUpdateIn
from app.schemas.single_meal_order import AdminSingleMealOrderCreateIn
from app.schemas.admin import (
    AdminAddressIn,
    AdminDeliveryMarkIn,
    AdminLoginIn,
    AdminMemberLeaveIn,
    AdminDeliverySheetReinstateIn,
    AdminMemberPatchIn,
    CardOrderCreateIn,
    CardOrderPatchIn,
    CategoryCreateIn,
    CategoryPatchIn,
    DishUpsertIn,
    MenuScheduleAssignIn,
    RechargeIn,
    SettingsIn,
    StoreConfigUpdateIn,
    TenantPayConfigPatchIn,
    SingleMealAssignCourierIn,
    SingleMealOrderIdsIn,
    SingleMealSfBatchDispatchIn,
    SingleMealBatchAssignCourierIn,
    SingleMealCancelIn,
    SingleMealBatchCancelIn,
    SingleMealPatchIn,
    WeeklySlotAssignIn,
    MenuDayTotalStockIn,
    AdminDashboardSummaryApiOut,
    AdminKitchenPlanUpsertIn,
    DayStockAdjustmentCreateIn,
    DayStockBreakdownOut,
    SfSameCityPreviewOut,
    SfSameCityPushIn,
    SfSameCityPushOut,
    SfSameCityPushMonitorRow,
    SfSameCityPushRetryOut,
    SfSameCityPushStatsOut,
    SfSameCityCancelIn,
    SfSameCityCancelOut,
    AdminSystemNotificationListOut,
    AdminSystemNotificationOut,
    PendingMealUnitsApplyOut,
    PendingMealUnitsStatusOut,
    MemberMembershipRefundConfirmIn,
    MemberMealCompensationIn,
)
from app.schemas.common import AdminLoginTokenOut, AdminStoreBrandingOut, AdminTenantSubscriptionOut
from app.core.tenant_subscription import build_tenant_subscription_out
from app.models.tenant import Tenant
from app.services.admin.admin_service import (
    admin_delete_member,
    admin_login_user,
    admin_weekly_menu_preview,
    assign_menu_schedule,
    assign_weekly_menu_slot,
    set_weekly_slot_menu_total_stock,
    build_admin_display_name_map,
    create_category_admin,
    delete_category_admin,
    patch_category_admin,
    dashboard_meal_summary,
    delete_dish,
    get_dish_admin,
    list_categories_admin,
    list_dishes_admin,
    list_members_paged,
    member_analytics_summary,
    member_list_overview_counts,
    update_settings,
    upsert_dish,
)
from app.services.delivery.sf_order_fulfillment_service import (
    admin_apply_sf_fulfillment_for_push_id,
    bulk_admin_resync_subscription_fulfilled_from_sf_monitor_for_delivery_day,
    count_sf_same_city_pushes_for_delivery_date,
    list_sf_same_city_pushes_for_monitor,
    list_sf_same_city_pushes_for_monitor_export,
)
from app.services.delivery.sf_same_city_service import (
    _build_sf_same_city_preview_bundle,
    cancel_sf_same_city_push,
    preview_sf_dinner_same_city,
    preview_sf_same_city,
    push_sf_dinner_same_city,
    push_sf_dinner_same_city_instant,
    push_sf_same_city,
    push_sf_same_city_instant,
    push_single_meal_retail_to_sf,
    retry_sf_same_city_push_by_id,
)
from app.services.shared.store_config_service import get_store_config, update_store_config
from app.services.shared.tenant_integration_service import (
    get_tenant_pay_config_out,
    patch_tenant_pay_config,
)
from app.services.delivery.delivery_sheet_service import build_delivery_sheet
from app.services.admin.pickup_verification_service import list_pickup_verification_panel
from app.services.admin.admin_delivery_fulfillment_service import (
    admin_mark_subscription_fulfilled,
    admin_reinstate_member_to_delivery_sheet,
)
from app.services.admin.member_delivery_deduction_service import list_member_delivered_dates_admin
from app.services.member.member_address_service import create_address, list_addresses, update_address
from app.services.member.member_operation_log_service import (
    list_member_operations,
    operation_log_to_dict,
)
from app.services.member.member_service import (
    admin_member_leave,
    admin_patch_member_profile,
    admin_update_member_address,
)
from app.services.order.single_meal_order_service import (
    admin_assign_courier_single_meal_order,
    admin_cancel_single_meal_order,
    admin_resync_single_meal_delivered_from_sf_monitor,
    admin_resync_single_meal_from_sf_monitor,
    admin_wechat_refund_single_meal_order,
    bulk_admin_assign_courier_single_meal_orders,
    bulk_admin_cancel_single_meal_orders,
    bulk_admin_mark_single_meal_orders_delivered,
    bulk_admin_resync_single_meal_from_sf_monitor_for_delivery_day,
    bulk_push_single_meal_retail_to_sf,
    create_admin_single_meal_order,
    diagnose_single_meal_sf_sync,
    list_admin_store_single_meal_orders_by_delivery_day,
    summarize_admin_store_single_meal_orders_by_delivery_day,
    admin_mark_single_meal_order_delivered,
    admin_update_single_meal_order,
    get_admin_single_meal_order_list_out,
    sync_single_meal_from_wechat_admin_or_raise,
)
from app.services.member.member_card_order_service import (
    create_card_order,
    delete_card_order,
    list_card_orders_paged,
    list_mall_template_card_orders_for_order_day,
    update_card_order,
)
from app.services.client.member_card_pay_service import (
    admin_wechat_refund_member_card_order,
    sync_member_card_from_wechat_admin_or_raise,
)
from app.services.admin.finance_received_service import (
    _parse_calendar_date,
    finance_paid_card_orders_for_day,
    finance_received_day_window,
    finance_received_month_window,
    finance_received_summary,
    finance_retail_sku_revenue,
)
from app.services.admin.member_membership_refund_service import (
    member_membership_refund_confirm,
    member_membership_refund_preview,
)
from app.services.admin.member_meal_compensation_service import admin_member_meal_compensation
from app.services.admin.admin_system_notification_service import (
    acknowledge_admin_system_notification,
    admin_system_notification_to_dict,
    apply_pending_meal_units_from_notification,
    count_unacknowledged_admin_system_notifications,
    list_admin_system_notifications,
    pending_meal_units_status_for_store,
    upsert_sf_push_batch_notification,
)
from app.integrations.wechat_pay_v2 import WeChatPayV2Error, resolve_request_client_ip
from app.utils.response import dump_model, page_response, success

router = APIRouter(prefix="/admin", tags=["管理端"])


def _normalize_sf_monitor_create_status(raw: str | None) -> str | None:
    if raw is None:
        return None
    s = raw.strip().lower()
    if not s or s == "all":
        return None
    if s in ("ok", "success"):
        return "ok"
    if s in ("fail", "failed"):
        return "fail"
    if s in ("cancelled", "canceled"):
        return "cancelled"
    raise HTTPException(
        status_code=400, detail="sf_create_status 仅支持 ok、fail、cancelled 或留空（全部）"
    )


def _normalize_sf_monitor_push_kind(raw: str | None) -> str | None:
    if raw is None:
        return None
    s = raw.strip()
    if not s or s.lower() == "all":
        return None
    if s == "delivery_sheet":
        return "delivery_sheet"
    if s == "dinner_delivery_sheet":
        return "dinner_delivery_sheet"
    if s == "single_meal_retail":
        return "single_meal_retail"
    raise HTTPException(
        status_code=400,
        detail="push_kind 仅支持 delivery_sheet、dinner_delivery_sheet、single_meal_retail 或留空",
    )


def _normalize_sf_monitor_meal_period(raw: str | None) -> str | None:
    if raw is None:
        return None
    s = raw.strip().lower()
    if not s or s == "all":
        return None
    if s in ("lunch", "dinner"):
        return s
    raise HTTPException(
        status_code=400,
        detail="meal_period 仅支持 lunch、dinner 或留空（全部）",
    )


def _admin_store_branding_out(
    db: Session, *, admin_username: str, store_id: int
) -> AdminStoreBrandingOut:
    """侧栏门店品牌（与 GET /store-branding 同源）。"""
    tid, resolved_store_id = require_admin_tenant_store(
        db, admin_username=admin_username, store_id=store_id
    )
    cfg = get_store_config(db, store_id=resolved_store_id)
    store_name = (cfg.store_name or "").strip()
    if not store_name:
        tenant = db.get(Tenant, tid)
        store_name = (tenant.name or "").strip() if tenant else ""
    return AdminStoreBrandingOut(
        store_name=store_name or None,
        store_logo_url=(cfg.store_logo_url or "").strip() or None,
        tenant_id=int(tid),
    )


@router.post("/login")
@limiter.limit("30/minute")
def login(request: Request, body: AdminLoginIn, db: SessionDep):
    u = admin_login_user(db, body.username, body.password)
    role_raw = (getattr(u, "role", None) or "").strip().lower()
    if role_raw == ADMIN_ACCOUNT_DELIVERY:
        kind = "delivery"
        jwt_role = ROLE_ADMIN_DELIVERY
    elif role_raw == ADMIN_ACCOUNT_SUPPORT:
        kind = "support"
        jwt_role = ROLE_ADMIN_SUPPORT
    elif role_raw == ADMIN_ACCOUNT_SYSTEM:
        kind = "system"
        jwt_role = ROLE_ADMIN_SYSTEM
    else:
        kind = "full"
        jwt_role = ROLE_ADMIN
    tenant_subscription = None
    store_branding = None
    if kind != "system":
        tenant = db.get(Tenant, int(u.tenant_id))
        sub_payload = build_tenant_subscription_out(tenant)
        tenant_subscription = AdminTenantSubscriptionOut(**sub_payload)
        store_branding = _admin_store_branding_out(
            db,
            admin_username=body.username,
            store_id=int(get_settings().DEFAULT_STORE_ID),
        )
    token = AdminLoginTokenOut(
        access_token=issue_admin_token(body.username, jwt_role=jwt_role),
        admin_kind=kind,
        display_name=(getattr(u, "display_name", None) or "").strip() or None,
        tenant_subscription=tenant_subscription,
        store_branding=store_branding,
    )
    return success(data=dump_model(token), msg="登录成功")


@router.get("/tenant-subscription")
def admin_tenant_subscription(
    db: SessionDep,
    admin_username: str = Depends(admin_or_delivery_staff_subject),
):
    """当前登录管理员所属租户的订阅状态（续费提醒横幅用）。"""
    tid = require_admin_tenant_id(db, admin_username=admin_username)
    tenant = db.get(Tenant, tid)
    payload = build_tenant_subscription_out(tenant)
    return success(data=payload, msg="获取成功")


@router.get("/store-branding")
def admin_store_branding(
    db: SessionDep,
    admin_username: str = Depends(admin_or_delivery_staff_subject),
    store_id: Annotated[int, Query(description="门店 id，默认 1")] = 1,
):
    """当前门店侧栏品牌：名称与 Logo（未配置时回落租户名称，前端再回落默认 OK饭）。"""
    payload = _admin_store_branding_out(db, admin_username=admin_username, store_id=store_id)
    return success(data=dump_model(payload), msg="获取成功")


@router.get("/dashboard-summary", response_model=AdminDashboardSummaryApiOut)
def dashboard_summary(
    db: SessionDep,
    admin_username: str = Depends(admin_staff_subject),
    store_id: Annotated[int, Query(description="门店 id，默认 1")] = 1,
    business_date: Annotated[
        date | None,
        Query(description="业务锚日(上海)，默认当日；早于今日时优先读归档快照"),
    ] = None,
    force_recompute: Annotated[
        bool,
        Query(description="仅过去锚日：忽略快照按当前库重算并覆盖归档"),
    ] = False,
):
    """今日/明日请假与备餐：备餐份数与智能配送大表一致；过去日可读不可变归档。"""
    _, store_id = require_admin_tenant_store(db, admin_username=admin_username, store_id=store_id)
    summary = dashboard_meal_summary(
        db,
        business_anchor_date=business_date,
        force_recompute=force_recompute,
        store_id=store_id,
    )
    return AdminDashboardSummaryApiOut(data=summary, msg="获取成功")


@router.put("/kitchen-plan", response_model=None)
def upsert_kitchen_plan_route(
    body: AdminKitchenPlanUpsertIn,
    db: SessionDep,
    admin_username: str = Depends(admin_staff_subject),
    store_id: Annotated[int, Query(description="门店 id，默认 1")] = 1,
):
    """快捷设定营业日周菜单「日总份数」（与本周菜单配置页同源）；响应含最新日库存拆解。"""
    from app.services.admin.day_stock_service import breakdown_to_dict
    from app.services.admin.store_kitchen_plan_service import set_menu_day_total_stock_by_business_date

    _, store_id = require_admin_tenant_store(db, admin_username=admin_username, store_id=store_id)
    total, bd = set_menu_day_total_stock_by_business_date(
        db,
        store_id=int(store_id),
        business_date=body.business_date,
        total_stock=int(body.planned_total),
        meal_period=body.meal_period,
        updated_by=admin_username,
    )
    data: dict = {
        "business_date": body.business_date.isoformat(),
        "meal_period": body.meal_period,
        "total_stock": total,
    }
    if bd is not None:
        data["stock_breakdown"] = breakdown_to_dict(bd)
    return success(data=data, msg="日总份数已保存")


@router.get("/day-stock/summary")
def day_stock_summary_route(
    db: SessionDep,
    admin_username: str = Depends(admin_staff_subject),
    store_id: Annotated[int, Query(description="门店 id，默认 1")] = 1,
    business_date: Annotated[date | None, Query(description="上海业务日，默认今日")] = None,
    meal_period: Annotated[str | None, Query(description="lunch/dinner；不传则返回午晚两条")] = None,
):
    """日库存拆解：后厨出餐、配送、零售、损耗、剩余（只读）。"""
    from app.models.enums import MealPeriod
    from app.services.admin.day_stock_service import breakdown_to_dict, get_day_stock_breakdown

    _, store_id = require_admin_tenant_store(db, admin_username=admin_username, store_id=store_id)
    d = business_date or today_shanghai()
    if meal_period:
        bd = get_day_stock_breakdown(db, store_id=int(store_id), business_date=d, meal_period=meal_period)
        return success(data=breakdown_to_dict(bd), msg="获取成功")
    lunch = get_day_stock_breakdown(db, store_id=int(store_id), business_date=d, meal_period=MealPeriod.LUNCH.value)
    dinner = get_day_stock_breakdown(db, store_id=int(store_id), business_date=d, meal_period=MealPeriod.DINNER.value)
    return success(
        data={"lunch": breakdown_to_dict(lunch), "dinner": breakdown_to_dict(dinner)},
        msg="获取成功",
    )


@router.get("/day-stock/adjustments")
def day_stock_adjustments_list_route(
    db: SessionDep,
    business_date: Annotated[date, Query(description="上海业务日")],
    admin_username: str = Depends(admin_staff_subject),
    store_id: Annotated[int, Query(description="门店 id，默认 1")] = 1,
    meal_period: Annotated[str, Query(description="lunch/dinner")] = "lunch",
):
    """日库存损耗/回补流水列表。"""
    from app.services.admin.day_stock_service import list_day_stock_adjustments

    _, store_id = require_admin_tenant_store(db, admin_username=admin_username, store_id=store_id)
    items = list_day_stock_adjustments(
        db, store_id=int(store_id), business_date=business_date, meal_period=meal_period
    )
    return success(data={"items": items}, msg="获取成功")


@router.post("/day-stock/adjustments")
def day_stock_adjustments_create_route(
    body: DayStockAdjustmentCreateIn,
    db: SessionDep,
    admin_username: str = Depends(admin_staff_subject),
    store_id: Annotated[int, Query(description="门店 id，默认 1")] = 1,
):
    """报损耗/回补：禁止直接改剩余，仅写流水。"""
    from app.services.admin.day_stock_service import breakdown_to_dict, create_day_stock_adjustment

    _, store_id = require_admin_tenant_store(db, admin_username=admin_username, store_id=store_id)
    bd = create_day_stock_adjustment(
        db,
        store_id=int(store_id),
        business_date=body.business_date,
        meal_period=body.meal_period,
        delta=int(body.delta),
        reason_code=body.reason_code,
        remark=body.remark,
        operator=admin_username,
    )
    return success(data=breakdown_to_dict(bd), msg="库存调整已记录")


@router.get("/finance/received-summary")
def finance_received_summary_route(
    db: SessionDep,
    admin_username: str = Depends(admin_full_subject),
    store_id: Annotated[int, Query(description="门店 id，默认 1")] = 1,
):
    """已收账款：累计 / 本月（上海自然月）/ 今日（上海自然日），按 created_at 落入对应日界。"""
    _, store_id = require_admin_tenant_store(db, admin_username=admin_username, store_id=store_id)
    summary = finance_received_summary(db, store_id=store_id)
    return success(data=dump_model(summary), msg="获取成功")


@router.get("/finance/received-month")
def finance_received_month_route(
    db: SessionDep,
    calendar_month: Annotated[str, Query(description="上海自然月 YYYY-MM")],
    admin_username: str = Depends(admin_full_subject),
    store_id: Annotated[int, Query(description="门店 id，默认 1")] = 1,
):
    """指定月份已收账款（与 received-summary 的 this_month 口径一致）。"""
    _, store_id = require_admin_tenant_store(db, admin_username=admin_username, store_id=store_id)
    try:
        payload = finance_received_month_window(db, calendar_month=calendar_month, store_id=store_id)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    return success(data=dump_model(payload), msg="获取成功")


@router.get("/finance/received-day")
def finance_received_day_route(
    db: SessionDep,
    calendar_date: Annotated[str, Query(description="上海日历日 YYYY-MM-DD")],
    admin_username: str = Depends(admin_full_subject),
    store_id: Annotated[int, Query(description="门店 id，默认 1")] = 1,
):
    """指定日期已收账款（与 received-summary 的 today 口径一致）。"""
    _, store_id = require_admin_tenant_store(db, admin_username=admin_username, store_id=store_id)
    try:
        payload = finance_received_day_window(db, calendar_date=calendar_date, store_id=store_id)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    return success(data=dump_model(payload), msg="获取成功")


@router.get("/finance/today-paid-card-orders")
def finance_today_paid_card_orders_route(
    db: SessionDep,
    calendar_date: Annotated[
        str | None,
        Query(description="上海日历日 YYYY-MM-DD，默认当日"),
    ] = None,
    admin_username: str = Depends(admin_full_subject),
    store_id: Annotated[int, Query(description="门店 id，默认 1")] = 1,
):
    """已缴开卡工单明细：时刻（HH:MM）、卡型、实收；归属日与当日汇总开卡笔数口径一致（updated_at）。"""
    _, store_id = require_admin_tenant_store(db, admin_username=admin_username, store_id=store_id)
    try:
        day = _parse_calendar_date(calendar_date) if calendar_date else None
        payload = finance_paid_card_orders_for_day(db, calendar_date=day, store_id=store_id)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    return success(data=dump_model(payload), msg="获取成功")


@router.get("/finance/retail-sku-revenue")
def finance_retail_sku_revenue_route(
    db: SessionDep,
    window: Annotated[str, Query(description="day / month / cumulative")],
    calendar_date: Annotated[str | None, Query(description="window=day 时的上海日历日 YYYY-MM-DD")] = None,
    calendar_month: Annotated[str | None, Query(description="window=month 时的上海自然月 YYYY-MM")] = None,
    admin_username: str = Depends(admin_full_subject),
    store_id: Annotated[int, Query(description="门店 id，默认 1")] = 1,
):
    """已支付商城订单按 SKU 汇总实收，口径与财务卡商城订单一致。"""
    _, store_id = require_admin_tenant_store(db, admin_username=admin_username, store_id=store_id)
    try:
        payload = finance_retail_sku_revenue(
            db,
            window=window,
            calendar_date=calendar_date,
            calendar_month=calendar_month,
            store_id=store_id,
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    return success(data=dump_model(payload), msg="获取成功")


@router.get("/delivery-sheet")
def delivery_sheet(
    db: SessionDep,
    admin_username: str = Depends(admin_staff_subject),
    store_id: Annotated[int, Query(description="门店 id，默认 1")] = 1,
    delivery_date: Annotated[date | None, Query(description="配送业务日，默认上海当日")] = None,
    area: Annotated[str | None, Query(description="按默认配送地址所属片区筛选，可选")] = None,
    phone: Annotated[
        str | None,
        Query(description="按会员手机号筛选；可输后几位或完整号码，忽略空格与符号"),
    ] = None,
    include_member_stats: Annotated[
        bool,
        Query(description="是否附带顶栏会员统计；配送页可传 false 加速加载"),
    ] = True,
):
    """午餐配送大表：按午餐剩余次数和午餐日程，不按开卡工单餐段排除。"""
    _, store_id = require_admin_tenant_store(db, admin_username=admin_username, store_id=store_id)
    area_key = (area or "").strip() or None
    phone_key = (phone or "").strip() or None
    payload = build_delivery_sheet(
        db,
        delivery_date=delivery_date,
        area=area_key,
        phone=phone_key,
        store_id=store_id,
        sheet_view="lunch",
        include_member_stats=include_member_stats,
    )
    return success(data=dump_model(payload), msg="获取成功")


@router.get("/delivery-sheet/lunch")
def delivery_sheet_lunch(
    db: SessionDep,
    admin_username: str = Depends(admin_staff_subject),
    store_id: Annotated[int, Query(description="门店 id，默认 1")] = 1,
    delivery_date: Annotated[date | None, Query(description="配送业务日，默认上海当日")] = None,
    area: Annotated[str | None, Query(description="按默认配送地址所属片区筛选，可选")] = None,
    phone: Annotated[str | None, Query(description="按会员手机号筛选")] = None,
    include_member_stats: Annotated[
        bool,
        Query(description="是否附带顶栏会员统计；配送页可传 false 加速加载"),
    ] = True,
):
    """午餐配送大表（与 /delivery-sheet 等价）。"""
    return delivery_sheet(
        db,
        admin_username=admin_username,
        store_id=store_id,
        delivery_date=delivery_date,
        area=area,
        phone=phone,
        include_member_stats=include_member_stats,
    )


@router.get("/delivery-sheet/dinner")
def delivery_sheet_dinner(
    db: SessionDep,
    admin_username: str = Depends(admin_staff_subject),
    store_id: Annotated[int, Query(description="门店 id，默认 1")] = 1,
    delivery_date: Annotated[date | None, Query(description="配送业务日，默认上海当日")] = None,
    area: Annotated[str | None, Query(description="按默认配送地址所属片区筛选，可选")] = None,
    phone: Annotated[str | None, Query(description="按会员手机号筛选")] = None,
    include_member_stats: Annotated[
        bool,
        Query(description="是否附带顶栏会员统计；配送页可传 false 加速加载"),
    ] = True,
):
    """晚餐配送大表：按晚餐剩余次数、暂停和请假。暂停的赠送晚餐仅指定配送日出现。"""
    _, store_id = require_admin_tenant_store(db, admin_username=admin_username, store_id=store_id)
    area_key = (area or "").strip() or None
    phone_key = (phone or "").strip() or None
    payload = build_delivery_sheet(
        db,
        delivery_date=delivery_date,
        area=area_key,
        phone=phone_key,
        store_id=store_id,
        sheet_view="dinner",
        include_member_stats=include_member_stats,
    )
    return success(data=dump_model(payload), msg="获取成功")


@router.get("/delivery-sheet/lunch-dinner")
def delivery_sheet_lunch_dinner(
    db: SessionDep,
    admin_username: str = Depends(admin_staff_subject),
    store_id: Annotated[int, Query(description="门店 id，默认 1")] = 1,
    delivery_date: Annotated[date | None, Query(description="配送业务日，默认上海当日")] = None,
    area: Annotated[str | None, Query(description="按默认配送地址所属片区筛选，可选")] = None,
    phone: Annotated[str | None, Query(description="按会员手机号筛选")] = None,
    include_member_stats: Annotated[
        bool,
        Query(description="是否附带顶栏会员统计；配送页可传 false 加速加载"),
    ] = True,
):
    """午晚餐运维视图：午餐、晚餐剩余次数都够的会员。推顺丰仍分午餐、晚餐两次。"""
    _, store_id = require_admin_tenant_store(db, admin_username=admin_username, store_id=store_id)
    area_key = (area or "").strip() or None
    phone_key = (phone or "").strip() or None
    payload = build_delivery_sheet(
        db,
        delivery_date=delivery_date,
        area=area_key,
        phone=phone_key,
        store_id=store_id,
        sheet_view="lunch_dinner",
        include_member_stats=include_member_stats,
    )
    return success(data=dump_model(payload), msg="获取成功")


@router.get("/pickup-verification-list")
def pickup_verification_list(
    db: SessionDep,
    admin_username: str = Depends(admin_staff_subject),
    store_id: Annotated[int, Query(description="门店 id，默认 1")] = 1,
    delivery_date: Annotated[date | None, Query(description="供餐/业务日，默认上海当日")] = None,
    meal_period: Annotated[str, Query(description="lunch 或 dinner，默认 lunch")] = "lunch",
):
    """首页门店自提快速核销舱：按餐段返回订阅自提与单次零售自提。"""
    _, store_id = require_admin_tenant_store(db, admin_username=admin_username, store_id=store_id)
    day = delivery_date or today_shanghai()
    payload = list_pickup_verification_panel(
        db, store_id=store_id, delivery_date=day, meal_period=meal_period
    )
    return success(data=dump_model(payload), msg="获取成功")


@router.get("/delivery-sf/preview", response_model=None)
def delivery_sf_preview(
    db: SessionDep,
    admin_username: str = Depends(admin_staff_subject),
    store_id: Annotated[int, Query(description="门店 id，默认 1")] = 1,
    delivery_date: Annotated[date | None, Query(description="配送业务日，默认上海当日")] = None,
    area: Annotated[str | None, Query(description="同 delivery-sheet 片区筛选")] = None,
    phone: Annotated[str | None, Query(description="同 delivery-sheet 手机筛选")] = None,
):
    """
    顺丰同城创单前预览：按会员停靠点（同址不合并）组大表+该会员单点餐，返回 Excel 同结构字段的默认值。
    需配置：``SF_OPEN_*``、``SF_PICKUP_PHONE``、``SF_PICKUP_ADDRESS``。
    """
    _, store_id = require_admin_tenant_store(db, admin_username=admin_username, store_id=store_id)
    try:
        out: SfSameCityPreviewOut = preview_sf_same_city(
            db, delivery_date=delivery_date, area=area, phone=phone, store_id=store_id
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    return success(data=dump_model(out), msg="获取成功")


@router.post("/delivery-sf/push", response_model=None)
def delivery_sf_push(
    body: SfSameCityPushIn,
    db: SessionDep,
    admin_username: str = Depends(admin_staff_subject),
    store_id: Annotated[int, Query(description="门店 id，默认 1")] = 1,
):
    """
    提交勾选的行到顺丰 ``createorder``；未勾选行忽略；同停靠点同业务日已成功的行会拒绝防重复。

    开发环境若无顺丰账号会失败并写入 ``sf_same_city_pushes`` 的 error_ 字段便于排查。
    """
    _, store_id = require_admin_tenant_store(db, admin_username=admin_username, store_id=store_id)
    try:
        # 预览聚合供推单复用；结果由管理端页面 toast 展示，不再写系统消息
        _, ags, _, _ = _build_sf_same_city_preview_bundle(
            db, delivery_date=body.delivery_date, store_id=store_id
        )
        out: SfSameCityPushOut = push_sf_same_city(
            db, body, store_id=store_id, ags_hint=ags
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    return success(data=dump_model(out), msg="处理完成")


@router.post("/delivery-sf/push-instant", response_model=None)
def delivery_sf_push_instant(
    body: SfSameCityPushIn,
    db: SessionDep,
    admin_username: str = Depends(admin_staff_subject),
    store_id: Annotated[int, Query(description="门店 id，默认 1")] = 1,
):
    """
    配送大表：勾选停靠点推送到「及时单账号」（门店零售推顺丰店铺ID），全部按立即推单创单。
    业务日允许上海当天、历史补推和次日；后天及以后拒绝。次日创单不写冻结快照。
    创单失败/已取消的记录可覆盖重推。
    """
    _, store_id = require_admin_tenant_store(db, admin_username=admin_username, store_id=store_id)
    try:
        # 结果由管理端页面 toast 展示，不再写系统消息
        out: SfSameCityPushOut = push_sf_same_city_instant(
            db, body, store_id=store_id
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    return success(data=dump_model(out), msg="处理完成")


@router.get("/delivery-sf/dinner/preview", response_model=None)
def delivery_sf_dinner_preview(
    db: SessionDep,
    admin_username: str = Depends(admin_staff_subject),
    store_id: Annotated[int, Query(description="门店 id，默认 1")] = 1,
    delivery_date: Annotated[date | None, Query(description="配送业务日，默认上海当日")] = None,
    area: Annotated[str | None, Query(description="同 delivery-sheet 片区筛选")] = None,
    phone: Annotated[str | None, Query(description="同 delivery-sheet 手机筛选")] = None,
):
    """晚餐配送大表顺丰创单前预览（push_kind=dinner_delivery_sheet，与午餐推单隔离）。"""
    _, store_id = require_admin_tenant_store(db, admin_username=admin_username, store_id=store_id)
    try:
        out: SfSameCityPreviewOut = preview_sf_dinner_same_city(
            db, delivery_date=delivery_date, area=area, phone=phone, store_id=store_id
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    return success(data=dump_model(out), msg="获取成功")


@router.post("/delivery-sf/dinner/push", response_model=None)
def delivery_sf_dinner_push(
    body: SfSameCityPushIn,
    db: SessionDep,
    admin_username: str = Depends(admin_staff_subject),
    store_id: Annotated[int, Query(description="门店 id，默认 1")] = 1,
):
    """晚餐配送大表推顺丰（独立 push_kind，不影响午餐推单记录）。"""
    _, store_id = require_admin_tenant_store(db, admin_username=admin_username, store_id=store_id)
    try:
        # 结果由管理端页面 toast 展示，不再写系统消息
        out: SfSameCityPushOut = push_sf_dinner_same_city(
            db, body, store_id=store_id
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    return success(data=dump_model(out), msg="处理完成")


@router.post("/delivery-sf/dinner/push-instant", response_model=None)
def delivery_sf_dinner_push_instant(
    body: SfSameCityPushIn,
    db: SessionDep,
    admin_username: str = Depends(admin_staff_subject),
    store_id: Annotated[int, Query(description="门店 id，默认 1")] = 1,
):
    """
    晚餐配送大表：勾选停靠点推送到「及时单账号」（门店零售推顺丰店铺ID），全部按立即推单创单。
    业务日允许上海当天、历史补推和次日；后天及以后拒绝。次日创单不写冻结快照。
    与午餐及时单互不影响；创单失败/已取消的记录可覆盖重推。
    """
    _, store_id = require_admin_tenant_store(db, admin_username=admin_username, store_id=store_id)
    try:
        out: SfSameCityPushOut = push_sf_dinner_same_city_instant(
            db, body, store_id=store_id
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    return success(data=dump_model(out), msg="处理完成")


@router.get("/delivery-sf/pushes/stats", response_model=None)
def delivery_sf_push_stats(
    db: SessionDep,
    delivery_date: Annotated[date, Query(description="配送业务日，与下方列表「业务日」筛选一致")],
    admin_username: str = Depends(admin_or_delivery_staff_subject),
    store_id: Annotated[int, Query(description="门店 id，默认 1")] = 1,
    meal_period: Annotated[
        str | None,
        Query(description="餐段：lunch=午餐；dinner=晚餐；留空=全部"),
    ] = None,
):
    """按配送业务日统计：推单记录总数 / 创单成功（未取消）/ 创单失败 / 取消订单；并按大表合并、单次零售拆分。"""
    _, store_id = require_admin_tenant_store(db, admin_username=admin_username, store_id=store_id)
    mp = _normalize_sf_monitor_meal_period(meal_period)
    raw = count_sf_same_city_pushes_for_delivery_date(
        db, store_id=store_id, delivery_date=delivery_date, meal_period=mp
    )
    out = SfSameCityPushStatsOut(
        delivery_date=delivery_date.isoformat(),
        total=raw["total"],
        success=raw["success"],
        failed=raw["failed"],
        cancelled=raw["cancelled"],
        delivery_sheet=raw["delivery_sheet"],
        single_meal_retail=raw["single_meal_retail"],
    )
    return success(data=dump_model(out), msg="获取成功")


@router.get("/system-notifications", response_model=None)
def admin_system_notifications_list(
    db: SessionDep,
    admin_username: str = Depends(admin_or_delivery_staff_subject),
    store_id: Annotated[int, Query(description="门店 id，默认 1")] = 1,
    unacknowledged_only: Annotated[
        bool,
        Query(description="为真时仅返回未确认消息"),
    ] = False,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
):
    """管理端系统消息列表（如顺丰自动推单每日摘要）。"""
    _, store_id = require_admin_tenant_store(db, admin_username=admin_username, store_id=store_id)
    rows = list_admin_system_notifications(
        db,
        store_id=store_id,
        unacknowledged_only=unacknowledged_only,
        limit=limit,
    )
    unack = count_unacknowledged_admin_system_notifications(db, store_id=store_id)
    items = [AdminSystemNotificationOut(**admin_system_notification_to_dict(r)) for r in rows]
    out = AdminSystemNotificationListOut(items=items, unacknowledged_count=unack)
    return success(data=dump_model(out), msg="获取成功")


@router.post("/system-notifications/{notification_id}/acknowledge", response_model=None)
def admin_system_notification_acknowledge(
    notification_id: int,
    db: SessionDep,
    admin_username: str = Depends(admin_or_delivery_staff_subject),
    store_id: Annotated[int, Query(description="门店 id，默认 1")] = 1,
):
    """管理员确认系统消息，确认后不再展示未读角标。"""
    _, store_id = require_admin_tenant_store(db, admin_username=admin_username, store_id=store_id)
    row = acknowledge_admin_system_notification(
        db,
        notification_id=int(notification_id),
        store_id=store_id,
        admin_username=admin_username,
    )
    return success(data=AdminSystemNotificationOut(**admin_system_notification_to_dict(row)), msg="已确认")


@router.get("/pending-meal-units/status", response_model=None)
def admin_pending_meal_units_status(
    db: SessionDep,
    admin_username: str = Depends(admin_staff_subject),
    store_id: Annotated[int, Query(description="门店 id，默认 1")] = 1,
):
    """明日份数落库弹窗：当前待生效人数。店主或客服可看。"""
    _, store_id = require_admin_tenant_store(db, admin_username=admin_username, store_id=store_id)
    data = pending_meal_units_status_for_store(db, store_id=store_id)
    return success(data=dump_model(PendingMealUnitsStatusOut(**data)), msg="获取成功")


@router.post("/system-notifications/{notification_id}/apply-pending-meal-units", response_model=None)
def admin_apply_pending_meal_units(
    notification_id: int,
    db: SessionDep,
    admin_username: str = Depends(admin_staff_subject),
    store_id: Annotated[int, Query(description="门店 id，默认 1")] = 1,
):
    """手动执行 00:01 未完成的明日份数落库，成功后确认对应系统消息。"""
    _, store_id = require_admin_tenant_store(db, admin_username=admin_username, store_id=store_id)
    data = apply_pending_meal_units_from_notification(
        db,
        notification_id=int(notification_id),
        store_id=store_id,
        admin_username=admin_username,
    )
    return success(data=dump_model(PendingMealUnitsApplyOut(**data)), msg="已落库")


@router.get("/delivery-sf/pushes", response_model=None)
def delivery_sf_pushes(
    db: SessionDep,
    admin_username: str = Depends(admin_or_delivery_staff_subject),
    store_id: Annotated[int, Query(description="门店 id，默认 1")] = 1,
    delivery_date: Annotated[date | None, Query(description="业务日，不传则全部")] = None,
    sf_callback_order_status: Annotated[
        int | None,
        Query(description="顺丰配送状态推送中的 order_status；与 callback_order_status_unknown 互斥"),
    ] = None,
    callback_order_status_unknown: Annotated[
        bool,
        Query(description="为真时仅返回尚未收到配送状态回调（sf_callback_order_status 为空）的记录"),
    ] = False,
    sf_create_status: Annotated[
        str | None,
        Query(description="创单状态：留空=全部；ok=创单成功且未取消；fail=创单失败；cancelled=取消订单"),
    ] = None,
    member_phone: Annotated[
        str | None,
        Query(description="会员手机号包含；匹配创单快照 JSON 中的号码"),
    ] = None,
    sf_order_id: Annotated[
        str | None,
        Query(description="顺丰运单号包含（sf_order_id）"),
    ] = None,
    push_kind: Annotated[
        str | None,
        Query(
            description="订单类别：delivery_sheet=午餐大表；dinner_delivery_sheet=晚餐大表；single_meal_retail=单次零售；留空=全部",
        ),
    ] = None,
    meal_period: Annotated[
        str | None,
        Query(description="餐段：lunch=午餐；dinner=晚餐；留空=全部"),
    ] = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
):
    """顺丰同城创单落地记录列表（控制台回调状态），用于后台订单监控。"""
    _, store_id = require_admin_tenant_store(db, admin_username=admin_username, store_id=store_id)
    try:
        st = _normalize_sf_monitor_create_status(sf_create_status)
        pk = _normalize_sf_monitor_push_kind(push_kind)
        mp = _normalize_sf_monitor_meal_period(meal_period)
        items_raw, total = list_sf_same_city_pushes_for_monitor(
            db,
            delivery_date=delivery_date,
            page=page,
            page_size=page_size,
            sf_callback_order_status=sf_callback_order_status,
            callback_order_status_unknown=callback_order_status_unknown,
            store_id=store_id,
            sf_create_status=st,
            sf_order_id_contains=(sf_order_id or "").strip() or None,
            member_phone_contains=(member_phone or "").strip() or None,
            push_kind=pk,
            meal_period=mp,
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    items = [SfSameCityPushMonitorRow.model_validate(x) for x in items_raw]
    return page_response(
        items=[dump_model(x) for x in items],
        total=total,
        page=page,
        page_size=page_size,
        msg="获取成功",
    )


@router.get("/delivery-sf/pushes/export.xlsx", response_model=None)
def delivery_sf_pushes_export_xlsx(
    db: SessionDep,
    delivery_date: Annotated[date, Query(description="业务日，必填；导出该日全部匹配筛选条件的创单记录")],
    sf_callback_order_status: Annotated[
        int | None,
        Query(description="顺丰配送状态推送中的 order_status；与 callback_order_status_unknown 互斥"),
    ] = None,
    callback_order_status_unknown: Annotated[
        bool,
        Query(description="为真时仅导出尚未收到配送状态回调的记录"),
    ] = False,
    sf_create_status: Annotated[
        str | None,
        Query(description="创单状态：留空=全部；ok=成功且未取消；fail=失败；cancelled=取消订单"),
    ] = None,
    member_phone: Annotated[str | None, Query(description="会员手机号包含")] = None,
    sf_order_id: Annotated[str | None, Query(description="顺丰运单号包含")] = None,
    push_kind: Annotated[
        str | None,
        Query(description="订单类别：delivery_sheet / dinner_delivery_sheet / single_meal_retail；留空=全部"),
    ] = None,
    meal_period: Annotated[
        str | None,
        Query(description="餐段：lunch=午餐；dinner=晚餐；留空=全部"),
    ] = None,
    admin_username: str = Depends(admin_or_delivery_staff_subject),
    store_id: Annotated[int, Query(description="门店 id，默认 1")] = 1,
):
    """导出顺丰订单监控列表同源数据（不分页），用于按业务日与控制台核对。"""
    _, store_id = require_admin_tenant_store(db, admin_username=admin_username, store_id=store_id)
    try:
        st = _normalize_sf_monitor_create_status(sf_create_status)
        pk = _normalize_sf_monitor_push_kind(push_kind)
        mp = _normalize_sf_monitor_meal_period(meal_period)
        rows = list_sf_same_city_pushes_for_monitor_export(
            db,
            delivery_date=delivery_date,
            sf_callback_order_status=sf_callback_order_status,
            callback_order_status_unknown=callback_order_status_unknown,
            store_id=store_id,
            sf_create_status=st,
            sf_order_id_contains=(sf_order_id or "").strip() or None,
            member_phone_contains=(member_phone or "").strip() or None,
            push_kind=pk,
            meal_period=mp,
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    try:
        from app.services.admin.sf_same_city_monitor_xlsx import build_sf_push_monitor_xlsx
    except ImportError as e:
        raise HTTPException(
            status_code=503,
            detail="导出 Excel 需要 openpyxl，请在服务器虚拟环境中执行：pip install -r requirements.txt",
        ) from e
    body = build_sf_push_monitor_xlsx(rows)
    fn = f"sf_orders_monitor_{delivery_date.isoformat()}.xlsx"
    return PlainResponse(
        content=body,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{fn}"'},
    )


@router.post("/delivery-sf/pushes/{push_id}/retry", response_model=None)
def delivery_sf_retry_push(
    push_id: int,
    db: SessionDep,
    admin_username: str = Depends(admin_or_delivery_staff_subject),
):
    """创单失败或已取消的成功单：按当前配送大表数据重推该停靠点（更新原记录）。"""
    push_row, _, _ = require_sf_push_in_admin_tenant(
        db, admin_username=admin_username, push_id=int(push_id)
    )
    try:
        r = retry_sf_same_city_push_by_id(db, push_id=push_id)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    if push_row.delivery_date is not None:
        upsert_sf_push_batch_notification(
            db,
            store_id=int(push_row.store_id),
            business_date=push_row.delivery_date,
            total=1,
            success=1 if r.ok else 0,
            failed=0 if r.ok else 1,
            title_prefix="顺丰推单重试",
        )
        db.commit()
    out = SfSameCityPushRetryOut(
        stop_id=r.stop_id, ok=r.ok, message=r.message, sf_order_id=r.sf_order_id
    )
    return success(data=dump_model(out), msg="处理完成")


@router.post("/delivery-sf/pushes/{push_id}/cancel", response_model=None)
def delivery_sf_cancel_push(
    push_id: int,
    body: SfSameCityCancelIn,
    db: SessionDep,
    admin_username: str = Depends(admin_or_delivery_staff_subject),
):
    """调用顺丰 ``cancelorder`` 取消配送（商家异常场景）；同步返回顺丰响应 JSON。"""
    require_sf_push_in_admin_tenant(db, admin_username=admin_username, push_id=int(push_id))
    raw = cancel_sf_same_city_push(db, push_id=push_id, cancel_reason=body.cancel_reason)
    out = SfSameCityCancelOut.model_validate(raw)
    return success(data=dump_model(out), msg="取消请求已提交")


@router.post("/delivery-sf/pushes/{push_id}/apply-fulfillment", response_model=None)
def delivery_sf_apply_fulfillment(
    push_id: int,
    db: SessionDep,
    admin_username: str = Depends(admin_or_delivery_staff_subject),
):
    """
    对单条顺丰推单补跑「标记送达 + 扣次 / 单次标履约」。

    须创单成功且顺丰回调状态已为妥投完单 (17)；幂等，已扣次会员不会重复扣减。
    """
    require_sf_push_in_admin_tenant(db, admin_username=admin_username, push_id=int(push_id))
    try:
        out = admin_apply_sf_fulfillment_for_push_id(db, push_id=int(push_id))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    return success(data=out, msg=str(out.get("summary") or "已处理"))


@router.post("/delivery-sf/pushes/sync-subscription-fulfillment", response_model=None)
def delivery_sf_sync_subscription_fulfillment(
    db: SessionDep,
    admin_username: str = Depends(admin_or_delivery_staff_subject),
    store_id: Annotated[int, Query(description="门店 id，默认 1")] = 1,
    delivery_date: Annotated[
        date | None,
        Query(description="配送业务日（上海日历日），默认当天"),
    ] = None,
    meal_period: Annotated[
        str | None,
        Query(description="餐段：lunch=午餐大表；dinner=晚餐大表；默认 lunch"),
    ] = None,
    max_pushes: Annotated[int, Query(description="最多扫描推单条数（1～500）")] = 500,
):
    """
    批量补跑：指定业务日大表合并推单中，顺丰已为妥投(17)但未扣次的订阅会员。

    依据本库 ``sf_same_city_pushes`` 回调落库状态，不向顺丰主动查询。
    """
    _ = admin_username
    _, store_id = require_admin_tenant_store(db, admin_username=admin_username, store_id=store_id)
    day = delivery_date or today_shanghai()
    mp = _normalize_sf_monitor_meal_period(meal_period) or "lunch"
    out = bulk_admin_resync_subscription_fulfilled_from_sf_monitor_for_delivery_day(
        db,
        store_id=store_id,
        delivery_date=day,
        max_pushes=max_pushes,
        meal_period=mp,
    )
    return success(data=out, msg=str(out.get("summary") or "同步完成"))


@router.post("/delivery-mark")
def delivery_mark(
    body: AdminDeliveryMarkIn,
    db: SessionDep,
    admin_username: str = Depends(admin_staff_subject),
    store_id: Annotated[int, Query(description="门店 id，默认 1")] = 1,
):
    """大表人工标记：配送到家 / 门店自提完成（扣次、写 delivery_logs；不增加骑手待结算）。"""
    _, store_id = require_admin_tenant_store(db, admin_username=admin_username, store_id=store_id)
    admin_mark_subscription_fulfilled(
        db,
        member_id=body.member_id,
        delivery_date=body.delivery_date,
        admin_username=admin_username,
        kind=body.kind,
        store_id=store_id,
        meal_period=body.meal_period,
    )
    return success(msg="已标记")


@router.post("/delivery-sheet/reinstate-member")
def delivery_sheet_reinstate_member(
    request: Request,
    body: AdminDeliverySheetReinstateIn,
    db: SessionDep,
    admin_username: str = Depends(admin_staff_subject),
    store_id: Annotated[int, Query(description="门店 id，默认 1")] = 1,
):
    """
    极端补送：推单冻结后将会员补进当日配送大表。
    推单时请假后取消请假默认不加回，仅此接口可人工加回并便于顺丰补推。
    """
    _, store_id = require_admin_tenant_store(db, admin_username=admin_username, store_id=store_id)
    xf = request.headers.get("x-forwarded-for")
    ip = resolve_request_client_ip(xf, request.client.host if request.client else None)
    data = admin_reinstate_member_to_delivery_sheet(
        db,
        phone=body.phone,
        store_id=store_id,
        delivery_date=body.delivery_date,
        meal_period=body.meal_period,
        operator=admin_username,
        ip_address=ip,
    )
    return success(data=data, msg="已补进今日配送大表")


@router.post("/dinner-delivery-mark")
def dinner_delivery_mark(
    body: AdminDeliveryMarkIn,
    db: SessionDep,
    admin_username: str = Depends(admin_staff_subject),
    store_id: Annotated[int, Query(description="门店 id，默认 1")] = 1,
):
    """晚餐大表人工标记（等价于 delivery-mark 且 meal_period=dinner）。"""
    if body.kind != "home":
        raise HTTPException(status_code=400, detail="晚餐仅支持配送到家标记")
    _, store_id = require_admin_tenant_store(db, admin_username=admin_username, store_id=store_id)
    admin_mark_subscription_fulfilled(
        db,
        member_id=body.member_id,
        delivery_date=body.delivery_date,
        admin_username=admin_username,
        kind="home",
        store_id=store_id,
        meal_period="dinner",
    )
    return success(msg="已标记")


@router.get("/users/stats")
def users_stats(
    response: Response,
    db: SessionDep,
    admin_username: str = Depends(admin_staff_subject),
    store_id: Annotated[int, Query(description="门店 id，默认 1")] = 1,
):
    """会员档案库顶栏：周/月/次卡总户数、生效中、已过期（与列表口径一致；不含未标注套餐的仅登录用户）。"""
    response.headers["Cache-Control"] = "no-store"
    _, store_id = require_admin_tenant_store(db, admin_username=admin_username, store_id=store_id)
    out = member_list_overview_counts(db, store_id=store_id)
    return success(data=dump_model(out), msg="获取成功")


@router.get("/users/analytics")
def users_analytics(
    response: Response,
    db: SessionDep,
    admin_username: str = Depends(admin_staff_subject),
    store_id: Annotated[int, Query(description="门店 id，默认 1")] = 1,
):
    """会员运营分析：档案库总览、周/月卡结构、续卡率与运营状态分布。"""
    response.headers["Cache-Control"] = "no-store"
    _, store_id = require_admin_tenant_store(db, admin_username=admin_username, store_id=store_id)
    out = member_analytics_summary(db, store_id=store_id)
    return success(data=dump_model(out), msg="获取成功")


@router.get("/users")
def users(
    response: Response,
    db: SessionDep,
    admin_username: str = Depends(admin_staff_subject),
    q: Annotated[
        str | None,
        Query(description="姓名、微信昵称、地址或手机号模糊；手机可输后四位或完整号码"),
    ] = None,
    page: int = 1,
    page_size: int = 20,
    validity: Annotated[
        str | None,
        Query(description="不传或空=全部；active=剩余次数>0；expired=次数用尽；refunded=已退卡退款"),
    ] = None,
    plan_type: Annotated[
        str | None,
        Query(description="套餐筛选：周卡 | 月卡 | 次卡；不传或空=不限。与 membership_template_id 同时传时以模版为准"),
    ] = None,
    membership_template_id: Annotated[
        int | None,
        Query(ge=1, description="按本店会员卡模版筛选（同类种类+餐段一并命中）；不传或空=不限"),
    ] = None,
    inactive_only: Annotated[
        bool,
        Query(description="true=仅未开卡：从未入账开卡工单且有余次，非暂停/退款/已过期"),
    ] = False,
    delivery_deferred_only: Annotated[
        bool,
        Query(description="true=仅暂停配送：lifecycle 主状态为已暂停；排除待完善、请假中、退款与次数用尽"),
    ] = False,
    awaiting_setup_only: Annotated[
        bool,
        Query(
            description="true=仅待完善履约：已入账开卡工单且缺起送日或配送地址、从未确认送达（供人工复核，不改档案）"
        ),
    ] = False,
    delivery_region_id: Annotated[
        int | None,
        Query(ge=1, description="默认地址 delivery_region_id；与 unassigned_region 互斥"),
    ] = None,
    unassigned_region: Annotated[
        bool,
        Query(description="true=仅片区未分配（无默认地址或 delivery_region_id 为空）"),
    ] = False,
    on_leave_only: Annotated[
        bool,
        Query(description="true=仅当前请假中（与列表「请假中」状态一致：区间含今日或明日请假未过期）"),
    ] = False,
    renew_pending_only: Annotated[
        bool,
        Query(description="true=仅待续费：生效中且午餐或晚餐剩余次数<=低余额阈值，非暂停/退款/请假"),
    ] = False,
    delivering_only: Annotated[
        bool,
        Query(
            description="true=仅正常配送中：lifecycle 主状态为配送中，排除待完善/暂停/未开卡/待续费/请假/退款/次数用尽"
        ),
    ] = False,
    store_id: Annotated[int, Query(description="门店 id，默认 1")] = 1,
):
    response.headers["Cache-Control"] = "no-store"
    tenant_id, store_id = require_admin_tenant_store(db, admin_username=admin_username, store_id=store_id)
    v = (validity or "").strip().lower()
    if v not in ("", "active", "expired", "refunded"):
        v = ""
    tpl_ids: list[int] | None = None
    tpl_fallback_plan: str | None = None
    tpl_fallback_periods: tuple[str, ...] | None = None
    if membership_template_id is not None:
        from app.services.admin.catalog_admin_service import resolve_membership_template_member_filter

        tpl_ids, tpl_fallback_plan, tpl_fallback_periods = resolve_membership_template_member_filter(
            db,
            template_id=int(membership_template_id),
            tenant_id=int(tenant_id),
            store_id=int(store_id),
        )
        pt = ""
    else:
        pt = (plan_type or "").strip()
        if pt not in ("", PlanType.WEEK.value, PlanType.MONTH.value, PlanType.TIMES.value):
            raise HTTPException(status_code=400, detail="plan_type 仅支持 周卡、月卡 或 次卡")
    page = max(1, page)
    page_size = min(max(1, page_size), 100)
    if delivery_region_id is not None and unassigned_region:
        raise HTTPException(status_code=400, detail="不能同时指定 delivery_region_id 与 unassigned_region")
    if inactive_only and delivery_deferred_only:
        raise HTTPException(status_code=400, detail="inactive_only 与 delivery_deferred_only 不能同时为 true")
    if awaiting_setup_only and (inactive_only or delivery_deferred_only):
        raise HTTPException(
            status_code=400,
            detail="awaiting_setup_only 与 inactive_only / delivery_deferred_only 不能同时为 true",
        )
    if renew_pending_only and (
        inactive_only or delivery_deferred_only or on_leave_only or awaiting_setup_only
    ):
        raise HTTPException(
            status_code=400,
            detail="renew_pending_only 与 inactive/delivery_deferred/awaiting_setup/on_leave 筛选互斥",
        )
    if delivering_only and (
        inactive_only
        or delivery_deferred_only
        or on_leave_only
        or awaiting_setup_only
        or renew_pending_only
    ):
        raise HTTPException(
            status_code=400,
            detail="delivering_only 与 inactive/delivery_deferred/awaiting_setup/on_leave/renew_pending 筛选互斥",
        )
    items, total = list_members_paged(
        db,
        q_phone=q,
        page=page,
        page_size=page_size,
        validity=v or None,
        inactive_only=inactive_only,
        delivery_deferred_only=delivery_deferred_only,
        awaiting_setup_only=awaiting_setup_only,
        delivery_region_id=delivery_region_id,
        unassigned_region=unassigned_region,
        plan_type=pt or None,
        membership_template_ids=tpl_ids,
        membership_template_fallback_plan_type=tpl_fallback_plan,
        membership_template_fallback_meal_periods=tpl_fallback_periods,
        on_leave_only=on_leave_only,
        store_id=store_id,
        renew_pending_only=renew_pending_only,
        delivering_only=delivering_only,
    )
    serialized = [dump_model(i) for i in items]
    return page_response(items=serialized, total=total, page=page, page_size=page_size, msg="获取成功")


@router.delete("/users/{member_id}")
def admin_delete_member_route(
    member_id: int,
    db: SessionDep,
    admin_username: str = Depends(admin_staff_subject),
    store_id: Annotated[int, Query(description="门店 id，默认 1")] = 1,
):
    """删除会员：无业务流水时物理删除；否则逻辑删除并保留追溯数据。"""
    require_member_in_admin_store(
        db, admin_username=admin_username, member_id=int(member_id), store_id=store_id
    )
    out = admin_delete_member(db, member_id)
    return success(data=out, msg=out.get("msg") or "已删除")


@router.post("/recharge")
def recharge(
    body: RechargeIn,
    db: SessionDep,
    admin_username: str = Depends(admin_staff_subject),
):
    """已废弃：次数入账须走开卡工单并同步，以便留存工单与 balance_logs.detail。"""
    _ = body, db, admin_username
    raise HTTPException(
        status_code=400,
        detail="续卡与次数调整请使用「开卡工单」：创建工单、标记已缴后执行同步入账；不再支持档案页直连接口。",
    )


@router.get("/card-orders")
def card_orders(
    db: SessionDep,
    admin_username: str = Depends(admin_staff_subject),
    store_id: Annotated[int, Query(description="门店 id，默认 1")] = 1,
    q: str | None = None,
    pay_status: Annotated[str | None, Query(description="未缴 | 已缴 | 已退款")] = None,
    include_history: Annotated[
        bool,
        Query(description="true=含已缴且已入账等全部历史；默认 false 仅待处理工单"),
    ] = False,
    order_id: Annotated[int | None, Query(description="按工单 id 精确筛选（通知跳转用）")] = None,
    date_from: Annotated[
        date | None,
        Query(description="创建时间起（上海自然日 YYYY-MM-DD，含当日 00:00 起）"),
    ] = None,
    date_to: Annotated[
        date | None,
        Query(description="创建时间止（上海自然日 YYYY-MM-DD，含当日 23:59:59）"),
    ] = None,
    page: int = 1,
    page_size: int = 20,
):
    """会员开卡工单列表（分页）。"""
    _, store_id = require_admin_tenant_store(db, admin_username=admin_username, store_id=store_id)
    page = max(1, page)
    page_size = min(max(1, page_size), 100)
    items, total, has_more = list_card_orders_paged(
        db,
        q=q,
        pay_status=pay_status,
        page=page,
        page_size=page_size,
        include_history=include_history,
        store_id=store_id,
        order_id=order_id,
        date_from=date_from,
        date_to=date_to,
    )
    serialized = [dump_model(i) for i in items]
    return page_response(
        items=serialized,
        total=total,
        page=page,
        page_size=page_size,
        has_more=has_more,
        msg="获取成功",
    )


@router.post("/card-orders")
def card_orders_create(
    body: CardOrderCreateIn,
    db: SessionDep,
    admin_username: str = Depends(admin_staff_subject),
    store_id: Annotated[int, Query(description="门店 id，默认 1")] = 1,
):
    tid, sid = require_admin_tenant_store(db, admin_username=admin_username, store_id=store_id)
    out = create_card_order(db, body, operator=admin_username, tenant_id=tid, store_id=sid)
    return success(data=dump_model(out), msg="工单已创建")


@router.patch("/card-orders/{order_id}")
def card_orders_patch(
    order_id: int,
    body: CardOrderPatchIn,
    db: SessionDep,
    admin_username: str = Depends(admin_staff_subject),
    store_id: Annotated[int, Query(description="门店 id，默认 1")] = 1,
):
    _, store_id = require_admin_tenant_store(db, admin_username=admin_username, store_id=store_id)
    out = update_card_order(db, order_id, body, operator=admin_username, store_id=store_id)
    return success(data=dump_model(out), msg="工单已更新")


@router.post("/card-orders/{order_id}/sync-wechat-pay")
def card_orders_sync_wechat_pay(
    order_id: int,
    db: SessionDep,
    admin_username: str = Depends(admin_staff_subject),
    store_id: Annotated[int, Query(description="门店 id，默认 1")] = 1,
):
    """
    向微信查询该工单商户单号支付结果并记为已缴（与小程序支付成功拉单、异步通知同路径）。

    用于用户已扣款但工单仍显示「未缴」的人工补救。
    """
    _ = admin_username
    _, store_id = require_admin_tenant_store(db, admin_username=admin_username, store_id=store_id)
    sync_member_card_from_wechat_admin_or_raise(db, order_id, store_id=store_id)
    items, _, _ = list_card_orders_paged(
        db,
        order_id=order_id,
        page=1,
        page_size=1,
        include_history=True,
        store_id=store_id,
    )
    if not items:
        raise HTTPException(status_code=404, detail="工单不存在")
    return success(data=dump_model(items[0]), msg="已从微信同步支付状态")


@router.delete("/card-orders/{order_id}")
def card_orders_delete(
    order_id: int,
    db: SessionDep,
    admin_username: str = Depends(admin_staff_subject),
    store_id: Annotated[int, Query(description="门店 id，默认 1")] = 1,
):
    _, store_id = require_admin_tenant_store(db, admin_username=admin_username, store_id=store_id)
    delete_card_order(db, order_id, store_id=store_id)
    return success(data=None, msg="工单已删除")


@router.get("/orders/daily/single-meals")
def admin_orders_daily_single_meals(
    db: SessionDep,
    admin_username: str = Depends(admin_staff_subject),
    store_id: Annotated[int, Query(description="门店 id，默认 1")] = 1,
    delivery_date: Annotated[
        date | None,
        Query(description="供餐日（上海日历日），默认当天"),
    ] = None,
    q: Annotated[str | None, Query(description="会员手机前缀或姓名模糊")] = None,
    pay_status: Annotated[
        str | None,
        Query(description="支付/取消筛选：未支付 / 已支付 / 已退款 / 已取消（履约 cancelled）"),
    ] = None,
    delivery_phase: Annotated[
        str | None,
        Query(description="（旧版）配送阶段：awaiting=待配送；delivered=已送达；留空=全部"),
    ] = None,
    fulfillment_phase: Annotated[
        str | None,
        Query(
            description="发货 Tab：pending_ship=待发货；pending_pickup=待自提；in_delivery=配送中；delivered=已完成；after_sale=售后（含未支付）",
        ),
    ] = None,
    meal_period: Annotated[
        str | None,
        Query(description="餐段：lunch=午餐；dinner=晚餐；留空=全部"),
    ] = None,
    page: int = 1,
    page_size: int = 20,
    include_summary: Annotated[
        bool,
        Query(description="是否返回 summary 桶统计；翻页时可传 false 跳过重复统计"),
    ] = True,
):
    """订单管理：当日单次点餐订单（按供餐日 delivery_date）。"""
    _, store_id = require_admin_tenant_store(db, admin_username=admin_username, store_id=store_id)
    day = delivery_date or today_shanghai()
    page = max(1, page)
    page_size = min(max(1, page_size), 100)
    items, total = list_admin_store_single_meal_orders_by_delivery_day(
        db,
        store_id=store_id,
        delivery_day=day,
        q=q,
        pay_status=pay_status,
        delivery_phase=delivery_phase,
        fulfillment_phase=fulfillment_phase,
        meal_period=meal_period,
        page=page,
        page_size=page_size,
    )
    bucket_summary = None
    if include_summary:
        bucket_summary = summarize_admin_store_single_meal_orders_by_delivery_day(
            db,
            store_id=store_id,
            delivery_day=day,
            q=q,
            meal_period=meal_period,
        )
    return page_response(
        items=[dump_model(i) for i in items],
        total=total,
        page=page,
        page_size=page_size,
        msg="获取成功",
        summary=bucket_summary,
    )


@router.post("/orders/single-meals")
def admin_create_single_meal_order(
    body: AdminSingleMealOrderCreateIn,
    db: SessionDep,
    admin_username: str = Depends(admin_staff_subject),
    store_id: Annotated[int, Query(description="门店 id，默认 1")] = 1,
):
    """零售订单：管理员为单次体验用户手动建单（默认已支付、占用当日库存，配送单可推顺丰）。"""
    tid, sid = require_admin_tenant_store(db, admin_username=admin_username, store_id=store_id)
    out = create_admin_single_meal_order(
        db,
        body=body,
        tenant_id=int(tid),
        store_id=int(sid),
        operator=admin_username,
    )
    return success(data=dump_model(out), msg="零售订单已创建")


@router.post("/orders/daily/single-meals/sync-delivery-status", response_model=None)
def admin_orders_daily_single_meals_sync_delivery_status(
    db: SessionDep,
    admin_username: str = Depends(admin_staff_subject),
    store_id: Annotated[int, Query(description="门店 id，默认 1")] = 1,
    delivery_date: Annotated[
        date | None,
        Query(description="供餐日（上海日历日），默认当天"),
    ] = None,
    max_orders: Annotated[int, Query(description="最多扫描单次订单条数（1～500）")] = 500,
):
    """
    批量对齐：供餐日单次点餐中，顺丰推送表已为妥投(17)或取消/撤单(2/22)但未回写到订单的条目。

    使用本库 ``sf_same_city_pushes`` 中由回调写入的状态，不向运力端主动查询；UU / 门店自配送不在范围内。
    """
    _, store_id = require_admin_tenant_store(db, admin_username=admin_username, store_id=store_id)
    day = delivery_date or today_shanghai()
    mo = max(1, min(500, int(max_orders or 500)))
    out = bulk_admin_resync_single_meal_from_sf_monitor_for_delivery_day(
        db,
        store_id=store_id,
        delivery_day=day,
        max_orders=mo,
    )
    msg = str(out.get("summary") or "同步完成")
    return success(data=out, msg=msg)


@router.get("/orders/daily/mall-card-orders")
def admin_orders_daily_mall_card_orders(
    db: SessionDep,
    admin_username: str = Depends(admin_staff_subject),
    store_id: Annotated[int, Query(description="门店 id，默认 1")] = 1,
    order_date: Annotated[
        date | None,
        Query(description="下单业务日（上海日历日），默认当天"),
    ] = None,
    q: Annotated[str | None, Query(description="会员手机前缀或姓名模糊")] = None,
    pay_status: Annotated[str | None, Query(description="未缴 | 已缴 | 已退款")] = None,
    page: int = 1,
    page_size: int = 20,
):
    """订单管理：当日商城会员卡模版订单（开卡工单且含 membership_template_id）。"""
    _, store_id = require_admin_tenant_store(db, admin_username=admin_username, store_id=store_id)
    day = order_date or today_shanghai()
    page = max(1, page)
    page_size = min(max(1, page_size), 100)
    items, total = list_mall_template_card_orders_for_order_day(
        db,
        store_id=store_id,
        order_day=day,
        q=q,
        pay_status=pay_status,
        page=page,
        page_size=page_size,
    )
    return page_response(
        items=[dump_model(i) for i in items],
        total=total,
        page=page,
        page_size=page_size,
        msg="获取成功",
    )


@router.post("/orders/single-meals/batch-dispatch/sf-retail", response_model=None)
def admin_single_meal_batch_dispatch_sf_retail(
    body: SingleMealSfBatchDispatchIn,
    db: SessionDep,
    admin_username: str = Depends(admin_staff_subject),
    store_id: Annotated[int, Query(description="门店 id，默认 1")] = 1,
):
    """单次点餐：批量推送到顺丰。dispatch_mode=instant 走及时单店铺，relay 走接驳单（配送大表店铺）。"""
    _, store_id = require_admin_tenant_store(db, admin_username=admin_username, store_id=store_id)
    try:
        out = bulk_push_single_meal_retail_to_sf(
            db,
            order_ids=[int(x) for x in body.order_ids],
            store_id=store_id,
            dispatch_mode=body.dispatch_mode,
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    kind = "接驳单" if body.dispatch_mode == "relay" else "及时单"
    return success(data=out, msg=f"批量推送{kind}处理完成")


@router.post("/orders/single-meals/batch-dispatch/store-courier", response_model=None)
def admin_single_meal_batch_dispatch_store_courier(
    body: SingleMealBatchAssignCourierIn,
    db: SessionDep,
    admin_username: str = Depends(admin_staff_subject),
    store_id: Annotated[int, Query(description="门店 id，默认 1")] = 1,
):
    """单次点餐：批量门店自配送，统一指派同一配送员。"""
    tid, store_id = require_admin_tenant_store(db, admin_username=admin_username, store_id=store_id)
    out = bulk_admin_assign_courier_single_meal_orders(
        db,
        order_ids=[int(x) for x in body.order_ids],
        store_id=store_id,
        courier_id=body.courier_id,
        tenant_id=tid,
    )
    return success(data=out, msg="批量指派处理完成")


@router.post("/orders/single-meals/{order_id}/cancel", response_model=None)
def admin_single_meal_cancel(
    order_id: int,
    body: SingleMealCancelIn,
    db: SessionDep,
    admin_username: str = Depends(admin_staff_subject),
    store_id: Annotated[int, Query(description="门店 id，默认 1")] = 1,
):
    """单次点餐：管理端取消订单（不退款）；已推顺丰时可同步请求顺丰取消。"""
    _, store_id = require_admin_tenant_store(db, admin_username=admin_username, store_id=store_id)
    try:
        msg = admin_cancel_single_meal_order(
            db,
            order_id=int(order_id),
            store_id=store_id,
            cancel_reason=body.cancel_reason,
            cancel_sf=body.cancel_sf,
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    return success(data=None, msg=msg)


@router.post("/orders/single-meals/batch-cancel", response_model=None)
def admin_single_meal_batch_cancel(
    body: SingleMealBatchCancelIn,
    db: SessionDep,
    admin_username: str = Depends(admin_staff_subject),
    store_id: Annotated[int, Query(description="门店 id，默认 1")] = 1,
):
    """单次点餐：批量取消订单（不退款）。"""
    _, store_id = require_admin_tenant_store(db, admin_username=admin_username, store_id=store_id)
    out = bulk_admin_cancel_single_meal_orders(
        db,
        order_ids=[int(x) for x in body.order_ids],
        store_id=store_id,
        cancel_reason=body.cancel_reason,
        cancel_sf=body.cancel_sf,
    )
    return success(data=out, msg="批量取消处理完成")


@router.post("/orders/single-meals/{order_id}/dispatch/sf-retail", response_model=None)
def admin_single_meal_dispatch_sf_retail(
    order_id: int,
    db: SessionDep,
    admin_username: str = Depends(admin_staff_subject),
    store_id: Annotated[int, Query(description="门店 id，默认 1")] = 1,
    dispatch_mode: Annotated[
        str,
        Query(description="instant=及时单（零售店铺）；relay=接驳单（配送大表店铺）"),
    ] = "instant",
):
    """
    单次点餐推顺丰。

    instant：门店「零售推顺丰店铺ID」，立即创单。
    relay：租户对接顺丰店铺，与配送大表同一账号，立即创单。
    成功记录仍写入 ``sf_same_city_pushes``，stop_id 形如 ``retail-smo-{订单id}``，监控页可查。
    """
    tid, store_id = require_admin_tenant_store(db, admin_username=admin_username, store_id=store_id)
    _ = tid
    try:
        r = push_single_meal_retail_to_sf(
            db,
            order_id=int(order_id),
            store_id=store_id,
            dispatch_mode=dispatch_mode,
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    return success(data=dump_model(r), msg="处理完成")


@router.post("/orders/single-meals/{order_id}/dispatch/uu", response_model=None)
def admin_single_meal_dispatch_uu(
    order_id: int,
    db: SessionDep,
    admin_username: str = Depends(admin_staff_subject),
    store_id: Annotated[int, Query(description="门店 id，默认 1")] = 1,
):
    """UU 跑腿发单（预留）：门店表已可存 AppId/AppKey，开放平台发单对接后再实现。"""
    from app.models.store import Store as StoreModel

    _ = int(order_id)
    _, store_id = require_admin_tenant_store(db, admin_username=admin_username, store_id=store_id)
    st = db.get(StoreModel, int(store_id))
    if st and (st.uu_open_app_id or "").strip() and (st.uu_open_app_key or "").strip():
        raise HTTPException(
            status_code=501,
            detail="UU 跑腿发单接口尚未对接；AppId/密钥已保存，后续版本将在此发起配送。",
        )
    raise HTTPException(
        status_code=501,
        detail="UU 跑腿尚未对接。请先在门店设置填写 UU AppId / AppKey 预留配置；发单能力上线后可用。",
    )


@router.post("/orders/single-meals/{order_id}/dispatch/store-courier", response_model=None)
def admin_single_meal_dispatch_store_courier(
    order_id: int,
    body: SingleMealAssignCourierIn,
    db: SessionDep,
    admin_username: str = Depends(admin_staff_subject),
    store_id: Annotated[int, Query(description="门店 id，默认 1")] = 1,
):
    """单次点餐：门店自配送，绑定本租户已激活的配送员（写入 single_meal_orders.courier_id）。"""
    tid, store_id = require_admin_tenant_store(db, admin_username=admin_username, store_id=store_id)
    try:
        row = admin_assign_courier_single_meal_order(
            db,
            order_id=int(order_id),
            store_id=store_id,
            courier_id=body.courier_id,
            tenant_id=tid,
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    return success(data=dump_model(row), msg="已指派配送员，订单已进入配送中")


@router.get("/orders/single-meals/{order_id}/sf-sync-diagnosis", response_model=None)
def admin_single_meal_sf_sync_diagnosis(
    order_id: int,
    db: SessionDep,
    admin_username: str = Depends(admin_staff_subject),
    store_id: Annotated[int, Query(description="门店 id，默认 1")] = 1,
):
    """排查单次零售订单为何未能与顺丰监控对齐（只读）。"""
    _, store_id = require_admin_tenant_store(db, admin_username=admin_username, store_id=store_id)
    out = diagnose_single_meal_sf_sync(db, order_id=int(order_id), store_id=store_id)
    return success(data=out, msg=str(out.get("hint") or "诊断完成"))


@router.post("/orders/single-meals/{order_id}/sync-delivered-from-sf-monitor", response_model=None)
def admin_single_meal_sync_delivered_from_sf_monitor(
    order_id: int,
    db: SessionDep,
    admin_username: str = Depends(admin_staff_subject),
    store_id: Annotated[int, Query(description="门店 id，默认 1")] = 1,
):
    """单次零售顺丰单：按「顺丰订单监控」终态幂等对齐订单（妥投→已完成；取消/撤单→顺丰取消）。"""
    _, store_id = require_admin_tenant_store(db, admin_username=admin_username, store_id=store_id)
    try:
        msg = admin_resync_single_meal_from_sf_monitor(
            db,
            order_id=int(order_id),
            store_id=store_id,
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    return success(data=None, msg=msg)


@router.post("/orders/single-meals/{order_id}/mark-delivered", response_model=None)
def admin_single_meal_mark_delivered(
    order_id: int,
    db: SessionDep,
    admin_username: str = Depends(admin_staff_subject),
    store_id: Annotated[int, Query(description="门店 id，默认 1")] = 1,
):
    """单次点餐：管理端人工标记订单已完成（不限顺丰/UU/门店自配送）。"""
    _, store_id = require_admin_tenant_store(db, admin_username=admin_username, store_id=store_id)
    try:
        msg = admin_mark_single_meal_order_delivered(
            db,
            order_id=int(order_id),
            store_id=store_id,
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    return success(data=None, msg=msg)


@router.post("/orders/single-meals/batch-mark-delivered", response_model=None)
def admin_single_meal_batch_mark_delivered(
    body: SingleMealOrderIdsIn,
    db: SessionDep,
    admin_username: str = Depends(admin_staff_subject),
    store_id: Annotated[int, Query(description="门店 id，默认 1")] = 1,
):
    """单次点餐：批量人工标记订单已完成。"""
    _, store_id = require_admin_tenant_store(db, admin_username=admin_username, store_id=store_id)
    out = bulk_admin_mark_single_meal_orders_delivered(
        db,
        order_ids=[int(x) for x in body.order_ids],
        store_id=store_id,
    )
    return success(data=out, msg="批量标记完成处理完毕")


@router.patch("/orders/single-meals/{order_id}")
def admin_single_meal_patch(
    order_id: int,
    body: SingleMealPatchIn,
    db: SessionDep,
    admin_username: str = Depends(admin_staff_subject),
    store_id: Annotated[int, Query(description="门店 id，默认 1")] = 1,
):
    """单次点餐：修改配送方式（配送/自提）与收货地址。"""
    _ = admin_username
    _, store_id = require_admin_tenant_store(db, admin_username=admin_username, store_id=store_id)
    try:
        out = admin_update_single_meal_order(
            db,
            order_id=int(order_id),
            store_id=int(store_id),
            store_pickup=bool(body.store_pickup),
            member_address_id=body.member_address_id,
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    return success(data=dump_model(out), msg="订单已更新")


@router.post("/orders/single-meals/{order_id}/sync-wechat-pay", response_model=None)
def admin_single_meal_sync_wechat_pay(
    order_id: int,
    db: SessionDep,
    admin_username: str = Depends(admin_staff_subject),
    store_id: Annotated[int, Query(description="门店 id，默认 1")] = 1,
):
    """
    向微信查询该单次零售订单商户单号支付结果并记为已支付（与小程序拉单、异步通知同路径）。

    用于用户已扣款但订单仍显示「未支付」的人工补救。
    """
    _ = admin_username
    _, store_id = require_admin_tenant_store(db, admin_username=admin_username, store_id=store_id)
    sync_single_meal_from_wechat_admin_or_raise(db, order_id, store_id=store_id)
    out = get_admin_single_meal_order_list_out(db, order_id=int(order_id), store_id=store_id)
    return success(data=dump_model(out), msg="已从微信同步支付状态")


@router.post("/orders/single-meals/{order_id}/refund/wechat", response_model=None)
def admin_single_meal_refund_wechat(
    order_id: int,
    db: SessionDep,
    admin_username: str = Depends(admin_staff_subject),
    store_id: Annotated[int, Query(description="门店 id，默认 1")] = 1,
):
    """单次点餐：微信支付订单全额原路退款（服务商接口；证书优先平台 WECHAT_PAY_SSL_*）。"""
    _, store_id = require_admin_tenant_store(db, admin_username=admin_username, store_id=store_id)
    try:
        payload = admin_wechat_refund_single_meal_order(db, order_id=int(order_id), store_id=store_id)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    except WeChatPayV2Error as e:
        raise HTTPException(status_code=e.status_code, detail=str(e)) from e
    return success(
        data=payload,
        msg=str(payload.get("message") or "退款已受理"),
    )


@router.post("/orders/mall-card/{order_id}/refund/wechat", response_model=None)
def admin_mall_card_refund_wechat(
    order_id: int,
    db: SessionDep,
    admin_username: str = Depends(admin_staff_subject),
    store_id: Annotated[int, Query(description="门店 id，默认 1")] = 1,
):
    """商城卡包：微信已缴工单可全额原路退款；已同步入账的将先扣回会员次数再退款。"""
    _, store_id = require_admin_tenant_store(db, admin_username=admin_username, store_id=store_id)
    try:
        payload = admin_wechat_refund_member_card_order(
            db,
            order_id=int(order_id),
            store_id=store_id,
            require_mall_template=True,
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    except WeChatPayV2Error as e:
        raise HTTPException(status_code=e.status_code, detail=str(e)) from e
    return success(
        data=payload,
        msg=str(payload.get("message") or "退款已受理"),
    )


@router.post("/orders/mall-card/{order_id}/dispatch/sf-retail", response_model=None)
@router.post("/orders/mall-card/{order_id}/dispatch/uu", response_model=None)
@router.post("/orders/mall-card/{order_id}/dispatch/store-courier", response_model=None)
def admin_mall_card_dispatch_not_supported(order_id: int):
    """商城卡包工单无收货地址与履约配送，不支持三类配送动作。"""
    _ = int(order_id)
    raise HTTPException(
        status_code=400,
        detail="商城卡包订单无配送履约，请在「单次点餐」中使用推送到顺丰 / UU / 门店自配送。",
    )


@router.post("/member/profile")
def member_profile_patch(
    request: Request,
    body: AdminMemberPatchIn,
    db: SessionDep,
    admin_username: str = Depends(admin_staff_subject),
    store_id: Annotated[int, Query(description="门店 id，默认 1")] = 1,
):
    """修改会员档案。不改写配送地址（小区名 / 门牌）；地址请走地址管理接口。"""
    _, store_id = require_admin_tenant_store(db, admin_username=admin_username, store_id=store_id)
    xf = request.headers.get("x-forwarded-for")
    ip = resolve_request_client_ip(xf, request.client.host if request.client else None)
    fs = body.model_fields_set
    member = admin_patch_member_profile(
        db,
        phone=body.phone,
        name=body.name,
        remarks=body.remarks,
        address=None,
        use_auto_area=body.use_auto_area,
        operator=admin_username,
        store_id=store_id,
        daily_meal_units=body.daily_meal_units,
        dinner_daily_meal_units=body.dinner_daily_meal_units,
        plan_type=body.plan_type,
        membership_template_id=body.membership_template_id,
        set_balance="balance" in fs,
        balance=body.balance,
        set_dinner_balance="dinner_balance" in fs,
        dinner_balance=body.dinner_balance,
        set_dinner_delivery_paused="dinner_delivery_paused" in fs,
        dinner_delivery_paused=body.dinner_delivery_paused,
        set_dinner_deliver_on="dinner_deliver_on" in fs,
        dinner_deliver_on=body.dinner_deliver_on,
        set_lunch_delivery_paused="lunch_delivery_paused" in fs,
        lunch_delivery_paused=body.lunch_delivery_paused,
        set_delivery_start_date="delivery_start_date" in fs,
        delivery_start_date=body.delivery_start_date,
        set_store_pickup="store_pickup" in fs,
        store_pickup=body.store_pickup,
        set_skip_subscription_saturday="skip_subscription_saturday" in fs,
        skip_subscription_saturday=body.skip_subscription_saturday,
        set_delivery_region_id="delivery_region_id" in fs,
        delivery_region_id=body.delivery_region_id,
        set_delivery_deferred="delivery_deferred" in fs,
        delivery_deferred=body.delivery_deferred,
        set_remarks="remarks" in fs,
        ip_address=ip,
    )
    return success(data=dump_model(member), msg="会员信息已更新")


@router.post("/member/leave")
def member_leave(
    request: Request,
    body: AdminMemberLeaveIn,
    db: SessionDep,
    admin_username: str = Depends(admin_staff_subject),
    store_id: Annotated[int, Query(description="门店 id，默认 1")] = 1,
):
    """代会员设置请假（明日 / 区间 / 取消），不受小程序当日请假截止时间限制。"""
    _, store_id = require_admin_tenant_store(db, admin_username=admin_username, store_id=store_id)
    xf = request.headers.get("x-forwarded-for")
    ip = resolve_request_client_ip(xf, request.client.host if request.client else None)
    member = admin_member_leave(
        db,
        phone=body.phone,
        store_id=store_id,
        typ=body.type,
        start=body.start,
        end=body.end,
        meal_period=body.meal_period,
        operator=admin_username,
        ip_address=ip,
    )
    return success(data=dump_model(member), msg="请假状态已更新")


@router.get("/users/{member_id}/addresses")
def admin_member_addresses_list(
    member_id: int,
    db: SessionDep,
    admin_username: str = Depends(admin_staff_subject),
    store_id: Annotated[int, Query(description="门店 id，默认 1")] = 1,
    usage: Annotated[
        str, Query(description="meal=会员送餐地址；retail=果蔬汁/月饼商城收货")
    ] = "meal",
):
    """会员档案：列出该会员指定用途的配送地址（含地图文案、门牌、经纬度与省市区）。"""
    require_member_in_admin_store(
        db, admin_username=admin_username, member_id=int(member_id), store_id=store_id
    )
    items = list_addresses(db, member_id, usage=usage)
    return success(data=[dump_model(i) for i in items], msg="获取成功")


@router.post("/users/{member_id}/addresses")
def admin_member_address_create(
    request: Request,
    member_id: int,
    body: MemberAddressCreateIn,
    db: SessionDep,
    admin_username: str = Depends(admin_staff_subject),
    store_id: Annotated[int, Query(description="门店 id，默认 1")] = 1,
):
    """管理端为会员新增配送地址；无地址时首条自动设为默认。"""
    require_member_in_admin_store(
        db, admin_username=admin_username, member_id=int(member_id), store_id=store_id
    )
    xf = request.headers.get("x-forwarded-for")
    ip = resolve_request_client_ip(xf, request.client.host if request.client else None)
    out = create_address(
        db,
        member_id,
        body,
        ip_address=ip,
        source="admin",
    )
    return success(data=dump_model(out), msg="地址已创建")


@router.get("/users/{member_id}/delivered-dates")
def admin_member_delivered_dates(
    member_id: int,
    db: SessionDep,
    admin_username: str = Depends(admin_staff_subject),
    store_id: Annotated[int, Query(description="门店 id，默认 1")] = 1,
):
    """会员档案：消费记录（套餐送达扣次 + 单次购买会员卡扣次）。"""
    require_member_in_admin_store(
        db, admin_username=admin_username, member_id=int(member_id), store_id=store_id
    )
    items, total, total_meal_units, truncated = list_member_delivered_dates_admin(db, member_id)
    return success(
        data={
            "items": [dump_model(x) for x in items],
            "total": total,
            "total_meal_units": total_meal_units,
            "truncated": truncated,
        },
        msg="获取成功",
    )


@router.patch("/users/{member_id}/addresses/{address_id}")
def admin_member_address_patch(
    request: Request,
    member_id: int,
    address_id: int,
    body: MemberAddressUpdateIn,
    db: SessionDep,
    admin_username: str = Depends(admin_staff_subject),
    store_id: Annotated[int, Query(description="门店 id，默认 1")] = 1,
):
    """管理端保存会员地址：可与小程序拆分一致（地点文案 / 门牌），坐标变更时服务端逆地理写入省市区并重算片区。"""
    require_member_in_admin_store(
        db, admin_username=admin_username, member_id=int(member_id), store_id=store_id
    )
    xf = request.headers.get("x-forwarded-for")
    ip = resolve_request_client_ip(xf, request.client.host if request.client else None)
    out = update_address(
        db,
        member_id,
        address_id,
        body,
        ip_address=ip,
        source="admin",
        operator=f"admin:{admin_username}"[:100],
    )
    return success(data=dump_model(out), msg="地址已保存")


@router.get("/users/{member_id}/operation-logs")
def admin_member_operation_logs(
    member_id: int,
    db: SessionDep,
    admin_username: str = Depends(admin_staff_subject),
    store_id: Annotated[int, Query(description="门店 id，默认 1")] = 1,
    page: int = 1,
    page_size: int = 20,
    operation_type: str | None = None,
):
    """会员档案：查看该会员操作日志（小程序自助与后台档案修改；含操作人与摘要）。"""
    require_member_in_admin_store(
        db, admin_username=admin_username, member_id=int(member_id), store_id=store_id
    )
    items, total = list_member_operations(
        db,
        member_id=member_id,
        page=page,
        page_size=page_size,
        operation_type=operation_type,
    )
    admin_name_map = build_admin_display_name_map(db, [x.operator for x in items])
    return page_response(
        items=[operation_log_to_dict(x, admin_name_map=admin_name_map) for x in items],
        total=total,
        page=page,
        page_size=page_size,
        msg="获取成功",
    )


@router.get("/users/{member_id}/membership-refund-preview")
def admin_member_membership_refund_preview(
    member_id: int,
    db: SessionDep,
    admin_username: str = Depends(admin_staff_subject),
    store_id: Annotated[int, Query(description="门店 id，默认 1")] = 1,
):
    """会员档案：退卡退款预览（本卡实收 − 开卡后已消费餐品原价）。"""
    _, _, sid = require_member_in_admin_store(
        db, admin_username=admin_username, member_id=int(member_id), store_id=store_id
    )
    preview = member_membership_refund_preview(db, member_id=int(member_id), store_id=sid)
    return success(data=dump_model(preview), msg="获取成功")


@router.post("/users/{member_id}/membership-refund")
def admin_member_membership_refund_confirm(
    request: Request,
    member_id: int,
    body: MemberMembershipRefundConfirmIn,
    db: SessionDep,
    admin_username: str = Depends(admin_staff_subject),
    store_id: Annotated[int, Query(description="门店 id，默认 1")] = 1,
):
    """会员档案：确认退卡退款；清零剩余次数并写入财务扣减记录。"""
    _, _, sid = require_member_in_admin_store(
        db, admin_username=admin_username, member_id=int(member_id), store_id=store_id
    )
    xf = request.headers.get("x-forwarded-for")
    ip = resolve_request_client_ip(xf, request.client.host if request.client else None)
    preview = member_membership_refund_confirm(
        db,
        member_id=int(member_id),
        store_id=sid,
        body=body,
        operator=f"admin:{admin_username}"[:100],
        ip_address=ip,
    )
    return success(data=dump_model(preview), msg="退卡退款已确认，请按应退金额线下/原路退款给用户")


@router.post("/users/{member_id}/meal-compensation")
def admin_member_meal_compensation_endpoint(
    request: Request,
    member_id: int,
    body: MemberMealCompensationIn,
    db: SessionDep,
    admin_username: str = Depends(admin_staff_subject),
    store_id: Annotated[int, Query(description="门店 id，默认 1")] = 1,
):
    """会员档案：补餐赔付；将已消费次数补回余额并写入操作审计。"""
    _, _, sid = require_member_in_admin_store(
        db, admin_username=admin_username, member_id=int(member_id), store_id=store_id
    )
    xf = request.headers.get("x-forwarded-for")
    ip = resolve_request_client_ip(xf, request.client.host if request.client else None)
    out = admin_member_meal_compensation(
        db,
        member_id=int(member_id),
        store_id=sid,
        body=body,
        operator=f"admin:{admin_username}"[:100],
        ip_address=ip,
    )
    return success(data=dump_model(out), msg="补餐已入账")


@router.get("/dishes")
def dishes(
    db: SessionDep,
    admin_username: str = Depends(admin_staff_subject),
    store_id: Annotated[int, Query(description="门店 id，默认 1")] = 1,
    enabled_only: bool = False,
    q: Annotated[str | None, Query(description="按名称模糊筛选")] = None,
    category_id: Annotated[
        int | None,
        Query(description="按菜品分类筛选；传 0 表示仅未分类"),
    ] = None,
    lite: Annotated[
        bool,
        Query(description="精简列表：不返回 description/internal_view_sop，仍返回 image_url 供下拉缩略图"),
    ] = False,
):
    """菜品库列表，排期时可从中选 `dish_id`。"""
    _, store_id = require_admin_tenant_store(db, admin_username=admin_username, store_id=store_id)
    items = list_dishes_admin(
        db, enabled_only=enabled_only, q=q, category_id=category_id, store_id=store_id, lite=lite
    )
    return success(data=[i.model_dump(mode="json") for i in items], msg="获取成功")


@router.get("/dish/{dish_id}")
def dish_detail(
    dish_id: int,
    db: SessionDep,
    admin_username: str = Depends(admin_staff_subject),
    store_id: Annotated[int, Query(description="门店 id，默认 1")] = 1,
):
    """单条菜品详情（含 internal_view_sop）；编辑表单用。"""
    _, store_id = require_admin_tenant_store(db, admin_username=admin_username, store_id=store_id)
    out = get_dish_admin(db, dish_id, store_id=store_id)
    return success(data=out.model_dump(mode="json"), msg="获取成功")


@router.post("/dish")
def dish_upsert(
    body: DishUpsertIn,
    db: SessionDep,
    admin_username: str = Depends(admin_staff_subject),
    store_id: Annotated[int, Query(description="门店 id，默认 1")] = 1,
):
    _, store_id = require_admin_tenant_store(db, admin_username=admin_username, store_id=store_id)
    out = upsert_dish(db, body, store_id=store_id)
    return success(data=dump_model(out), msg="菜品已保存")


@router.delete("/dish/{dish_id}")
def dish_delete(
    dish_id: int,
    db: SessionDep,
    admin_username: str = Depends(admin_staff_subject),
    store_id: Annotated[int, Query(description="门店 id，默认 1")] = 1,
):
    _, store_id = require_admin_tenant_store(db, admin_username=admin_username, store_id=store_id)
    delete_dish(db, dish_id, store_id=store_id)
    return success(msg="菜品已删除")


@router.post("/menu/schedule")
def menu_schedule(
    body: MenuScheduleAssignIn,
    db: SessionDep,
    admin_username: str = Depends(admin_staff_subject),
    store_id: Annotated[int, Query(description="门店 id，默认 1")] = 1,
):
    """将某日排期绑定到菜品库中的 `dish_id`（同月同一菜仅能排一天）。"""
    _, store_id = require_admin_tenant_store(db, admin_username=admin_username, store_id=store_id)
    assign_menu_schedule(db, body, store_id=store_id)
    return success(msg="排期已保存")


@router.get("/categories")
def categories(
    db: SessionDep,
    admin_username: str = Depends(admin_staff_subject),
    store_id: Annotated[int, Query(description="门店 id，默认 1")] = 1,
):
    """商品分类列表（含 code=weekly 的「每周餐品」）。"""
    _, store_id = require_admin_tenant_store(db, admin_username=admin_username, store_id=store_id)
    items = list_categories_admin(db, store_id=store_id)
    return success(data=[dump_model(i) for i in items], msg="获取成功")


@router.post("/category")
def category_create(
    body: CategoryCreateIn,
    db: SessionDep,
    admin_username: str = Depends(admin_staff_subject),
    store_id: Annotated[int, Query(description="门店 id，默认 1")] = 1,
):
    _, store_id = require_admin_tenant_store(db, admin_username=admin_username, store_id=store_id)
    out = create_category_admin(db, body, store_id=store_id)
    return success(data=dump_model(out), msg="分类已创建")


@router.patch("/category/{category_id}")
def category_patch(
    category_id: int,
    body: CategoryPatchIn,
    db: SessionDep,
    admin_username: str = Depends(admin_staff_subject),
    store_id: Annotated[int, Query(description="门店 id，默认 1")] = 1,
):
    _, store_id = require_admin_tenant_store(db, admin_username=admin_username, store_id=store_id)
    out = patch_category_admin(db, category_id=category_id, body=body, store_id=store_id)
    return success(data=dump_model(out), msg="分类已保存")


@router.delete("/category/{category_id}")
def category_delete(
    category_id: int,
    db: SessionDep,
    admin_username: str = Depends(admin_staff_subject),
    store_id: Annotated[int, Query(description="门店 id，默认 1")] = 1,
):
    _, store_id = require_admin_tenant_store(db, admin_username=admin_username, store_id=store_id)
    delete_category_admin(db, category_id=category_id, store_id=store_id)
    return success(msg="分类已删除")


@router.get("/menu/weekly-slots")
def menu_weekly_slots(
    db: SessionDep,
    admin_username: str = Depends(admin_staff_subject),
    store_id: Annotated[int, Query(description="门店 id，默认 1")] = 1,
    week_start: Annotated[date | None, Query(description="指定周任意一天则只返回该周槽位；不传则返回上周+本周+下周")] = None,
    meal_period: Annotated[str, Query(description="lunch/dinner，默认 lunch")] = "lunch",
):
    """每周餐品槽位：不传参数时同时返回上周、本周与下周。上周供回看，本周与下周用于排菜。"""
    from app.services.meal_period.normalize import normalize_meal_period

    _, store_id = require_admin_tenant_store(db, admin_username=admin_username, store_id=store_id)
    period = normalize_meal_period(meal_period)
    return success(
        data=admin_weekly_menu_preview(db, week_start, store_id=store_id, meal_period=period),
        msg="获取成功",
    )


@router.post("/menu/weekly-slot")
def menu_weekly_slot(
    body: WeeklySlotAssignIn,
    db: SessionDep,
    admin_username: str = Depends(admin_staff_subject),
    store_id: Annotated[int, Query(description="门店 id，默认 1")] = 1,
):
    """设置某周 slot（1–7）对应的菜品；`dish_id` 为空则清空该槽。"""
    _, store_id = require_admin_tenant_store(db, admin_username=admin_username, store_id=store_id)
    assign_weekly_menu_slot(db, body, store_id=store_id)
    return success(msg="周槽位已保存")


@router.post("/menu/day-total-stock")
def menu_day_total_stock(
    body: MenuDayTotalStockIn,
    db: SessionDep,
    admin_username: str = Depends(admin_staff_subject),
    store_id: Annotated[int, Query(description="门店 id，默认 1")] = 1,
):
    """设置该周某一天对应菜品的日总份数；未配置则单次卡不可售；响应含最新日库存拆解。"""
    _, store_id = require_admin_tenant_store(db, admin_username=admin_username, store_id=store_id)
    stock_breakdown = set_weekly_slot_menu_total_stock(db, body, store_id=store_id)
    data = {"stock_breakdown": stock_breakdown} if stock_breakdown is not None else {}
    return success(data=data, msg="日总库存已保存")


@router.post("/settings")
def update_app_settings(
    body: SettingsIn,
    db: SessionDep,
    admin_username: str = Depends(admin_staff_subject),
    store_id: Annotated[int, Query(description="门店 id，默认 1")] = 1,
):
    _, store_id = require_admin_tenant_store(db, admin_username=admin_username, store_id=store_id)
    update_settings(db, body, store_id=store_id)
    return success(msg="设置已更新")


@router.get("/store-config")
def admin_store_config_get(
    db: SessionDep,
    admin_username: str = Depends(admin_full_subject),
    store_id: Annotated[int, Query(description="门店 id，默认 1")] = 1,
):
    """门店基础信息：名称、Logo、地图锚点坐标（GCJ-02）。"""
    _, store_id = require_admin_tenant_store(db, admin_username=admin_username, store_id=store_id)
    cfg = get_store_config(db, store_id=store_id)
    return success(data=dump_model(cfg), msg="获取成功")


@router.put("/store-config")
def admin_store_config_put(
    body: StoreConfigUpdateIn,
    db: SessionDep,
    admin_username: str = Depends(admin_full_subject),
    store_id: Annotated[int, Query(description="门店 id，默认 1")] = 1,
):
    """更新门店配置；未传的字段保持不变（PATCH 语义）。"""
    _, store_id = require_admin_tenant_store(db, admin_username=admin_username, store_id=store_id)
    cfg = update_store_config(db, store_id=store_id, body=body)
    return success(data=dump_model(cfg), msg="已保存")


@router.get("/tenant-pay-config")
def admin_tenant_pay_config_get(
    db: SessionDep,
    admin_username: str = Depends(admin_full_subject),
):
    """本租户特约商户号（服务商密钥在平台 .env）。"""
    tid = require_admin_tenant_id(db, admin_username=admin_username)
    cfg = get_tenant_pay_config_out(db, tid)
    return success(data=dump_model(cfg), msg="获取成功")


@router.put("/tenant-pay-config")
def admin_tenant_pay_config_put(
    body: TenantPayConfigPatchIn,
    db: SessionDep,
    admin_username: str = Depends(admin_full_subject),
):
    """更新本租户特约商户号；未传字段保持不变。"""
    tid = require_admin_tenant_id(db, admin_username=admin_username)
    cfg = patch_tenant_pay_config(db, tid, body)
    return success(data=dump_model(cfg), msg="已保存")


@router.post("/member/address")
def member_address(
    request: Request,
    body: AdminAddressIn,
    db: SessionDep,
    admin_username: str = Depends(admin_staff_subject),
    store_id: Annotated[int, Query(description="门店 id，默认 1")] = 1,
):
    """修改会员地址并触发高德地理编码（失败则清空坐标）。"""
    _, store_id = require_admin_tenant_store(db, admin_username=admin_username, store_id=store_id)
    xf = request.headers.get("x-forwarded-for")
    ip = resolve_request_client_ip(xf, request.client.host if request.client else None)
    member = admin_update_member_address(
        db,
        body.phone,
        body.address,
        operator=admin_username,
        store_id=store_id,
        ip_address=ip,
    )
    return success(data=dump_model(member), msg="地址已更新")
