from decimal import Decimal

from typing import Annotated

from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, UploadFile



from app.core.deps import (
    SessionDep,
    issue_member_token,
    member_auth_scope,
    MemberAuthScope,
    MemberIdScoped,
    public_store_dep,
    PublicStoreContext,
)

from app.core.limiter import limiter

from app.core.tenant_resolve import lookup_tenant_id_by_wx_appid
from app.integrations.wechat_open_platform import jscode2session_via_authorizer
from app.integrations.wechat_mini import (
    WeChatMiniError,
    get_phone_pure_number,
    wx_mini_configured_for_tenant,
)
from app.services.shared.tenant_integration_service import get_merged_wx_credentials

from app.schemas.common import TokenResponse

from app.schemas.member_address import (
    DeliveryRegionCheckIn,
    DeliveryRegionCheckOut,
    MemberAddressCreateIn,
    MemberAddressUpdateIn,
)

from app.schemas.admin import FileUploadOut

from sqlalchemy import select

from app.models.member import Member
from app.models.member_card_order import MemberCardOrder

from app.schemas.user import (
    ActivateIn,
    LeaveIn,
    MemberCardPricesOut,
    MembershipCardTemplateMemberOut,
    ProfilePatchIn,
    RegisterIn,
    UserMemberCardOrderApplyCouponIn,
    UserMemberCardOrderCreateIn,
    UserMemberCardOrderOut,
    WxMiniJsCodeIn,
    WxMiniLoginIn,
    RenewRemindSubscribeGrantOut,
)
from app.schemas.marketing.coupon import UserMemberCouponAvailableOut, UserMemberCouponReminderOut

from app.services.admin.member_delivery_deduction_service import list_member_delivery_deductions
from app.services.shared.oss_upload_service import upload_member_avatar_bytes

from app.services.member.member_address_service import (
    check_coords_in_delivery_region,
    create_address,
    delete_address,
    list_addresses,
    update_address,
)

from app.services.member.member_service import (

    activate_member,

    ensure_member_stub,

    get_member,

    leave_request,

    patch_member_profile,

    register_member,

)

from app.schemas.single_meal_order import SingleMealOrderCreateIn

from app.services.client.member_card_pay_service import (
    apply_member_coupon_to_unpaid_card_order,
    create_miniprogram_member_card_order,
    get_member_card_order_for_user,
    list_member_card_orders_for_user,
    member_cancel_miniprogram_wechat_card_order,
    member_card_order_user_dict,
    prepare_wechat_jsapi_for_member_card_order,
    sync_member_card_from_wechat_or_raise,
)
from app.services.marketing.member_coupon_service import (
    list_available_member_coupons_for_user,
    list_member_card_coupons_for_reminder,
)
from app.services.admin.catalog_admin_service import (
    get_membership_template_row,
    list_membership_templates,
    membership_template_public_dump,
)
from app.services.client.single_meal_balance_pay_service import (
    evaluate_single_meal_balance_pay,
    pay_single_meal_order_with_member_balance,
)
from app.services.order.single_meal_order_service import (
    create_single_meal_order,
    get_member_single_meal_order,
    list_member_single_meal_orders,
    member_cancel_single_meal_order,
    prepare_wechat_jsapi_for_order,
    sync_single_meal_from_wechat_or_raise,
)

from app.services.shared.store_config_service import (
    get_member_card_prices_extended,
    is_address_region_limit_enabled,
)

from app.services.member.member_renew_subscribe_service import grant_renew_remind_quota

from app.integrations.wechat_pay_v2 import resolve_request_client_ip

from app.utils.response import dump_model, page_response, success


def _resolve_wx_login_tenant_id(
    db: SessionDep,
    request: Request,
    store_ctx: PublicStoreContext,
) -> int:
    """
    登录租户解析：默认与公开接口一致（X-Store-Id → tenant）；
    若配置了 AppID 映射且请求带 X-Tenant-Id，做交叉校验。
    """
    from app.core.tenant_resolve import assert_header_tenant_matches_tenant_id

    tenant_id = int(store_ctx.tenant_id)
    assert_header_tenant_matches_tenant_id(db, request, tenant_id=tenant_id)
    appid, _secret = get_merged_wx_credentials(db, tenant_id)
    mapped = lookup_tenant_id_by_wx_appid(db, appid)
    if mapped is not None and int(mapped) != tenant_id:
        raise HTTPException(status_code=403, detail="小程序 AppID 与当前租户不匹配")
    return tenant_id



