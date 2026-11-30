"""管理端：商城零售订单 API。"""

from typing import Annotated, Literal

from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Query

from app.core.deps import SessionDep, admin_staff_subject, require_admin_tenant_store
from app.schemas.store_retail_order import (
    AdminStoreRetailOrderCreateIn,
    StoreRetailAssignCourierIn,
    StoreRetailBatchAssignCourierIn,
    StoreRetailCancelIn,
    StoreRetailOrderDeliveryPatchIn,
    StoreRetailOrderIdsIn,
    StoreRetailOrderRemarkPatchIn,
    StoreRetailSfBatchDispatchIn,
)
from app.services.admin.retail_pick_summary_service import build_retail_pick_summary
from app.services.admin.store_retail_order_admin_service import (
    admin_accept_store_retail_order,
    admin_revoke_accept_store_retail_order,
    admin_assign_courier_store_retail_order,
    admin_cancel_store_retail_order,
    admin_mark_store_retail_order_delivered,
    admin_resync_store_retail_from_sf_monitor,
    admin_update_store_retail_order_delivery,
    admin_wechat_refund_store_retail_order,
    bulk_admin_assign_courier_store_retail_orders,
    bulk_admin_mark_store_retail_orders_delivered,
    bulk_admin_resync_store_retail_from_sf_monitor,
    bulk_push_store_retail_orders_to_sf,
    create_admin_store_retail_order,
    list_admin_store_retail_orders,
    push_store_retail_order_to_sf,
    update_admin_store_retail_order_remark,
)
from app.utils.response import dump_model, page_response, success

router = APIRouter(prefix="/admin", tags=["管理端-商城订单"])


@router.get("/orders/daily/retail-orders")
def admin_orders_daily_retail_orders(
    db: SessionDep,
    admin_username: str = Depends(admin_staff_subject),
    store_id: Annotated[int, Query(description="门店 id，默认 1")] = 1,
    q: Annotated[str | None, Query(description="会员手机前缀或姓名模糊")] = None,
    fulfillment_phase: Annotated[
        str | None,
        Query(
            description=(
                "配送阶段：awaiting_accept 待接单 / pending_ship 待发货 / "
                "in_delivery 配送中 / delivered 已完成 / after_sale 退单售后"
            ),
        ),
    ] = None,
    page: int = 1,
    page_size: int = 20,
):
    """订单管理：商城零售订单（按配送阶段 Tab 过滤，不按下单日限制）。"""
    _, store_id = require_admin_tenant_store(db, admin_username=admin_username, store_id=store_id)
    items, total = list_admin_store_retail_orders(
        db,
        store_id=store_id,
        q=q,
        fulfillment_phase=fulfillment_phase,
        page=max(1, page),
        page_size=min(max(1, page_size), 100),
    )
    return page_response(
        items=[dump_model(i) for i in items],
        total=total,
        page=page,
        page_size=page_size,
        msg="获取成功",
    )


@router.get("/orders/retail-orders/pick-summary")
def admin_retail_orders_pick_summary(
    db: SessionDep,
    admin_username: str = Depends(admin_staff_subject),
    store_id: Annotated[int, Query(description="门店 id，默认 1")] = 1,
):
    """厨师看板：按 SKU 汇总待备货盒数（已支付 · 已接单 · 待发货）。"""
    _, sid = require_admin_tenant_store(db, admin_username=admin_username, store_id=store_id)
    out = build_retail_pick_summary(db, store_id=int(sid))
    return success(data=dump_model(out), msg="获取成功")


@router.post("/orders/retail-orders")
def admin_create_retail_order(
    body: AdminStoreRetailOrderCreateIn,
    db: SessionDep,
    admin_username: str = Depends(admin_staff_subject),
    store_id: Annotated[int, Query(description="门店 id，默认 1")] = 1,
):
    """商城零售：管理员手动建单（线下/微信/抖音已支付或未支付）。"""
    tid, sid = require_admin_tenant_store(db, admin_username=admin_username, store_id=store_id)
    out = create_admin_store_retail_order(
        db,
        body=body,
        tenant_id=int(tid),
        store_id=int(sid),
        operator=admin_username,
    )
    return success(data=dump_model(out), msg="商城订单已创建")


@router.post("/orders/retail-orders/{order_id}/accept")
def admin_retail_order_accept(
    order_id: int,
    db: SessionDep,
    admin_username: str = Depends(admin_staff_subject),
    store_id: Annotated[int, Query(description="门店 id，默认 1")] = 1,
):
    """商城零售：后台确认接单，进入待发货备货。"""
    _, store_id = require_admin_tenant_store(db, admin_username=admin_username, store_id=store_id)
    try:
        out = admin_accept_store_retail_order(db, order_id=int(order_id), store_id=int(store_id))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    return success(data=dump_model(out), msg="已接单，订单进入待发货")