router = APIRouter(prefix="/user", tags=["会员端"])





@router.post("/wx/mini/login")

@limiter.limit("30/minute")

def login_wx_mini(
    request: Request,
    body: WxMiniLoginIn,
    db: SessionDep,
    store_ctx: PublicStoreContext = Depends(public_store_dep),
):

    """

    微信小程序手机号授权登录：校验 `js_code`，用 `phone_code` 调微信接口取手机号，签发会员 JWT。

    主租户（OK饭）用全局/对接 Secret 直连；SaaS 代授权租户走 authorizer，无需 Secret。

    门店由请求头 ``X-Store-Id`` 解析（未传则默认门店）；可选 ``X-Tenant-Id`` 做 SaaS 交叉校验。

    """

    tenant_id = _resolve_wx_login_tenant_id(db, request, store_ctx)

    if not wx_mini_configured_for_tenant(db, tenant_id):
        raise HTTPException(status_code=503, detail="微信小程序登录未配置或未开放")

    try:

        sess = jscode2session_via_authorizer(
            body.js_code, db=db, tenant_id=tenant_id
        )

        phone = get_phone_pure_number(body.phone_code, db=db, tenant_id=tenant_id)

    except WeChatMiniError as e:

        raise HTTPException(status_code=e.status_code, detail=str(e))

    openid = str(sess.get("openid") or "").strip() or None

    member_id = ensure_member_stub(
        db,
        phone,
        tenant_id=tenant_id,
        store_id=int(store_ctx.store_id),
        wx_mini_openid=openid,
    )

    token = TokenResponse(access_token=issue_member_token(member_id, tenant_id=tenant_id))

    return success(data=dump_model(token), msg="登录成功")


@router.post("/wx/mini/sync-openid")
@limiter.limit("30/minute")
def sync_wx_mini_openid(
    request: Request,
    body: WxMiniJsCodeIn,
    db: SessionDep,
    auth: MemberAuthScope = Depends(member_auth_scope),
):
    """已持会员 JWT 时，用当前小程序会话的 `js_code` 写入 `members.wx_mini_openid`，便于 JSAPI 支付。"""
    _ = request
    member_id = auth.member_id
    member = auth.member
    if not wx_mini_configured_for_tenant(db, int(member.tenant_id)):
        raise HTTPException(status_code=503, detail="微信小程序登录未配置或未开放")
    try:
        sess = jscode2session_via_authorizer(
            body.js_code, db=db, tenant_id=int(member.tenant_id)
        )
    except WeChatMiniError as e:
        raise HTTPException(status_code=e.status_code, detail=str(e))
    openid = str(sess.get("openid") or "").strip()
    if not openid:
        raise HTTPException(status_code=400, detail="微信未返回用户标识，请稍后重试")
    bound_id = db.scalar(
        select(Member.id).where(
            Member.wx_mini_openid == openid,
            Member.deleted_at.is_(None),
            Member.store_id == member.store_id,
        )
    )
    if bound_id is not None and int(bound_id) != int(member_id):
        raise HTTPException(
            status_code=400,
            detail="当前微信已绑定其他会员账号，请使用对应账号登录或联系客服",
        )
    member.wx_mini_openid = openid
    db.commit()
    return success(msg="已同步微信标识")


@router.post("/register")

@limiter.limit("20/minute")

def register(
    request: Request,
    body: RegisterIn,
    db: SessionDep,
    store_ctx: PublicStoreContext = Depends(public_store_dep),
):

    """新成员登记：写入前尝试高德地理编码（无 Key 或失败时坐标为空）。"""

    member = register_member(
        db,
        body,
        tenant_id=int(store_ctx.tenant_id),
        store_id=int(store_ctx.store_id),
    )

    return success(data=dump_model(member), msg="注册成功")





@router.post("/activate")

def activate(body: ActivateIn, db: SessionDep, member_id: MemberIdScoped):

    _ = body

    member = activate_member(db, member_id)

    return success(data=dump_model(member), msg="激活成功")





@router.post("/leave")

def leave(request: Request, body: LeaveIn, db: SessionDep, member_id: MemberIdScoped):

    """请假 / 取消：`clear_tomorrow` 仅取消「明天请假」；`cancel` 清空明天与区间。"""

    ip = resolve_request_client_ip(
        request.headers.get("x-forwarded-for"),
        request.client.host if request.client else None,
    )
    member = leave_request(
        db,
        member_id,
        body.type,
        body.start,
        body.end,
        ip_address=ip,
        meal_period=body.meal_period,
    )

    return success(data=dump_model(member), msg="请假状态已更新")





@router.get("/me")

def read_member_me(db: SessionDep, member_id: MemberIdScoped):

    """当前登录会员档案：JWT sub 为 members.id。"""

    member = get_member(db, member_id)

    return success(data=dump_model(member), msg="获取成功")


@router.get("/member-card-prices")
def read_member_card_prices(db: SessionDep, auth: MemberAuthScope = Depends(member_auth_scope)):
    """周卡/月卡当前标价（与自助开卡下单金额一致，数据来自后台门店配置）。"""
    ext = get_member_card_prices_extended(db, store_id=int(auth.store_id))

    def fmt(d: Decimal) -> str:
        return format(d.quantize(Decimal("0.01")), "f")

    def fmt_opt(d: Decimal | None) -> str | None:
        if d is None:
            return None
        return fmt(d)

    payload = MemberCardPricesOut(
        week_price_yuan=fmt(ext.week_price_yuan),
        month_price_yuan=fmt(ext.month_price_yuan),
        week_list_price_yuan=fmt_opt(ext.week_list_price_yuan),
        month_list_price_yuan=fmt_opt(ext.month_list_price_yuan),
        promotion_active=ext.promotion_active,
    )
    return success(data=dump_model(payload), msg="获取成功")


@router.get("/membership-card-templates/{template_id}")
def read_membership_card_template_public_detail(
    template_id: int,
    db: SessionDep,
    auth: MemberAuthScope = Depends(member_auth_scope),
):
    """当前门店单条会员卡模版（须启用）；用于购卡详情页。"""
    tid = int(auth.member.tenant_id)
    sid = int(auth.store_id)
    row = get_membership_template_row(db, template_id=int(template_id), tenant_id=tid, store_id=sid)
    if not bool(row.is_active):
        raise HTTPException(status_code=404, detail="卡包不存在或已下架")
    item = dump_model(
        MembershipCardTemplateMemberOut.model_validate(membership_template_public_dump(row))
    )
    return success(data=item, msg="获取成功")


@router.get("/membership-card-templates")
def read_membership_card_templates_catalog(
    db: SessionDep, auth: MemberAuthScope = Depends(member_auth_scope)
):
    """当前门店已启用的会员卡模版（划线价/优惠价、餐次与文案）；自律卡包下单金额以 sale_price_yuan 为准。"""
    tid = int(auth.member.tenant_id)
    sid = int(auth.store_id)
    rows = list_membership_templates(db, tenant_id=tid, store_id=sid, active_only=True)
    items = [
        dump_model(MembershipCardTemplateMemberOut.model_validate(membership_template_public_dump(r)))
        for r in rows
    ]
    return success(data=items, msg="获取成功")


@router.get("/me/addresses")
def read_addresses_me(
    db: SessionDep,
    member_id: MemberIdScoped,
    usage: Annotated[str, Query(description="meal=会员送餐地址；retail=果蔬汁/月饼商城收货")] = "meal",
):
    """按用途列出地址；默认仅会员送餐，不含商城收货。"""
    items = list_addresses(db, member_id, usage=usage)
    return success(data=[dump_model(x) for x in items], msg="获取成功")




@router.post("/me/delivery-region/check")
@limiter.limit("60/minute")
def check_delivery_region_me(
    request: Request,
    body: DeliveryRegionCheckIn,
    db: SessionDep,
    auth: MemberAuthScope = Depends(member_auth_scope),
):
    """地图选点是否落在启用配送片区内：命中返回片区 id/名称；未命中 in_region=false。

    门店关闭地址范围限制时直接视为在范围内，小程序不再拦截选点。
    """
    _ = request
    if not is_address_region_limit_enabled(db, int(auth.store_id)):
        payload = DeliveryRegionCheckOut(in_region=True, delivery_region_id=None, region_name=None)
        return success(data=dump_model(payload), msg="校验完成")
    in_region, rid, name = check_coords_in_delivery_region(
        db,
        float(body.location.lng),
        float(body.location.lat),
        tenant_id=int(auth.member.tenant_id),
    )
    payload = DeliveryRegionCheckOut(in_region=in_region, delivery_region_id=rid, region_name=name)
    return success(data=dump_model(payload), msg="校验完成")





@router.post("/me/addresses")

@limiter.limit("30/minute")