@router.post("/orders/retail-orders/{order_id}/revoke-accept")
def admin_retail_order_revoke_accept(
    order_id: int,
    db: SessionDep,
    admin_username: str = Depends(admin_staff_subject),
    store_id: Annotated[int, Query(description="门店 id，默认 1")] = 1,
):
    """商城零售：取消接单，订单退回待接单。"""
    _, store_id = require_admin_tenant_store(db, admin_username=admin_username, store_id=store_id)
    try:
        out = admin_revoke_accept_store_retail_order(db, order_id=int(order_id), store_id=int(store_id))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    return success(data=dump_model(out), msg="已取消接单，订单退回待接单")


@router.patch("/orders/retail-orders/{order_id}")
def admin_retail_order_patch_delivery(
    order_id: int,
    body: StoreRetailOrderDeliveryPatchIn,
    db: SessionDep,
    admin_username: str = Depends(admin_staff_subject),
    store_id: Annotated[int, Query(description="门店 id，默认 1")] = 1,
):
    """商城零售：修改配送方式（配送/自提）与收货地址。"""
    _, store_id = require_admin_tenant_store(db, admin_username=admin_username, store_id=store_id)
    try:
        out = admin_update_store_retail_order_delivery(
            db,
            order_id=int(order_id),
            store_id=int(store_id),
            store_pickup=bool(body.store_pickup),
            member_address_id=body.member_address_id,
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    return success(data=dump_model(out), msg="订单已更新")


@router.patch("/orders/retail-orders/{order_id}/remark")
def admin_retail_order_patch_remark(
    order_id: int,
    body: StoreRetailOrderRemarkPatchIn,
    db: SessionDep,
    admin_username: str = Depends(admin_staff_subject),
    store_id: Annotated[int, Query(description="门店 id，默认 1")] = 1,
):
    """商城零售：更新后台备注（不对会员端展示）。"""
    _, store_id = require_admin_tenant_store(db, admin_username=admin_username, store_id=store_id)
    try:
        out = update_admin_store_retail_order_remark(
            db,
            order_id=int(order_id),
            store_id=int(store_id),
            remark=body.remark,
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    return success(data=dump_model(out), msg="备注已更新")


@router.post("/orders/retail-orders/{order_id}/dispatch/sf-retail")
def admin_retail_order_dispatch_sf(
    order_id: int,
    db: SessionDep,
    admin_username: str = Depends(admin_staff_subject),
    store_id: Annotated[int, Query(description="门店 id，默认 1")] = 1,
    dispatch_mode: Annotated[
        Literal["temp", "relay"],
        Query(description="temp=临时单（零售店铺）；relay=接驳单（配送大表店铺）"),
    ] = "temp",
):
    """商城零售：推送到顺丰。temp 走临时单店铺，relay 走接驳单。"""
    _, store_id = require_admin_tenant_store(db, admin_username=admin_username, store_id=store_id)
    try:
        out = push_store_retail_order_to_sf(
            db,
            order_id=int(order_id),
            store_id=int(store_id),
            dispatch_mode=dispatch_mode,
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    return success(data=out, msg=out.get("message", "已推送"))


@router.post("/orders/retail-orders/batch-dispatch/sf-retail")
def admin_retail_orders_batch_dispatch_sf(
    body: StoreRetailSfBatchDispatchIn,
    db: SessionDep,
    admin_username: str = Depends(admin_staff_subject),
    store_id: Annotated[int, Query(description="门店 id，默认 1")] = 1,
):
    """商城零售：批量推顺丰。dispatch_mode=temp 走临时单，relay 走接驳单。"""
    _, store_id = require_admin_tenant_store(db, admin_username=admin_username, store_id=store_id)
    out = bulk_push_store_retail_orders_to_sf(
        db,
        order_ids=[int(x) for x in body.order_ids],
        store_id=int(store_id),
        dispatch_mode=body.dispatch_mode,
    )
    kind = "接驳单" if body.dispatch_mode == "relay" else "临时单"
    return success(data=out, msg=f"批量推送{kind}处理完成")


@router.post("/orders/retail-orders/sync-delivery-status")
def admin_retail_orders_sync_delivery_status(
    db: SessionDep,
    admin_username: str = Depends(admin_staff_subject),
    store_id: Annotated[int, Query(description="门店 id，默认 1")] = 1,
    fulfillment_date: Annotated[
        date | None,
        Query(description="履约日（上海日历日），留空则扫描全部门店未完成顺丰商城单"),
    ] = None,
    max_orders: Annotated[int, Query(description="最多扫描订单条数（1～500）")] = 500,
):
    """
    批量对齐：商城零售订单中，顺丰推送表已回调但未回写到订单的条目。

    取货(≥15)→配送中；妥投(17)→已完成；取消/撤单→顺丰取消。
    """
    _, store_id = require_admin_tenant_store(db, admin_username=admin_username, store_id=store_id)
    mo = max(1, min(500, int(max_orders or 500)))
    out = bulk_admin_resync_store_retail_from_sf_monitor(
        db,
        store_id=store_id,
        max_orders=mo,
        fulfillment_date=fulfillment_date,
    )
    msg = str(out.get("summary") or "同步完成")
    return success(data=out, msg=msg)


@router.post("/orders/retail-orders/{order_id}/sync-delivered-from-sf-monitor")
def admin_retail_order_sync_delivered_from_sf_monitor(
    order_id: int,
    db: SessionDep,
    admin_username: str = Depends(admin_staff_subject),
    store_id: Annotated[int, Query(description="门店 id，默认 1")] = 1,
):
    """商城零售顺丰单：按「顺丰订单监控」状态幂等对齐订单。"""
    _, store_id = require_admin_tenant_store(db, admin_username=admin_username, store_id=store_id)
    try:
        msg = admin_resync_store_retail_from_sf_monitor(
            db,
            order_id=int(order_id),
            store_id=store_id,
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    return success(data=None, msg=msg)


@router.post("/orders/retail-orders/batch-dispatch/store-courier")
def admin_retail_orders_batch_dispatch_courier(
    body: StoreRetailBatchAssignCourierIn,
    db: SessionDep,
    admin_username: str = Depends(admin_staff_subject),
    store_id: Annotated[int, Query(description="门店 id，默认 1")] = 1,
):
    tid, store_id = require_admin_tenant_store(db, admin_username=admin_username, store_id=store_id)
    out = bulk_admin_assign_courier_store_retail_orders(
        db,
        order_ids=[int(x) for x in body.order_ids],
        store_id=int(store_id),
        courier_id=body.courier_id,
        tenant_id=int(tid),
    )
    return success(data=out, msg="批量指派处理完成")


@router.post("/orders/retail-orders/{order_id}/dispatch/store-courier")
def admin_retail_order_dispatch_courier(
    order_id: int,
    body: StoreRetailAssignCourierIn,
    db: SessionDep,
    admin_username: str = Depends(admin_staff_subject),
    store_id: Annotated[int, Query(description="门店 id，默认 1")] = 1,
):
    tid, store_id = require_admin_tenant_store(db, admin_username=admin_username, store_id=store_id)
    try:
        out = admin_assign_courier_store_retail_order(
            db,
            order_id=int(order_id),
            store_id=int(store_id),
            courier_id=body.courier_id,
            tenant_id=int(tid),
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    return success(data=dump_model(out), msg="已指派配送员")


@router.post("/orders/retail-orders/{order_id}/mark-delivered")
def admin_retail_order_mark_delivered(
    order_id: int,
    db: SessionDep,
    admin_username: str = Depends(admin_staff_subject),
    store_id: Annotated[int, Query(description="门店 id，默认 1")] = 1,
):
    _, store_id = require_admin_tenant_store(db, admin_username=admin_username, store_id=store_id)
    try:
        msg = admin_mark_store_retail_order_delivered(db, order_id=int(order_id), store_id=int(store_id))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    return success(data=None, msg=msg)


@router.post("/orders/retail-orders/batch-mark-delivered")
def admin_retail_orders_batch_mark_delivered(
    body: StoreRetailOrderIdsIn,
    db: SessionDep,
    admin_username: str = Depends(admin_staff_subject),
    store_id: Annotated[int, Query(description="门店 id，默认 1")] = 1,
):
    _, store_id = require_admin_tenant_store(db, admin_username=admin_username, store_id=store_id)
    out = bulk_admin_mark_store_retail_orders_delivered(
        db, order_ids=[int(x) for x in body.order_ids], store_id=int(store_id)
    )
    return success(data=out, msg="批量标记完成")


@router.post("/orders/retail-orders/{order_id}/cancel")
def admin_retail_order_cancel(
    order_id: int,
    body: StoreRetailCancelIn,
    db: SessionDep,
    admin_username: str = Depends(admin_staff_subject),
    store_id: Annotated[int, Query(description="门店 id，默认 1")] = 1,
):
    _, store_id = require_admin_tenant_store(db, admin_username=admin_username, store_id=store_id)
    try:
        msg = admin_cancel_store_retail_order(
            db,
            order_id=int(order_id),
            store_id=int(store_id),
            cancel_reason=body.cancel_reason,
            cancel_sf=body.cancel_sf,
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    return success(data=None, msg=msg)


@router.post("/orders/retail-orders/{order_id}/refund/wechat")
def admin_retail_order_refund_wechat(
    order_id: int,
    db: SessionDep,
    admin_username: str = Depends(admin_staff_subject),
    store_id: Annotated[int, Query(description="门店 id，默认 1")] = 1,
):
    """商城零售：微信已支付订单全额原路退款。"""
    _, store_id = require_admin_tenant_store(db, admin_username=admin_username, store_id=store_id)
    try:
        out = admin_wechat_refund_store_retail_order(db, order_id=int(order_id), store_id=int(store_id))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    return success(data=out, msg=out.get("message", "已退款"))