def add_address_me(request: Request, body: MemberAddressCreateIn, db: SessionDep, member_id: MemberIdScoped):

    """新增配送地址：须带地图选点坐标（或管理端文案地理编码成功）；首条地址自动设为默认。
    body.usage=retail 时写入商城收货地址，不改写会员送餐默认地址。"""

    ip = resolve_request_client_ip(
        request.headers.get("x-forwarded-for"),
        request.client.host if request.client else None,
    )
    out = create_address(db, member_id, body, ip_address=ip)

    return success(data=dump_model(out), msg="保存成功")





@router.patch("/me/addresses/{address_id}")

def patch_address_me(

    request: Request,

    address_id: int,

    body: MemberAddressUpdateIn,

    db: SessionDep,

    member_id: MemberIdScoped,

):

    ip = resolve_request_client_ip(
        request.headers.get("x-forwarded-for"),
        request.client.host if request.client else None,
    )
    out = update_address(db, member_id, address_id, body, ip_address=ip)

    return success(data=dump_model(out), msg="已更新")





@router.delete("/me/addresses/{address_id}")

def remove_address_me(request: Request, address_id: int, db: SessionDep, member_id: MemberIdScoped):

    ip = resolve_request_client_ip(
        request.headers.get("x-forwarded-for"),
        request.client.host if request.client else None,
    )
    delete_address(db, member_id, address_id, ip_address=ip)

    return success(msg="已删除")




@router.get("/me/delivery-deductions")
def list_delivery_deductions_me(
    db: SessionDep,
    member_id: MemberIdScoped,
    page: int = 1,
    page_size: int = 20,
):
    """消费记录：套餐送达扣次、单次购买（会员卡）扣次与补餐赔付，按业务日倒序。"""
    items, total, total_meal_units = list_member_delivery_deductions(
        db, member_id, page=page, page_size=page_size
    )
    return success(
        data={
            "items": [dump_model(x) for x in items],
            "total": total,
            "total_meal_units": total_meal_units,
            "page": page,
            "page_size": page_size,
        },
        msg="获取成功",
    )





@router.get("/single-orders")
def list_single_orders_me(
    db: SessionDep,
    member_id: MemberIdScoped,
    page: int = 1,
    page_size: int = 20,
    list_status: Annotated[
        str | None,
        Query(description="订单分组：all | pending_pay | pending_delivery（待送达/待取货）| completed"),
    ] = None,
):
    """当前会员的单次点餐订单列表（按下单时间倒序）。"""
    items, total = list_member_single_meal_orders(
        db, member_id, page=page, page_size=page_size, list_status=list_status
    )
    return page_response(
        items=[dump_model(x) for x in items],
        total=total,
        page=page,
        page_size=page_size,
        msg="获取成功",
    )


@router.get("/single-orders/{order_id}")
def read_single_order_me(
    order_id: int,
    db: SessionDep,
    member_id: MemberIdScoped,
):
    """单次点餐订单详情（仅本人）。"""
    out = get_member_single_meal_order(db, member_id, order_id)
    return success(data=dump_model(out), msg="获取成功")


@router.post("/single-orders/{order_id}/cancel")
@limiter.limit("30/minute")
def cancel_single_order_me(
    request: Request,
    order_id: int,
    db: SessionDep,
    member_id: MemberIdScoped,
):
    """会员取消本人单次点餐订单；待发货可取消；微信单原路退款，会员卡次数单退次。"""
    _ = request
    msg = member_cancel_single_meal_order(db, member_id=member_id, order_id=order_id)
    out = get_member_single_meal_order(db, member_id, order_id)
    return success(data=dump_model(out), msg=msg)


@router.post("/single-orders")

@limiter.limit("30/minute")

def create_single_order_me(

    request: Request,

    body: SingleMealOrderCreateIn,

    db: SessionDep,

    member_id: MemberIdScoped,

):

    """单次点餐：创建未支付订单；支付与派单在微信支付回调中完成。随后调 `POST .../pay/wechat-jsapi` 调起支付。"""

    _ = request

    out = create_single_meal_order(db, member_id, body)

    return success(data=dump_model(out), msg="订单已创建，请继续支付")


@router.post("/single-orders/{order_id}/pay/wechat-jsapi")

@limiter.limit("30/minute")

def prepay_single_order_wechat(

    request: Request,

    order_id: int,

    db: SessionDep,

    member_id: MemberIdScoped,

):

    """微信统一下单（JSAPI），返回小程序 `uni.requestPayment` / `wx.requestPayment` 所需字段。"""

    xf = request.headers.get("x-forwarded-for")

    ip = resolve_request_client_ip(xf, request.client.host if request.client else None)

    params = prepare_wechat_jsapi_for_order(db, member_id, order_id, ip)

    return success(data=params, msg="获取支付参数成功")


@router.post("/single-orders/{order_id}/sync-wechat-pay")
@limiter.limit("30/minute")
def sync_single_meal_order_after_pay(
    request: Request,
    order_id: int,
    db: SessionDep,
    member_id: MemberIdScoped,
):
    """
    小程序在 `requestPayment` 成功（`success`）后立即调用：向微信查询订单并执行与支付通知相同的入账逻辑。

    用于弥补异步通知不可达或延迟时「已扣款但订单仍显示未支付」。
    """
    _ = request
    sync_single_meal_from_wechat_or_raise(db, member_id, order_id)
    out = get_member_single_meal_order(db, member_id, order_id)
    return success(data=dump_model(out), msg="支付结果已同步")


@router.get("/single-meal-balance-pay-eligibility")
@limiter.limit("60/minute")
def single_meal_balance_pay_eligibility_me(
    request: Request,
    db: SessionDep,
    member_id: MemberIdScoped,
    quantity: Annotated[int, Query(ge=1, le=50, description="拟购买份数")] = 1,
):
    """周卡/月卡：是否可用剩余次数支付单点（含当日套餐预留次数判断）。"""
    _ = request
    mem = db.get(Member, int(member_id))
    if not mem or mem.deleted_at is not None:
        raise HTTPException(status_code=404, detail="用户不存在")
    ev = evaluate_single_meal_balance_pay(db, mem, quantity=int(quantity))
    return success(
        data={
            "can_use": ev.can_use,
            "message": ev.message,
            "balance": ev.balance,
            "meal_quota_total": ev.meal_quota_total,
            "plan_type": ev.plan_type,
            "reserve_for_today": ev.reserve_for_today,
            "required_balance": ev.required_balance,
        },
        msg="ok",
    )


@router.post("/single-orders/{order_id}/pay/member-balance")
@limiter.limit("30/minute")
def pay_single_order_member_balance_me(
    request: Request,
    order_id: int,
    db: SessionDep,
    member_id: MemberIdScoped,
):
    """会员卡次数支付单次点餐（扣减 balance，0 元实收）。"""
    _ = request
    pay_single_meal_order_with_member_balance(db, member_id=int(member_id), order_id=int(order_id))
    out = get_member_single_meal_order(db, member_id, order_id)
    return success(data=dump_model(out), msg="支付成功")


@router.get("/member-coupons/available")
@limiter.limit("60/minute")
def list_available_member_coupons_me(
    request: Request,
    db: SessionDep,
    member_id: MemberIdScoped,
    biz_type: Annotated[str, Query(description="member_card | single_meal | store_retail")],
    card_kind: Annotated[str | None, Query(description="购卡：周卡/月卡")] = None,
    membership_template_id: Annotated[int | None, Query(ge=1)] = None,
    dish_id: Annotated[int | None, Query(ge=1)] = None,
    quantity: Annotated[int | None, Query(ge=1, le=50)] = None,
    retail_product_id: Annotated[int | None, Query(ge=1)] = None,
    retail_items: Annotated[
        str | None,
        Query(description='商城购物车 JSON：[{"retail_product_id":1,"quantity":2}]'),
    ] = None,
    store_pickup: Annotated[
        bool,
        Query(description="单次点餐：true=门店自提，原价按单点价减门店固定配送费"),
    ] = False,
):
    """结算页可用优惠券列表（按业务线与订单原价预筛）。"""
    _ = request
    mem = db.get(Member, int(member_id))
    if not mem or mem.deleted_at is not None:
        raise HTTPException(status_code=404, detail="用户不存在")
    store_id = int(mem.store_id)
    original: Decimal | None = None
    retail_lines = None
    bt = (biz_type or "").strip()
    if bt == "member_card":
        if membership_template_id is not None:
            tpl = get_membership_template_row(
                db,
                template_id=int(membership_template_id),
                tenant_id=int(mem.tenant_id),
                store_id=store_id,
            )
            price = tpl.sale_price_yuan if tpl.sale_price_yuan is not None else tpl.list_price_yuan
            if price is not None:
                original = Decimal(price).quantize(Decimal("0.01"))
        elif card_kind:
            from app.services.client.member_card_pay_service import card_order_amount_yuan_for_kind

            original = card_order_amount_yuan_for_kind(db, card_kind.strip(), store_id=store_id)
    elif bt == "single_meal" and dish_id is not None:
        from app.models.menu_dish import MenuDish
        from app.services.shared.store_config_service import get_store_base_delivery_fee_yuan

        dish = db.get(MenuDish, int(dish_id))
        if dish and dish.single_order_price_yuan is not None:
            q = max(1, int(quantity or 1))
            unit = Decimal(dish.single_order_price_yuan)
            if store_pickup:
                fee = get_store_base_delivery_fee_yuan(db, store_id=store_id)
                unit = max(Decimal("0.01"), (unit - fee).quantize(Decimal("0.01")))
            original = (unit * Decimal(q)).quantize(Decimal("0.01"))
    elif bt == "store_retail":
        from app.models.store_retail_product import StoreRetailProduct
        from app.services.marketing.coupon_checkout_service import RetailCheckoutLine
        from app.services.retail.retail_order_amount import compute_retail_line_amount
        from app.services.retail.retail_order_lines import merge_retail_order_items
        from app.schemas.store_retail_order import StoreRetailOrderItemIn
        import json

        retail_lines: tuple[RetailCheckoutLine, ...] | None = None
        parsed_items: list[StoreRetailOrderItemIn] = []
        if retail_items:
            try:
                raw = json.loads(retail_items)
                if isinstance(raw, list):
                    for row in raw:
                        if isinstance(row, dict) and row.get("retail_product_id"):
                            parsed_items.append(
                                StoreRetailOrderItemIn(
                                    retail_product_id=int(row["retail_product_id"]),
                                    quantity=max(1, int(row.get("quantity") or 1)),
                                )
                            )
            except (TypeError, ValueError, json.JSONDecodeError):
                raise HTTPException(status_code=400, detail="retail_items 格式无效")
        elif retail_product_id is not None:
            parsed_items = [
                StoreRetailOrderItemIn(
                    retail_product_id=int(retail_product_id),
                    quantity=max(1, int(quantity or 1)),
                )
            ]
        if parsed_items:
            merged = merge_retail_order_items(parsed_items)
            subtotal = Decimal("0")
            line_ctx: list[RetailCheckoutLine] = []
            for it in merged:
                prod = db.get(StoreRetailProduct, int(it.retail_product_id))
                if not prod or int(prod.store_id) != store_id:
                    continue
                from app.models.store_retail_spu import StoreRetailSpu

                spu = db.get(StoreRetailSpu, int(prod.spu_id))
                q = max(1, int(it.quantity))
                unit = Decimal(prod.unit_price_yuan)
                line_amt = compute_retail_line_amount(
                    db,
                    unit_price=unit,
                    quantity=q,
                    store_pickup=bool(store_pickup),
                    store_id=store_id,
                )
                subtotal += line_amt
                line_ctx.append(
                    RetailCheckoutLine(
                        retail_product_id=int(prod.id),
                        retail_category_id=int(spu.category_id)
                        if spu and spu.category_id is not None
                        else None,
                        line_amount_yuan=line_amt,
                    )
                )
            if line_ctx:
                original = subtotal.quantize(Decimal("0.01"))
                retail_lines = tuple(line_ctx)
                retail_product_id = int(line_ctx[0].retail_product_id)
            elif parsed_items:
                raise HTTPException(status_code=400, detail="购物车商品无效或不属于当前门店")

    items = list_available_member_coupons_for_user(
        db,
        member_id=int(member_id),
        store_id=store_id,
        biz_type=bt,
        original_amount_yuan=original,
        card_kind=card_kind,
        membership_template_id=membership_template_id,
        dish_id=dish_id,
        retail_product_id=retail_product_id,
        retail_lines=retail_lines,
    )
    return success(
        data=[dump_model(UserMemberCouponAvailableOut.model_validate(x)) for x in items],
        msg="获取成功",
    )


@router.get("/member-coupons/reminder")
@limiter.limit("60/minute")
def get_member_coupon_reminder_me(
    request: Request,
    db: SessionDep,
    member_id: MemberIdScoped,
):
    """进小程序购卡提醒：购卡线可用券汇总（每用户仅弹窗一次由客户端控制）。"""
    _ = request
    mem = db.get(Member, int(member_id))
    if not mem or mem.deleted_at is not None:
        raise HTTPException(status_code=404, detail="用户不存在")
    payload = list_member_card_coupons_for_reminder(
        db,
        member_id=int(member_id),
        store_id=int(mem.store_id),
    )
    return success(data=dump_model(payload), msg="获取成功")


@router.get("/member-card-orders")
@limiter.limit("60/minute")
def list_member_card_orders_me(
    request: Request,
    db: SessionDep,
    member_id: MemberIdScoped,
    page: int = 1,
    page_size: int = 20,
    list_status: Annotated[
        str | None,
        Query(description="订单分组：all | pending_pay | completed"),
    ] = None,
):
    """商城相关会员工单：周/月/次卡与卡包自助下单记录（按创建时间倒序）。"""
    raw_items, total = list_member_card_orders_for_user(
        db, member_id, page=page, page_size=page_size, list_status=list_status
    )
    items = [UserMemberCardOrderOut.model_validate(x) for x in raw_items]
    return page_response(
        items=[dump_model(x) for x in items],
        total=total,
        page=page,
        page_size=page_size,
        msg="获取成功",
    )


@router.get("/member-card-orders/{order_id}")
@limiter.limit("60/minute")
def get_member_card_order_me(
    request: Request,
    order_id: int,
    db: SessionDep,
    member_id: MemberIdScoped,
):
    """单条商城开卡工单详情（待支付续付、订单页跳转）。"""
    _ = request
    payload = UserMemberCardOrderOut.model_validate(
        get_member_card_order_for_user(db, int(member_id), int(order_id))
    )
    return success(data=dump_model(payload), msg="获取成功")


@router.post("/member-card-orders")
@limiter.limit("30/minute")
def create_member_card_order_me(
    request: Request,
    body: UserMemberCardOrderCreateIn,
    db: SessionDep,
    member_id: MemberIdScoped,
):
    """自助开卡/续卡：创建未缴工单；支付成功后在微信回调中叠加剩余次数与总配额。"""
    _ = request
    row = create_miniprogram_member_card_order(
        db,
        member_id,
        card_kind=body.card_kind.value if body.card_kind else None,
        delivery_start_date=body.delivery_start_date,
        membership_template_id=body.membership_template_id,
        member_coupon_id=body.member_coupon_id,
    )
    payload = UserMemberCardOrderOut.model_validate(member_card_order_user_dict(row))
    return success(data=dump_model(payload), msg="订单已创建，请继续支付")


@router.post("/member-card-orders/{order_id}/apply-coupon")
@limiter.limit("30/minute")
def apply_member_card_order_coupon_me(
    request: Request,
    order_id: int,
    body: UserMemberCardOrderApplyCouponIn,
    db: SessionDep,
    member_id: MemberIdScoped,
):
    """未支付购卡单：绑定/更换优惠券（409 续付场景或支付前换券）。"""
    _ = request
    row = apply_member_coupon_to_unpaid_card_order(
        db,
        member_id,
        order_id,
        body.member_coupon_id,
    )
    payload = UserMemberCardOrderOut.model_validate(member_card_order_user_dict(row))
    return success(data=dump_model(payload), msg="优惠券已更新")


@router.post("/member-card-orders/{order_id}/pay/wechat-jsapi")
@limiter.limit("30/minute")
def prepay_member_card_order_wechat(
    request: Request,
    order_id: int,
    db: SessionDep,
    member_id: MemberIdScoped,
):
    """开卡工单微信统一下单（JSAPI）。"""
    xf = request.headers.get("x-forwarded-for")
    ip = resolve_request_client_ip(xf, request.client.host if request.client else None)
    params = prepare_wechat_jsapi_for_member_card_order(db, member_id, order_id, ip)
    return success(data=params, msg="获取支付参数成功")


@router.post("/member-card-orders/{order_id}/cancel")
@limiter.limit("30/minute")
def cancel_member_card_order_me(
    request: Request,
    order_id: int,
    db: SessionDep,
    member_id: MemberIdScoped,
):
    """会员取消本人未支付的小程序微信开卡工单。"""
    _ = request
    msg = member_cancel_miniprogram_wechat_card_order(
        db, member_id=int(member_id), order_id=int(order_id)
    )
    payload = UserMemberCardOrderOut.model_validate(
        get_member_card_order_for_user(db, int(member_id), int(order_id))
    )
    return success(data=dump_model(payload), msg=msg)


@router.post("/member-card-orders/{order_id}/sync-wechat-pay")
@limiter.limit("30/minute")
def sync_member_card_order_after_pay(
    request: Request,
    order_id: int,
    db: SessionDep,
    member_id: MemberIdScoped,
):
    """
    小程序在 `requestPayment` 成功（`success`）后立即调用：向微信查询订单并执行与支付通知相同的入账逻辑。

    用于弥补异步通知不可达或延迟时「已扣款但次数未到账」。
    """
    _ = request
    sync_member_card_from_wechat_or_raise(db, member_id, order_id)
    row = db.get(MemberCardOrder, order_id)
    if not row or int(row.member_id) != int(member_id):
        raise HTTPException(status_code=404, detail="开卡订单不存在")
    payload = UserMemberCardOrderOut.model_validate(member_card_order_user_dict(row))
    return success(data=dump_model(payload), msg="支付结果已同步")


@router.patch("/profile")

def patch_profile(request: Request, body: ProfilePatchIn, db: SessionDep, member_id: MemberIdScoped):

    updates = body.model_dump(exclude_unset=True)

    if not updates:

        member = get_member(db, member_id)

        return success(data=dump_model(member), msg="获取成功")

    ip = resolve_request_client_ip(
        request.headers.get("x-forwarded-for"),
        request.client.host if request.client else None,
    )

    set_avatar = "avatar_url" in updates

    set_wx = "wechat_name" in updates

    set_name = "name" in updates

    set_plan = "plan_type" in updates

    set_delivery = "delivery_start_date" in updates

    set_defer = "delivery_deferred" in updates

    defer_val = body.delivery_deferred if set_defer else None

    set_pickup = "store_pickup" in updates

    pickup_val = body.store_pickup if set_pickup else None

    avatar_val = updates["avatar_url"] if set_avatar else None

    wechat_val: str | None = None

    if set_wx:

        raw = updates["wechat_name"]

        if raw is None:

            wechat_val = None

        else:

            s = str(raw).strip()

            wechat_val = s[:100] if s else None

    name_val = updates.get("name") if set_name else None

    plan_val = body.plan_type if set_plan else None

    delivery_val = body.delivery_start_date if set_delivery else None

    card_pay_mode_val = body.card_pay_mode if "card_pay_mode" in updates else None

    set_units = "daily_meal_units" in updates
    set_dinner_units = "dinner_daily_meal_units" in updates

    member = patch_member_profile(

        db,

        member_id,

        set_avatar=set_avatar,

        avatar_url=avatar_val,

        set_wechat_name=set_wx,

        wechat_name=wechat_val,

        set_name=set_name,

        name=name_val if isinstance(name_val, str) else None,

        set_plan_type=set_plan,

        plan_type=plan_val,

        set_delivery_start=set_delivery,

        delivery_start_date=delivery_val,

        set_delivery_deferred=set_defer,

        delivery_deferred=defer_val,

        card_pay_mode=card_pay_mode_val,

        set_store_pickup=set_pickup,

        store_pickup=pickup_val,

        set_daily_meal_units=set_units,

        daily_meal_units=body.daily_meal_units if set_units else None,

        set_dinner_daily_meal_units=set_dinner_units,

        dinner_daily_meal_units=body.dinner_daily_meal_units if set_dinner_units else None,

        ip_address=ip,

    )

    return success(data=dump_model(member), msg="资料已更新")


@router.post("/me/subscribe/renew-remind/grant")
def grant_renew_remind_subscribe_quota(db: SessionDep, member_id: MemberIdScoped):
    """
    完善资料页用户同意「续费提醒」订阅消息后调用，额度 +1。
    若当前剩余次数已 <= 低余额阈值，则尝试立即下发一条（成功则额度 -1）。
    """
    member = db.get(Member, int(member_id))
    if not member or member.deleted_at is not None:
        raise HTTPException(status_code=404, detail="用户不存在")
    quota = grant_renew_remind_quota(db, member)
    db.commit()
    return success(
        data=RenewRemindSubscribeGrantOut(wx_renew_remind_quota=quota).model_dump(),
        msg="续费提醒授权已记录",
    )


@router.post("/me/avatar")

@limiter.limit("30/minute")

async def upload_member_avatar_me(

    request: Request,

    member_id: MemberIdScoped,

    file: UploadFile = File(..., description="头像图片"),

):

    """上传会员头像至 OSS（未配置 OSS 时写入本地磁盘，行为与管理端上传一致）。"""

    _ = request

    _ = member_id

    data = await file.read()

    url = upload_member_avatar_bytes(data, file.content_type, file.filename)

    return success(data=dump_model(FileUploadOut(url=url)), msg="上传成功")

