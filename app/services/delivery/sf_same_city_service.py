"""
顺丰同城推单：配送大表与单点餐聚合为停靠点后提交 `createorder`。

默认一名会员一个停靠点（同址不同会员不合并）；门店开启 ``sf_merge_same_address_push``
时按历史同址口径合并为一单。签名为 ``json + && + dev_id + && + appKey`` 再 MD5→Hex→Base64。
"""

from __future__ import annotations

import logging
import math
import re
import time
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from copy import copy
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from decimal import Decimal
from collections.abc import Callable
from typing import Any
from zoneinfo import ZoneInfo

from fastapi import HTTPException
from sqlalchemy import and_, or_, select, text
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.timeutil import beijing_now_naive, today_shanghai
from app.models.delivery_region import DeliveryRegion
from app.models.member import Member
from app.models.member_address import MemberAddress
from app.models.menu_dish import MenuDish
from app.models.sf_same_city_push import SfSameCityPush
from app.models.single_meal_order import SingleMealOrder
from app.models.store import Store
from app.services.meal_period.lunch_delivery import eligible_members_for_lunch_delivery
from app.services.delivery.delivery_stop_id import (
    compute_sf_push_stop_id,
    member_ids_from_sf_push_snapshot,
)
from app.services.delivery.delivery_sheet_service import (
    _active_regions_meta,
    _filter_members_by_phone_hint,
    _load_retail_sheet_lines,
    _member_line_remarks,
    _resolve_delivery_line,
    home_delivery_stops_for_aggs,
)
from app.services.member.member_address_service import delivery_region_name_map, full_address_line, routing_area_label
from app.services.shared import amap
from app.services.shared.amap import RegeoSnapshot
from app.services.member.member_service import effective_daily_meal_units
from app.services.shared.store_config_service import get_store_config
from app.services.sf_open.client import SfOpenApiError, SfOpenClient
from app.services.sf_open.user_messages import (
    MSG_BALANCE_INSUFFICIENT,
    MSG_PUSH_BUSY,
    MSG_SKIPPED_AFTER_BALANCE,
    classify_sf_push_exception,
    is_sf_balance_insufficient,
    sf_push_user_message,
)
from app.services.shared.tenant_integration_service import merged_sf_integration_namespace
from app.schemas.admin import (
    SfSameCityPreviewOut,
    SfSameCityPreviewRow,
    SfSameCityPushIn,
    SfSameCityPushItemResult,
    SfSameCityPushOut,
    SfSameCityRowBase,
)

logger = logging.getLogger(__name__)

_SH = ZoneInfo("Asia/Shanghai")

# 与 sf_same_city_pushes.push_kind、履约回调分支一致
_SF_PUSH_KIND_SINGLE_MEAL_RETAIL = "single_meal_retail"
# 大表接驳弹窗里，零售单用独立停靠点，便于勾选后单独创单
_RETAIL_SHEET_STOP_PREFIX = "retail-smo-"
# 与订单管理可推顺丰的履约状态一致：待发货、顺丰已取消
_RETAIL_SHEET_PUSHABLE_STATUSES = frozenset({"pending", "sf_cancelled"})
# 批量推单时节流（仅 SF_PUSH_HTTP_CONCURRENCY=1 时生效）
_SF_PUSH_THROTTLE_EVERY = 10
_SF_PUSH_THROTTLE_SEC = 0.25


def _sf_push_request_snapshot(
    preview_row: dict[str, Any],
    pld: dict[str, Any],
    *,
    gset: Any,
    fulfillment_member_ids: list[int] | None = None,
    fulfillment_single_meal_order_ids: list[int] | None = None,
) -> dict[str, Any]:
    """落库：预览行 + 实际发往顺丰的报文（签名可由 ``sf_create_order`` 再算 canonical JSON）。"""
    snap: dict[str, Any] = {
        "preview_row": preview_row,
        "shop_id": str(gset.SF_OPEN_SHOP_ID or "").strip(),
        "dev_id": int(gset.SF_OPEN_DEV_ID),
        "product_type": int(gset.SF_DEFAULT_PRODUCT_TYPE or 1),
        "vehicle_type_code": int(gset.SF_VEHICLE_TYPE_CODE or 1),
        "sf_create_order": pld,
    }
    mids = [int(x) for x in (fulfillment_member_ids or []) if x is not None]
    oids = [int(x) for x in (fulfillment_single_meal_order_ids or []) if x is not None]
    # 显式落库（含空列表），妥投回调仅按快照 id 履约，禁止用「重建大表」推断
    snap["fulfillment_member_ids"] = mids
    snap["fulfillment_single_meal_order_ids"] = oids
    return snap


def _row_regeo_snapshot(row: SfSameCityRowBase) -> RegeoSnapshot | None:
    """按收货坐标逆地理；无坐标或解析失败时返回 None。"""
    if row.recv_lng is None or row.recv_lat is None:
        return None
    try:
        lg = float(row.recv_lng)
        lt = float(row.recv_lat)
        if not (math.isfinite(lg) and math.isfinite(lt)):
            return None
    except (TypeError, ValueError):
        return None
    return amap.fetch_regeo_snapshot(lg, lt)


def _city_name_from_regeo_snap(snap: RegeoSnapshot) -> str | None:
    """从高德逆地理结果提取顺丰 receive.city_name（地级市标准名）。"""
    for muni in ("北京市", "上海市", "天津市", "重庆市"):
        if muni in (snap.province or "")[:8] or (snap.city or "").startswith(muni):
            return muni
    city = (snap.city or "").strip()
    if city:
        return city[:32]
    district = (snap.district or "").strip()
    if district.endswith("市"):
        return district[:32]
    return None


def _address_has_admin_prefix(text: str) -> bool:
    """地址是否已含省/直辖市/地级市前缀，避免重复拼接逆地理前缀。"""
    s = (text or "").strip()
    if not s:
        return False
    for muni in ("北京市", "上海市", "天津市", "重庆市"):
        if muni in s[:16]:
            return True
    if re.search(r"(?:省|自治区)", s[:24]):
        return True
    if re.match(r"^([\u4e00-\u9fff]{2,12}市)", s):
        return True
    return False


def _parse_city_name_from_address_texts(texts: list[str | None]) -> str | None:
    """从地址文案解析地级市名；无法解析时返回 None。"""
    for raw in texts:
        s = (raw or "").strip()
        if not s:
            continue
        for muni in ("北京市", "上海市", "天津市", "重庆市"):
            if muni in s[:16]:
                return muni[:32]
        rm = re.search(r"(?:省|自治区)([\u4e00-\u9fff]{1,12}市)", s)
        if rm:
            return rm.group(1)[:32]
        rm = re.match(r"^([\u4e00-\u9fff]{2,12}市)", s)
        if rm:
            return rm.group(1)[:32]
    return None


def _sf_row_needs_regeo(row: SfSameCityRowBase) -> bool:
    """市名可解析且地址已含行政前缀时跳过高德逆地理，减轻批量推单外呼压力。"""
    texts: list[str | None] = [
        row.map_location_text,
        row.recv_address,
        getattr(row, "address_line", None),
    ]
    line_map = (row.map_location_text or row.recv_address or "").strip()
    line_door = (row.door_detail or row.recv_building or "").strip()
    core = f"{line_map} {line_door}".strip() or line_map
    city_ok = bool(_parse_city_name_from_address_texts(texts))
    addr_ok = bool(core) and _address_has_admin_prefix(core)
    return not (city_ok and addr_ok)


def _sf_receive_city_name(
    row: SfSameCityRowBase, env_city: str, *, snap: RegeoSnapshot | None = None
) -> str:
    """
    顺丰 ``receive.city_name`` 一般使用地级市标准名（如「新乡市」）。
    传入「河南省新乡市」等带省前缀的写法，线上常返回「获取城市信息失败」。
    地址文案无市名时，优先按收货坐标逆地理解析，避免坐标在 A 市却回退租户默认 B 市（顺丰 1018）。
    """
    texts: list[str | None] = [
        row.map_location_text,
        row.recv_address,
        getattr(row, "address_line", None),
    ]
    parsed = _parse_city_name_from_address_texts(texts)
    if parsed:
        return parsed
    regeo_snap = snap if snap is not None else _row_regeo_snapshot(row)
    if regeo_snap:
        from_regeo = _city_name_from_regeo_snap(regeo_snap)
        if from_regeo:
            return from_regeo
    base = (env_city or "").strip()
    if base:
        rm = re.match(r"^.+省([\u4e00-\u9fff]{1,12}市)$", base)
        if rm:
            return rm.group(1)[:32]
        return base[:32]
    return "新乡市"


def _sf_receive_full_address(row: SfSameCityRowBase, *, snap: RegeoSnapshot | None = None) -> str:
    """顺丰 receive.user_address：缺省省市区前缀时按坐标逆地理补全。"""
    line_map = (row.map_location_text or row.recv_address or "").strip()
    line_door = (row.door_detail or row.recv_building or "").strip()
    core = f"{line_map} {line_door}".strip() or (line_map or "")[:200]
    if _address_has_admin_prefix(core):
        return core[:1024]
    regeo_snap = snap if snap is not None else _row_regeo_snapshot(row)
    prefix = (regeo_snap.pca_prefix_line or "").strip() if regeo_snap else ""
    if prefix and not core.startswith(prefix):
        combined = f"{prefix} {core}".strip()
        return combined[:1024]
    return core[:1024]


def _address_line_without_sheet_area(stop_area: str, address_line: str) -> str:
    """配送大表 address_line 为「片区 + 空格 + 详细」；顺丰预览/快照仅要详细段，不要片区前缀。"""
    line = (address_line or "").strip()
    ar = (stop_area or "").strip()
    if ar and line.startswith(f"{ar} "):
        return line[len(ar) + 1 :].strip()
    if ar and line.startswith(ar):
        return line[len(ar) :].strip()
    return line


def _to_unix(dtx: datetime | None) -> int:
    if dtx is None:
        return int(time.time())
    if dtx.tzinfo is None:
        dtx = dtx.replace(tzinfo=_SH)
    return int(dtx.timestamp())


def _second_day_noon_unix_shanghai(base_day: date) -> int:
    """业务日「次日」中午 12:00（上海）；用于顺丰 ``expect_pickup_time`` / ``shop_expect_time`` 等秒级时间戳。"""
    nd = base_day + timedelta(days=1)
    return int(datetime(nd.year, nd.month, nd.day, 12, 0, 0, tzinfo=_SH).timestamp())


def _load_default_address(
    db: Session, member_id: int, default_by_id: dict[int, MemberAddress]
) -> MemberAddress | None:
    a = default_by_id.get(member_id)
    if a is not None:
        return a
    a = db.scalar(
        select(MemberAddress)
        .where(
            and_(
                MemberAddress.member_id == member_id,
                MemberAddress.is_default.is_(True),
                MemberAddress.address_usage == "meal",
            ),
        )
        .limit(1)
    )
    if a is not None:
        return a
    return db.scalar(
        select(MemberAddress)
        .where(
            MemberAddress.member_id == member_id,
            MemberAddress.address_usage == "meal",
        )
        .order_by(MemberAddress.id.asc())
        .limit(1)
    )


def _single_meal_period_match(meal_period: str | None):
    """单次点餐餐段条件：晚餐仅 dinner；午餐兼容历史空值。"""
    from app.models.enums import MealPeriod
    from app.services.meal_period.constants import DEFAULT_MEAL_PERIOD

    period = (meal_period or DEFAULT_MEAL_PERIOD).strip().lower()
    if period == MealPeriod.DINNER.value:
        return SingleMealOrder.meal_period == MealPeriod.DINNER.value
    return or_(
        SingleMealOrder.meal_period == MealPeriod.LUNCH.value,
        SingleMealOrder.meal_period.is_(None),
        SingleMealOrder.meal_period == "",
    )


def _single_order_rows(
    db: Session,
    d: date,
    *,
    store_id: int,
    tenant_id: int,
    meal_period: str | None = None,
) -> list[tuple[SingleMealOrder, Member, MemberAddress, MenuDish | None]]:
    """仅本租户本店、对应餐段的待履约到家单次单；禁止「全部片区」时扫入其它租户（含 OK饭租户 1）。"""
    q = (
        select(SingleMealOrder, Member, MemberAddress, MenuDish)
        .join(Member, SingleMealOrder.member_id == Member.id)
        .join(MemberAddress, SingleMealOrder.member_address_id == MemberAddress.id)
        .outerjoin(MenuDish, SingleMealOrder.dish_id == MenuDish.id)
        .where(
            and_(
                SingleMealOrder.delivery_date == d,
                SingleMealOrder.store_id == int(store_id),
                SingleMealOrder.tenant_id == int(tenant_id),
                Member.store_id == int(store_id),
                Member.tenant_id == int(tenant_id),
                SingleMealOrder.pay_status == "已支付",
                SingleMealOrder.fulfillment_status == "pending",
                SingleMealOrder.store_pickup.is_(False),
                _single_meal_period_match(meal_period),
            )
        )
    )
    return list(db.execute(q).all())


@dataclass
class _Agg:
    stop_id: str
    group_area: str
    address_line: str
    sub_lines: list[dict] = field(default_factory=list)
    # {id, label, qty, member_name, member_phone}
    singles: list[dict] = field(default_factory=list)


def _build_aggs(
    db: Session,
    d: date,
    area_key: str | None,
    phone_key: str | None,
    members: list[Member],
    default_by_id: dict[int, MemberAddress],
    *,
    store_id: int,
    meal_period: str | None = None,
) -> dict[str, _Agg]:
    """到家停靠点聚合：默认按会员拆分；门店开启同址合并时，同地址不同会员并入同一停靠点。"""
    from app.services.meal_period.constants import DEFAULT_MEAL_PERIOD

    st_row = db.get(Store, int(store_id))
    if st_row is None:
        return {}
    tid = int(st_row.tenant_id)
    # 仅本门店开关生效；默认 False，其它门店/租户仍按会员拆单
    merge_same_address = bool(getattr(st_row, "sf_merge_same_address_push", False))

    aggs: dict[str, _Agg] = {}
    m_by_id = {int(m.id): m for m in members}
    period = (meal_period or DEFAULT_MEAL_PERIOD).strip().lower()

    for st in home_delivery_stops_for_aggs(
        db,
        delivery_date=d,
        store_id=int(store_id),
        members=members,
        default_by_id=default_by_id,
        area=area_key,
        phone=phone_key,
        meal_period=period,
    ):
        line_full = (st.address_line or "").strip()
        if not line_full:
            continue
        if not st.members:
            continue
        stop_member_id = int(st.members[0][0].id)
        line = _address_line_without_sheet_area(st.area, line_full)
        sk = compute_sf_push_stop_id(
            d, st.area, line_full, stop_member_id, merge_same_address=merge_same_address
        )
        # 合并模式下同址会落到同一 stop_id，须追加 sub_lines 而不是覆盖
        a = aggs.get(sk)
        if a is None:
            a = _Agg(stop_id=sk, group_area=st.area, address_line=line, sub_lines=[])
            aggs[sk] = a
        for mem, is_del in st.members:
            u = 0
            if not is_del and mem.id in m_by_id:
                u = int(effective_daily_meal_units(m_by_id[mem.id]))
            addr = default_by_id.get(mem.id)
            # 顺丰收件联系人：与地址管理中的收件人/联系电话一致，不用会员登录手机号
            recv_nm = ((addr.contact_name if addr else "") or (mem.name or "")).strip()
            recv_tel = ((addr.contact_phone if addr else "") or (mem.phone or "")).strip()
            a.sub_lines.append(
                {
                    "member_id": int(mem.id),
                    "name": recv_nm,
                    "phone": recv_tel,
                    "units": u,
                    "is_delivered": is_del,
                    "remarks": _member_line_remarks(mem, addr),
                }
            )

    for o, mem, aaddr, dsh in _single_order_rows(
        db, d, store_id=int(store_id), tenant_id=tid, meal_period=period
    ):
        nm = delivery_region_name_map(
            db,
            {int(aaddr.delivery_region_id)} if aaddr.delivery_region_id else set(),
            tenant_id=tid,
        )
        ra = (o.routing_area or "").strip() or routing_area_label(aaddr, nm)
        if area_key and (ra or "").strip() != area_key.strip():
            continue
        rline = _resolve_delivery_line(aaddr, nm)
        line_full = (rline.address_line or "").strip()
        if not line_full:
            continue
        line = (rline.detail or "").strip() or _address_line_without_sheet_area(ra, line_full)
        sk = compute_sf_push_stop_id(
            d, ra, line_full, int(mem.id), merge_same_address=merge_same_address
        )
        if sk not in aggs:
            aggs[sk] = _Agg(stop_id=sk, group_area=ra, address_line=line, sub_lines=[])
        qty = max(1, int(o.quantity or 1))
        label = f"{((dsh.name if dsh else (o.dish_name or '')) or '').strip() or '单点'}x{qty}"
        aggs[sk].singles.append(
            {
                "id": int(o.id),
                "label": label,
                "qty": qty,
                "member_name": ((aaddr.contact_name or "") or (mem.name or "")).strip() or "会员",
                "member_phone": ((aaddr.contact_phone or "") or (mem.phone or "")).strip(),
            }
        )

    out: dict[str, _Agg] = {}
    for sk, a in aggs.items():
        sub = sum(
            int(x.get("units") or 0) for x in a.sub_lines if not x.get("is_delivered")
        )
        sq = sum(int(s.get("qty") or 0) for s in a.singles)
        if sub + sq > 0:
            out[sk] = a
    return out


def _agg_to_row(
    db: Session,
    a: _Agg,
    d: date,
    default_by_id: dict[int, MemberAddress],
    m_by_id: dict[int, Member],
    gset: Any,
    success_member_map: dict[str, set[int]],
    *,
    success_stop_ids: set[str] | None = None,
    include_singles: bool = True,
) -> SfSameCityPreviewRow:
    p_phone = (gset.SF_PICKUP_PHONE or "").strip()
    # 接驳预览把零售单拆成独立行，订阅行不再把单次份数算进重量和备注
    singles = list(a.singles) if include_singles else []
    sub = sum(
        int(x.get("units") or 0) for x in a.sub_lines if not x.get("is_delivered")
    )
    sq = sum(int(x.get("qty") or 0) for x in singles)
    total = max(1, sub + sq)
    wkg = max(0.1, float(gset.SF_KG_PER_MEAL_UNIT) * float(total))

    maddr: MemberAddress | None = None
    for x in a.sub_lines:
        if not x.get("is_delivered") and int(x.get("units") or 0) > 0:
            maddr = _load_default_address(db, int(x["member_id"]), default_by_id)
            break
    if maddr is None and a.sub_lines:
        maddr = _load_default_address(db, int(a.sub_lines[0]["member_id"]), default_by_id)
    if maddr is None and singles:
        o = db.get(SingleMealOrder, singles[0]["id"])
        if o and o.member_address_id:
            maddr = db.get(MemberAddress, o.member_address_id)

    # 与会员地址表一致：收货大地址=地图选点文案；门牌=楼栋/门牌；仅一段时并入 recv_address
    if maddr:
        recv_addr = (maddr.map_location_text or "").strip()
        recv_build = (maddr.door_detail or "").strip()
        if not recv_addr:
            recv_addr = full_address_line(maddr.map_location_text, maddr.door_detail)
            recv_build = ""
    else:
        recv_addr = ""
        recv_build = ""
    if not recv_addr:
        recv_addr = (a.address_line or "").strip() or (a.group_area or "").strip()
    expect_at_default = datetime(d.year, d.month, d.day, 12, 0, 0)

    names: list[str] = []
    tels: list[str] = []
    for x in a.sub_lines:
        if not x.get("is_delivered") and int(x.get("units") or 0) > 0:
            if (x.get("name") or "").strip():
                names.append(x["name"].strip())
            if (x.get("phone") or "").strip():
                tels.append(x["phone"].strip())
    for sng in singles:
        names.append(sng.get("member_name", ""))
        tels.append(sng.get("member_phone", ""))
    names = [n for n in names if n]
    tels = [t for t in tels if t]
    addr_recv_name = (maddr.contact_name or "").strip() if maddr else ""
    addr_recv_phone = (maddr.contact_phone or "").strip() if maddr else ""
    rname = "、".join(dict.fromkeys(names)) if names else (addr_recv_name or "收件人")
    # 默认停靠点地址的 contact_phone 优先（代人点餐时常与登录号不同）
    rphone = addr_recv_phone or (tels[0] if tels else "")

    rmk: list[str] = []
    for x in a.sub_lines:
        mem = m_by_id.get(int(x["member_id"]))
        if mem:
            ad = _load_default_address(db, int(x["member_id"]), default_by_id)
            t = _member_line_remarks(mem, ad)
            if t:
                rmk.append(t)
    for sng in singles:
        rmk.append(sng.get("label", ""))
    rmk_s = "；".join([x for x in rmk if x]) or None

    recv_lng_f: float | None = None
    recv_lat_f: float | None = None
    if maddr and maddr.lng is not None and maddr.lat is not None:
        try:
            lg = float(maddr.lng)
            lt = float(maddr.lat)
            if math.isfinite(lg) and math.isfinite(lt):
                recv_lng_f, recv_lat_f = lg, lt
        except (TypeError, ValueError):
            pass

    mids_ship = _member_ids_receiving_on_agg(db, a)
    dup_member_elsewhere = _member_overlap_with_other_success_stops(
        mids_ship, a.stop_id, success_member_map
    )
    if success_stop_ids is not None:
        pushed = a.stop_id in success_stop_ids or dup_member_elsewhere
    else:
        pushed = _has_success(db, d, a.stop_id, store_id=None) or dup_member_elsewhere
    return SfSameCityPreviewRow(
        stop_id=a.stop_id,
        group_area=a.group_area,
        address_line=a.address_line,
        pickup_phone=p_phone or "（请在 .env 配置 SF_PICKUP_PHONE）",
        map_location_text=recv_addr,
        door_detail=recv_build,
        recv_address=recv_addr,
        recv_building=recv_build,
        recv_lng=recv_lng_f,
        recv_lat=recv_lat_f,
        recv_name=rname[:100],
        recv_phone=(rphone or "—")[:20],
        product_category=(gset.SF_PRODUCT_CATEGORY_LABEL or "餐品").strip(),
        weight_kg=round(wkg, 2),
        push_immediately=False,
        expect_delivery_at=expect_at_default,
        remark=rmk_s,
        is_direct=False,
        vehicle_type=(gset.SF_DEFAULT_VEHICLE_TYPE or "小轿车").strip(),
        is_insured=False,
        goods_value_yuan=None,
        subscription_pending_units=int(sub),
        single_meal_count=int(sq),
        selected=True,
        already_pushed=pushed,
    )


def _has_success(db: Session, d: date, stop_id: str, *, store_id: int | None = None) -> bool:
    clauses = [
        SfSameCityPush.delivery_date == d,
        SfSameCityPush.stop_id == stop_id,
        SfSameCityPush.error_code == 0,
    ]
    if store_id is not None:
        clauses.append(SfSameCityPush.store_id == int(store_id))
    r = db.scalar(select(SfSameCityPush.id).where(and_(*clauses)).limit(1))
    return r is not None


def _has_active_success_push(db: Session, d: date, stop_id: str, *, store_id: int | None = None) -> bool:
    """已成功创单且顺丰侧尚未取消/撤单（仍占用运力，不可再推）。"""
    clauses = [
        SfSameCityPush.delivery_date == d,
        SfSameCityPush.stop_id == stop_id,
        SfSameCityPush.error_code == 0,
        _sf_push_row_active_predicate(),
    ]
    if store_id is not None:
        clauses.append(SfSameCityPush.store_id == int(store_id))
    r = db.scalar(select(SfSameCityPush.id).where(and_(*clauses)).limit(1))
    return r is not None


def _successful_push_stop_ids_set(db: Session, *, store_id: int, d: date) -> set[str]:
    """本门店·业务日已成功创单的停靠点（含已取消单，与 ``_has_success`` 口径一致）。"""
    rows = db.scalars(
        select(SfSameCityPush.stop_id)
        .where(
            and_(
                SfSameCityPush.store_id == int(store_id),
                SfSameCityPush.delivery_date == d,
                SfSameCityPush.error_code == 0,
            )
        )
        .distinct()
    ).all()
    return {str(x) for x in rows}


def _push_kind_filter_clause(push_kind: str | None) -> Any | None:
    """按 push_kind 过滤；None/空表示不过滤；delivery_sheet 兼容历史空值。"""
    k = (push_kind or "").strip()
    if not k:
        return None
    if k == "delivery_sheet":
        return _delivery_sheet_push_kind_predicate()
    return SfSameCityPush.push_kind == k


def _active_success_push_stop_ids_set(
    db: Session, *, store_id: int, d: date, push_kind: str | None = None
) -> set[str]:
    """本门店·业务日已成功创单且未取消的停靠点（占用运力；已取消的不算 already_pushed）。"""
    clauses: list[Any] = [
        SfSameCityPush.store_id == int(store_id),
        SfSameCityPush.delivery_date == d,
        SfSameCityPush.error_code == 0,
        _sf_push_row_active_predicate(),
    ]
    pk = _push_kind_filter_clause(push_kind)
    if pk is not None:
        clauses.append(pk)
    rows = db.scalars(select(SfSameCityPush.stop_id).where(and_(*clauses)).distinct()).all()
    return {str(x) for x in rows}


def _sf_push_row_is_cancelled(row: SfSameCityPush) -> bool:
    """推单行是否已视为取消（与 ``_sf_push_row_cancelled_predicate`` 口径一致）。"""
    if getattr(row, "merchant_cancel_requested_at", None) is not None:
        return True
    st = row.sf_callback_order_status
    if st is None:
        return False
    try:
        return int(st) in (2, 22)
    except (TypeError, ValueError):
        return False


def _cancelled_success_push_id_by_stop(
    db: Session,
    *,
    store_id: int,
    d: date,
    stop_ids: set[str] | None = None,
    push_kind: str | None = "delivery_sheet",
) -> dict[str, int]:
    """
    已创单成功且已取消的停靠点 → 最近一条记录 id。

    取消后重推时覆盖原行，避免同停靠点重复成功记录。
    """
    clauses: list[Any] = [
        SfSameCityPush.store_id == int(store_id),
        SfSameCityPush.delivery_date == d,
        SfSameCityPush.error_code == 0,
        _sf_push_row_cancelled_predicate(),
    ]
    pk = _push_kind_filter_clause(push_kind)
    if pk is not None:
        clauses.append(pk)
    if stop_ids:
        clauses.append(SfSameCityPush.stop_id.in_(list(stop_ids)))
    rows = db.execute(
        select(SfSameCityPush.stop_id, SfSameCityPush.id)
        .where(and_(*clauses))
        .order_by(SfSameCityPush.id.desc())
    ).all()
    out: dict[str, int] = {}
    for stop_id, pid in rows:
        key = str(stop_id)
        if key not in out:
            out[key] = int(pid)
    return out


def _delivery_sheet_push_kind_predicate() -> Any:
    """大表合并推单 push_kind 口径（兼容历史空值）。"""
    return or_(
        SfSameCityPush.push_kind.is_(None),
        SfSameCityPush.push_kind == "",
        SfSameCityPush.push_kind == "delivery_sheet",
    )


def _failed_push_id_by_stop(
    db: Session,
    *,
    store_id: int,
    d: date,
    stop_ids: set[str] | None = None,
    push_kind: str | None = "delivery_sheet",
) -> dict[str, int]:
    """
    创单失败停靠点 → 最近一条失败记录 id。

    批量/手动重推时覆盖原行，避免同停靠点重复失败记录（监控页单条重试走 ``retry_push_id``）。
    """
    clauses: list[Any] = [
        SfSameCityPush.store_id == int(store_id),
        SfSameCityPush.delivery_date == d,
        or_(SfSameCityPush.error_code.is_(None), SfSameCityPush.error_code != 0),
    ]
    pk = _push_kind_filter_clause(push_kind)
    if pk is not None:
        clauses.append(pk)
    if stop_ids:
        clauses.append(SfSameCityPush.stop_id.in_(list(stop_ids)))
    rows = db.execute(
        select(SfSameCityPush.stop_id, SfSameCityPush.id)
        .where(and_(*clauses))
        .order_by(SfSameCityPush.id.desc())
    ).all()
    out: dict[str, int] = {}
    for stop_id, pid in rows:
        key = str(stop_id)
        if key not in out:
            out[key] = int(pid)
    return out


def _sf_push_row_cancelled_predicate() -> Any:
    """与监控页一致：商户 cancel 或顺丰回调已为取消类终态。"""
    return or_(
        SfSameCityPush.merchant_cancel_requested_at.isnot(None),
        SfSameCityPush.sf_callback_order_status.in_((2, 22)),
    )


def _sf_push_row_active_predicate() -> Any:
    """
    已成功创单且未取消（仍占用运力）。

    不可对 ``_sf_push_row_cancelled_predicate`` 直接取反：回调状态为 NULL 时
    ``NOT (status IN (2,22))`` 在 SQL 中为 UNKNOWN，会误排除有效推单。
    """
    return and_(
        SfSameCityPush.merchant_cancel_requested_at.is_(None),
        or_(
            SfSameCityPush.sf_callback_order_status.is_(None),
            SfSameCityPush.sf_callback_order_status.not_in((2, 22)),
        ),
    )


def _member_ids_receiving_on_agg(db: Session, agg: _Agg) -> set[int]:
    """
    本会话停靠点上「实际占顺丰运力」的会员：订阅待送份数>0 + 单点餐（与履约口径一致）。
    用于同一配送日同一会员仅能一次成功创单。
    """
    out: set[int] = set()
    for x in agg.sub_lines:
        if x.get("is_delivered"):
            continue
        if int(x.get("units") or 0) <= 0:
            continue
        out.add(int(x["member_id"]))
    for sng in agg.singles:
        try:
            oid = int(sng["id"])
        except (KeyError, TypeError, ValueError):
            continue
        o = db.get(SingleMealOrder, oid)
        if o is not None and o.member_id is not None:
            out.add(int(o.member_id))
    return out


def _successful_sf_stop_ids(
    db: Session, *, store_id: int, d: date, push_kind: str | None = None
) -> list[str]:
    clauses: list[Any] = [
        SfSameCityPush.store_id == int(store_id),
        SfSameCityPush.delivery_date == d,
        SfSameCityPush.error_code == 0,
        _sf_push_row_active_predicate(),
    ]
    pk = _push_kind_filter_clause(push_kind)
    if pk is not None:
        clauses.append(pk)
    rows = db.scalars(select(SfSameCityPush.stop_id).where(and_(*clauses)).distinct()).all()
    return [str(x) for x in rows]


def _success_stop_member_map(
    db: Session,
    *,
    store_id: int,
    d: date,
    ags_hint: dict[str, _Agg],
    push_kind: str | None = None,
) -> dict[str, set[int]]:
    """已成功创单的每个 stop_id → 收件会员 id 集合（用于跨停靠点去重）。

    优先创单快照 ``fulfillment_member_ids``，以便历史同址合并单在按会员拆分后仍能拦住重复推单。
    """
    m: dict[str, set[int]] = {}
    clauses: list[Any] = [
        SfSameCityPush.store_id == int(store_id),
        SfSameCityPush.delivery_date == d,
        SfSameCityPush.error_code == 0,
        _sf_push_row_active_predicate(),
    ]
    pk = _push_kind_filter_clause(push_kind)
    if pk is not None:
        clauses.append(pk)
    rows = db.scalars(select(SfSameCityPush).where(and_(*clauses))).all()
    for row in rows:
        sid_stop = str(row.stop_id or "")
        if not sid_stop:
            continue
        snap_mids = member_ids_from_sf_push_snapshot(row.request_snapshot)
        if snap_mids:
            m[sid_stop] = set(snap_mids)
            continue
        agg = ags_hint.get(sid_stop)
        if agg is not None:
            m[sid_stop] = _member_ids_receiving_on_agg(db, agg)
    return m


def _member_overlap_with_other_success_stops(
    mids: set[int], current_stop_id: str, success_member_map: dict[str, set[int]]
) -> bool:
    if not mids:
        return False
    for ost, omids in success_member_map.items():
        if ost == current_stop_id:
            continue
        if mids & omids:
            return True
    return False


@contextmanager
def _mysql_named_lock(bind: Any, key: str, *, wait_sec: int):
    """
    MySQL GET_LOCK / RELEASE_LOCK 专用连接。

    不可复用 FastAPI 的 Session 连接：推单流程内多次 ``db.commit()`` 会把连接还池，
    锁仍留在原物理连接上，finally 在另一连接 RELEASE 无效，导致后续请求 30s 后 400。
    """
    with bind.connect() as lock_conn:
        rc = lock_conn.execute(text("SELECT GET_LOCK(:k, :w)"), {"k": key, "w": int(wait_sec)}).scalar()
        if rc != 1:
            yield False
            return
        try:
            yield True
        finally:
            try:
                lock_conn.execute(text("SELECT RELEASE_LOCK(:k)"), {"k": key})
            except Exception:
                logger.warning("RELEASE_LOCK 失败 key=%s", key, exc_info=True)


@contextmanager
def _sf_nightly_auto_push_global_lock(db: Session):
    """多进程/多实例部署时仅一个实例执行 08:50 自动推单；SQLite 等跳过。"""
    bind = db.get_bind()
    if getattr(bind.dialect, "name", "") != "mysql":
        yield True
        return
    with _mysql_named_lock(bind, "okf_sf_nightly_push", wait_sec=5) as acquired:
        if not acquired:
            yield False
            return
        yield True


@contextmanager
def _sf_push_serial_lock(db: Session, *, store_id: int, d: date):
    """
    同一门店 + 配送业务日串行化推单，避免并发请求同时越过「会员未推」校验造成双单。
    MySQL 使用 GET_LOCK；SQLite 等跳过。
    """
    bind = db.get_bind()
    if getattr(bind.dialect, "name", "") != "mysql":
        yield
        return
    key = f"okf_sfpush_{store_id}_{d.isoformat()}"[:64]
    with _mysql_named_lock(bind, key, wait_sec=30) as acquired:
        if not acquired:
            raise ValueError(MSG_PUSH_BUSY)
        yield


@contextmanager
def _sf_retail_order_push_lock(db: Session, *, order_id: int):
    """
    单笔零售推顺丰：按订单 id 串行，防重复创单。

    不使用门店级 ``_sf_push_serial_lock``，避免与大表批量推单或其它零售单互相阻塞
    （原先 HTTP 在门店锁内可达 45s，并发推单会排队 30s 后直接 400）。
    """
    bind = db.get_bind()
    if getattr(bind.dialect, "name", "") != "mysql":
        yield
        return
    key = f"okf_sf_retail_{int(order_id)}"[:64]
    with _mysql_named_lock(bind, key, wait_sec=5) as acquired:
        if not acquired:
            raise ValueError(f"订单 #{int(order_id)} 正在推单中，请稍候再试")
        yield


def aggs_for_delivery_date(
    db: Session,
    d: date,
    *,
    store_id: int | None = None,
    meal_period: str | None = None,
) -> dict[str, _Agg]:
    """当日全部停靠点聚合（与同业务日顺丰预览/履约同源）。"""
    from app.services.meal_period.constants import DEFAULT_MEAL_PERIOD
    from app.services.meal_period.card_eligibility import filter_members_for_sheet_view
    from app.models.enums import DeliverySheetView, MealPeriod

    sid = int(store_id) if store_id is not None else int(get_settings().DEFAULT_STORE_ID)
    st_row = db.get(Store, sid)
    tid = int(st_row.tenant_id) if st_row is not None else None
    period = (meal_period or DEFAULT_MEAL_PERIOD).strip().lower()
    if period == MealPeriod.DINNER.value:
        from app.services.dinner.eligibility import eligible_members_for_dinner_delivery

        members, default_by_id = eligible_members_for_dinner_delivery(
            db, delivery_date=d, delivery_region_id=None, store_id=sid, tenant_id=tid
        )
    else:
        members, default_by_id = eligible_members_for_lunch_delivery(
            db, delivery_date=d, delivery_region_id=None, store_id=sid, tenant_id=tid
        )
    mlist = list(members)
    return _build_aggs(db, d, None, None, mlist, default_by_id, store_id=sid, meal_period=period)


def load_agg_for_stop_id(
    db: Session,
    d: date,
    stop_id: str,
    *,
    store_id: int | None = None,
    ags_hint: dict[str, _Agg] | None = None,
    meal_period: str | None = None,
) -> _Agg | None:
    """
    按业务日与停靠点 id 解析聚合行。
    传入 ``ags_hint`` 时直接查表，避免重复构建整张配送大表。
    """
    if ags_hint is not None:
        return ags_hint.get(stop_id)
    return aggs_for_delivery_date(db, d, store_id=store_id, meal_period=meal_period).get(stop_id)


def _instant_sf_shop_configured(db: Session, *, store_id: int, tenant_id: int) -> bool:
    """及时单账号：门店零售 shop + 租户开发者/取件参数。"""
    st_row = db.get(Store, int(store_id))
    if not st_row:
        return False
    retail_shop = (getattr(st_row, "sf_retail_push_shop_id", None) or "").strip()
    if not retail_shop:
        return False
    gset = merged_sf_integration_namespace(db, int(tenant_id))
    return bool(
        gset.SF_OPEN_DEV_ID
        and (gset.SF_OPEN_SECRET or "").strip()
        and (gset.SF_PICKUP_PHONE or "").strip()
        and (gset.SF_PICKUP_ADDRESS or "").strip()
    )


def _apply_instant_sf_shop_gset(gset: Any, st_row: Store) -> Any:
    """大表推送及时单：改用门店「零售推顺丰店铺ID」，与预约 bulk 推单的租户 shop 区分。"""
    retail_shop = (getattr(st_row, "sf_retail_push_shop_id", None) or "").strip()
    if not retail_shop:
        raise ValueError(
            "请先在「门店设置」填写「零售推顺丰店铺ID」（及时单账号；与大表预约推单的顺丰店铺编号区分）"
        )
    gset = copy(gset)
    gset.SF_OPEN_SHOP_ID = retail_shop
    if getattr(st_row, "sf_retail_push_shop_type", None) is not None:
        gset.SF_OPEN_SHOP_TYPE = int(st_row.sf_retail_push_shop_type)
    return gset


def retail_sheet_stop_id(order_id: int) -> str:
    """与订单管理零售推单、配送大表零售停靠点同一 id。"""
    return f"{_RETAIL_SHEET_STOP_PREFIX}{int(order_id)}"


def parse_retail_sheet_stop_id(stop_id: str | None) -> int | None:
    """``retail-smo-{订单id}`` → 订单 id；其它停靠点返回 None。"""
    raw = str(stop_id or "")
    if not raw.startswith(_RETAIL_SHEET_STOP_PREFIX):
        return None
    tail = raw[len(_RETAIL_SHEET_STOP_PREFIX) :]
    if not tail.isdigit():
        return None
    oid = int(tail)
    return oid if oid > 0 else None


def retail_sheet_row_can_push(
    *,
    delivered: bool,
    fulfillment_status: str | None,
    active_push: bool,
) -> bool:
    """大表接驳清单里，这笔零售能否勾选推送。已送达、在途或仍有进行中的顺丰单不可再推。"""
    if delivered or active_push:
        return False
    return str(fulfillment_status or "").strip().lower() in _RETAIL_SHEET_PUSHABLE_STATUSES


def _active_success_stop_ids_among(
    db: Session,
    *,
    store_id: int,
    d: date,
    stop_ids: set[str],
) -> set[str]:
    """给定停靠点里，哪些仍有未取消的成功创单（不限 push_kind）。"""
    if not stop_ids:
        return set()
    rows = db.scalars(
        select(SfSameCityPush.stop_id).where(
            and_(
                SfSameCityPush.store_id == int(store_id),
                SfSameCityPush.delivery_date == d,
                SfSameCityPush.stop_id.in_(list(stop_ids)),
                SfSameCityPush.error_code == 0,
                _sf_push_row_active_predicate(),
            )
        )
    ).all()
    return {str(x) for x in rows}


def _standalone_retail_preview_rows(
    db: Session,
    *,
    delivery_date: date,
    store_id: int,
    tenant_id: int,
    area: str | None,
    phone: str | None,
    meal_period: str,
    gset: Any,
) -> list[SfSameCityPreviewRow]:
    """
    配送大表上的到家零售单，按订单一行放进接驳/及时推单清单。

    与大表同一套片区、手机、餐段口径（含无地址、顺丰已取消）。
    门店自提不发顺丰，不进清单。已送达或在途的行仍显示，但勾选框禁用。
    """
    active_names, known_ids, _codes = _active_regions_meta(db, tenant_id=int(tenant_id))
    lines = _load_retail_sheet_lines(
        db,
        delivery_date=delivery_date,
        store_id=int(store_id),
        tenant_id=int(tenant_id),
        meal_period=meal_period,
        area_name=area,
        phone=phone,
        known_ids=known_ids,
        known_names=set(active_names),
    )
    home_lines = [ln for ln in lines if not ln.store_pickup]
    if not home_lines:
        return []
    order_ids = [int(ln.order_id) for ln in home_lines]
    orders = db.scalars(select(SingleMealOrder).where(SingleMealOrder.id.in_(order_ids))).all()
    order_by_id = {int(o.id): o for o in orders}
    addr_ids = {
        int(o.member_address_id)
        for o in orders
        if o.member_address_id is not None
    }
    addr_by_id: dict[int, MemberAddress] = {}
    if addr_ids:
        addrs = db.scalars(select(MemberAddress).where(MemberAddress.id.in_(list(addr_ids)))).all()
        addr_by_id = {int(a.id): a for a in addrs}
    stop_ids = {retail_sheet_stop_id(oid) for oid in order_ids}
    active_stops = _active_success_stop_ids_among(
        db, store_id=int(store_id), d=delivery_date, stop_ids=stop_ids
    )
    p_phone = (gset.SF_PICKUP_PHONE or "").strip() or "（请在 .env 配置 SF_PICKUP_PHONE）"
    kg_unit = float(getattr(gset, "SF_KG_PER_MEAL_UNIT", None) or 0.5)
    expect_at_default = datetime(
        delivery_date.year, delivery_date.month, delivery_date.day, 12, 0, 0
    )
    out: list[SfSameCityPreviewRow] = []
    for ln in home_lines:
        order = order_by_id.get(int(ln.order_id))
        if order is None:
            continue
        stop_id = retail_sheet_stop_id(int(ln.order_id))
        addr = addr_by_id.get(int(order.member_address_id)) if order.member_address_id else None
        if addr is not None:
            recv_addr = (addr.map_location_text or "").strip()
            recv_build = (addr.door_detail or "").strip()
            if not recv_addr:
                recv_addr = full_address_line(addr.map_location_text, addr.door_detail)
                recv_build = ""
        else:
            recv_addr = ""
            recv_build = ""
        if not recv_addr:
            recv_addr = (ln.address_line or "").strip() or (ln.area or "").strip()
        recv_lng_f: float | None = None
        recv_lat_f: float | None = None
        if addr is not None and addr.lng is not None and addr.lat is not None:
            try:
                lg = float(addr.lng)
                lt = float(addr.lat)
                if math.isfinite(lg) and math.isfinite(lt):
                    recv_lng_f, recv_lat_f = lg, lt
            except (TypeError, ValueError):
                pass
        qty = max(1, int(ln.quantity or 1))
        dish = (ln.dish_title or "餐品").strip() or "餐品"
        fs = str(order.fulfillment_status or "").strip().lower()
        active_push = stop_id in active_stops
        can_push = retail_sheet_row_can_push(
            delivered=bool(ln.is_delivered),
            fulfillment_status=fs,
            active_push=active_push,
        )
        extra = (ln.remarks or "").strip()
        remark = f"零售 {dish}×{qty}"
        if extra:
            remark = f"{remark}；{extra}"
        rname = (ln.name or "").strip() or "收件人"
        rphone = (ln.phone or "").strip()
        if addr is not None:
            rname = (addr.contact_name or "").strip() or rname
            rphone = (addr.contact_phone or "").strip() or rphone
        wkg = max(0.1, kg_unit * float(qty))
        out.append(
            SfSameCityPreviewRow(
                stop_id=stop_id,
                group_area=ln.area or "",
                address_line=(ln.address_line or "").strip(),
                pickup_phone=p_phone,
                map_location_text=recv_addr,
                door_detail=recv_build,
                recv_address=recv_addr,
                recv_building=recv_build,
                recv_lng=recv_lng_f,
                recv_lat=recv_lat_f,
                recv_name=rname[:100],
                recv_phone=(rphone or "—")[:20],
                product_category=dish[:80],
                weight_kg=round(wkg, 2),
                # 零售接驳/及时都是立即创单，不走预约期望送达
                push_immediately=True,
                expect_delivery_at=expect_at_default,
                remark=remark[:2000],
                is_direct=False,
                vehicle_type=(gset.SF_DEFAULT_VEHICLE_TYPE or "小轿车").strip(),
                is_insured=False,
                goods_value_yuan=None,
                subscription_pending_units=0,
                single_meal_count=qty,
                selected=can_push,
                already_pushed=active_push,
                # 已送达、配送中等不能再推，但仍要出现在清单里
                selection_locked=not can_push,
            )
        )
    return out


def _build_sf_same_city_preview_bundle(
    db: Session,
    *,
    delivery_date: date,
    store_id: int,
    area: str | None = None,
    phone: str | None = None,
    meal_period: str | None = None,
) -> tuple[list[SfSameCityPreviewRow], dict[str, _Agg], bool, bool]:
    """单次构建停靠点聚合 + 预览行（预览页与定时自动推单共用）。"""
    from app.services.meal_period.constants import DEFAULT_MEAL_PERIOD
    from app.services.meal_period.card_eligibility import filter_members_for_sheet_view
    from app.models.enums import DeliverySheetView, MealPeriod

    st = db.get(Store, int(store_id))
    if not st or not st.is_active:
        raise HTTPException(status_code=404, detail="门店不存在或已停用")
    tid = int(st.tenant_id)
    d = delivery_date
    akey = (area or "").strip() or None
    pkey = (phone or "").strip() or None
    reg_id = None
    if akey:
        rid = db.scalar(
            select(DeliveryRegion.id).where(
                DeliveryRegion.name == akey,
                DeliveryRegion.tenant_id == tid,
            )
        )
        if rid is not None:
            reg_id = int(rid)
    period = (meal_period or DEFAULT_MEAL_PERIOD).strip().lower()
    if period == MealPeriod.DINNER.value:
        from app.services.dinner.eligibility import eligible_members_for_dinner_delivery
        from app.services.delivery.sf_order_fulfillment_service import SF_PUSH_KIND_DINNER_DELIVERY_SHEET

        members, default_by_id = eligible_members_for_dinner_delivery(
            db,
            delivery_date=d,
            delivery_region_id=reg_id,
            store_id=int(store_id),
            tenant_id=tid,
        )
        sheet_push_kind = SF_PUSH_KIND_DINNER_DELIVERY_SHEET
    else:
        from app.services.delivery.sf_order_fulfillment_service import SF_PUSH_KIND_DELIVERY_SHEET

        members, default_by_id = eligible_members_for_lunch_delivery(
            db,
            delivery_date=d,
            delivery_region_id=reg_id,
            store_id=int(store_id),
            tenant_id=tid,
        )
        sheet_push_kind = SF_PUSH_KIND_DELIVERY_SHEET
    mlist = list(members)
    if pkey:
        mlist = _filter_members_by_phone_hint(mlist, pkey)
    m_by_id = {int(m.id): m for m in mlist}

    ags = _build_aggs(db, d, akey, pkey, mlist, default_by_id, store_id=int(store_id), meal_period=period)
    success_member_map = _success_stop_member_map(
        db, store_id=int(store_id), d=d, ags_hint=ags, push_kind=sheet_push_kind
    )
    success_stop_ids = _active_success_push_stop_ids_set(
        db, store_id=int(store_id), d=d, push_kind=sheet_push_kind
    )
    gset = merged_sf_integration_namespace(db, tid)
    # 订阅行不含零售份数；零售按订单一行追加，弹窗里可单独勾选
    rows = [
        _agg_to_row(
            db,
            ag,
            d,
            default_by_id,
            m_by_id,
            gset,
            success_member_map,
            success_stop_ids=success_stop_ids,
            include_singles=False,
        )
        for ag in ags.values()
    ]
    rows = [r for r in rows if int(r.subscription_pending_units or 0) > 0]
    rows.extend(
        _standalone_retail_preview_rows(
            db,
            delivery_date=d,
            store_id=int(store_id),
            tenant_id=tid,
            area=akey,
            phone=pkey,
            meal_period=period,
            gset=gset,
        )
    )
    rows.sort(key=lambda r: (r.group_area or "", r.address_line or "", r.stop_id))
    sf_configured = bool(
        gset.SF_OPEN_DEV_ID and gset.SF_OPEN_SHOP_ID and (gset.SF_OPEN_SECRET or "").strip()
    )
    instant_sf_configured = _instant_sf_shop_configured(db, store_id=int(store_id), tenant_id=tid)
    return rows, ags, sf_configured, instant_sf_configured


def preview_sf_same_city(
    db: Session,
    *,
    delivery_date: date | None = None,
    area: str | None = None,
    phone: str | None = None,
    store_id: int | None = None,
) -> SfSameCityPreviewOut:
    sid = int(store_id) if store_id is not None else int(get_settings().DEFAULT_STORE_ID)
    d = delivery_date or today_shanghai()
    rows, ags, sf_configured, instant_sf_configured = _build_sf_same_city_preview_bundle(
        db, delivery_date=d, store_id=sid, area=area, phone=phone
    )
    _assert_sf_preview_rows_ready(db, rows=rows, ags=ags, delivery_date=d)
    return SfSameCityPreviewOut(
        delivery_date=d.isoformat(),
        rows=rows,
        sf_configured=sf_configured,
        instant_sf_configured=instant_sf_configured,
    )


def preview_sf_dinner_same_city(
    db: Session,
    *,
    delivery_date: date | None = None,
    area: str | None = None,
    phone: str | None = None,
    store_id: int | None = None,
) -> SfSameCityPreviewOut:
    """晚餐配送大表顺丰预览（与午餐 preview 隔离，独立 push_kind）。"""
    from app.models.enums import MealPeriod

    sid = int(store_id) if store_id is not None else int(get_settings().DEFAULT_STORE_ID)
    d = delivery_date or today_shanghai()
    rows, ags, sf_configured, instant_sf_configured = _build_sf_same_city_preview_bundle(
        db,
        delivery_date=d,
        store_id=sid,
        area=area,
        phone=phone,
        meal_period=MealPeriod.DINNER.value,
    )
    _assert_sf_preview_rows_ready(db, rows=rows, ags=ags, delivery_date=d)
    return SfSameCityPreviewOut(
        delivery_date=d.isoformat(),
        rows=rows,
        sf_configured=sf_configured,
        instant_sf_configured=instant_sf_configured,
    )


def _strip_sf_remark_noise(text: str) -> str:
    """去掉历史/冗余备注片段（车型、类别、外部落地配、期望送达等）。"""
    s = (text or "").strip()
    if not s:
        return ""
    for pat in (
        r"车型[:：][^；;]*",
        r"类别[:：][^；;]*",
        r"外部落地配",
        r"期望送达[^；;]*",
    ):
        s = re.sub(pat, "", s)
    s = re.sub(r"[；;]{2,}", "；", s)
    return s.strip("；; ").strip()


def _subscription_remarks_from_agg(agg: _Agg | None) -> str | None:
    """大表订阅推单：仅合并待送会员的用户备注与地址备注（不含单次点餐标签）。"""
    if agg is None:
        return None
    parts: list[str] = []
    for x in agg.sub_lines:
        if x.get("is_delivered"):
            continue
        if int(x.get("units") or 0) <= 0:
            continue
        t = _strip_sf_remark_noise(str(x.get("remarks") or ""))
        if t:
            parts.append(t)
    seen: set[str] = set()
    uniq: list[str] = []
    for p in parts:
        if p not in seen:
            seen.add(p)
            uniq.append(p)
    return "；".join(uniq) if uniq else None


def _strip_single_meal_labels_from_remark(text: str) -> str:
    """去掉备注中的单次点餐标签（如「宫保鸡丁x1」），订阅合并单不需要。"""
    parts = [p.strip() for p in re.split(r"[；;]", text or "") if p.strip()]
    kept = [p for p in parts if not re.search(r"x\d+$", p, flags=re.IGNORECASE)]
    return "；".join(kept)


def _resolve_delivery_sheet_push_remark(
    item_remark: str | None,
    agg: _Agg | None,
) -> str | None:
    """大表推单备注：优先订阅会员用户/地址备注；保留管理端改写或追加的商家说明。"""
    sub_remark = _subscription_remarks_from_agg(agg)
    raw_item_remark = _strip_single_meal_labels_from_remark(
        _strip_sf_remark_noise((item_remark or "").strip())
    )
    if sub_remark and raw_item_remark:
        if raw_item_remark == sub_remark or sub_remark in raw_item_remark:
            return raw_item_remark or sub_remark
        if len(raw_item_remark) > len(sub_remark):
            return raw_item_remark
        return sub_remark
    return sub_remark or raw_item_remark or None


def _build_sf_delivery_sheet_remark(*, meal_count: int, remark: str | None) -> str:
    """顺丰骑士端备注：份数 + 用户/地址备注；不传车型、类别、期望送达等文案。"""
    meal_note = f"{max(1, int(meal_count))}份餐"
    rmk0 = _strip_sf_remark_noise((remark or "").strip())
    return f"{meal_note} {rmk0}".strip() if rmk0 else meal_note


def _sf_product_display_name(row: SfSameCityRowBase, *, n_meals: int, gset: Any) -> str:
    """货品名称：订阅合并单用「餐品」；零售/单点保留菜品名，不写「外部落地配」。"""
    cat = (row.product_category or "").strip()
    generic = (gset.SF_PRODUCT_CATEGORY_LABEL or "餐品").strip()
    if not cat or cat in (generic, "外部落地配"):
        return f"餐品{n_meals}份"
    return f"{cat[:80]} {n_meals}份"[:200]


def _sf_order_source(store: Any, gset: Any) -> str:
    """顺丰骑士端「来源」(createorder.order_source)：优先租户门店名，未配置再回退全局 SF_ORDER_SOURCE。"""
    name = (getattr(store, "store_name", None) or "").strip()
    fallback = str(getattr(gset, "SF_ORDER_SOURCE", None) or "").strip()
    return (name or fallback or "OKFOOD")[:12]


def _create_order_payload(
    row: SfSameCityRowBase,
    *,
    shop_order_id: str,
    gset: Any,
    store: Any,
    now_ts: int,
    delivery_date: date,
) -> dict[str, Any]:
    n_meals = max(1, int(row.subscription_pending_units) + int(row.single_meal_count))
    w_gram = int(float(row.weight_kg) * 1000)
    total_fen = n_meals * 100
    is_appoint = 0 if row.push_immediately else 1
    expect_ts = 0
    if is_appoint and row.expect_delivery_at is not None:
        expect_ts = _to_unix(row.expect_delivery_at)
    is_insu = 1 if row.is_insured else 0
    decl = None
    if is_insu and row.goods_value_yuan is not None:
        decl = int(Decimal(str(row.goods_value_yuan)) * 100)
    rmk_final = _build_sf_delivery_sheet_remark(meal_count=n_meals, remark=row.remark)

    # 无会员坐标时的回退中心点（河南省新乡市，GCJ-02 约值，与默认 SF_CITY_NAME 一致）
    recv_lng, recv_lat = 113.883991, 35.303257
    if row.recv_lng is not None and row.recv_lat is not None:
        try:
            lg = float(row.recv_lng)
            lt = float(row.recv_lat)
            if math.isfinite(lg) and math.isfinite(lt):
                recv_lng, recv_lat = lg, lt
        except (TypeError, ValueError):
            pass
    s_lng = float(store.store_lng) if store and store.store_lng is not None else 113.883991
    s_lat = float(store.store_lat) if store and store.store_lat is not None else 35.303257

    def _coord_str(v: float) -> str:
        return f"{float(v):.6f}"

    p_phone = (gset.SF_PICKUP_PHONE or "").strip()
    p_addr = (gset.SF_PICKUP_ADDRESS or "").strip() or f"{(getattr(store, 'store_name', None) or '门店')}"

    regeo_snap = _row_regeo_snapshot(row) if _sf_row_needs_regeo(row) else None
    rec_full = _sf_receive_full_address(row, snap=regeo_snap)
    env_city = (gset.SF_CITY_NAME or "").strip()

    body: dict[str, Any] = {
        "dev_id": int(gset.SF_OPEN_DEV_ID),
        "shop_id": str(gset.SF_OPEN_SHOP_ID or "").strip(),
        "shop_type": int(gset.SF_OPEN_SHOP_TYPE or 1),
        "shop_order_id": str(shop_order_id)[:64],
        "order_source": _sf_order_source(store, gset),
        "order_time": int(now_ts),
        "is_appoint": is_appoint,
        "is_insured": is_insu,
        "rider_pick_method": 1,
        "return_flag": 7,
        "lbs_type": 2,
        "pay_type": 1,
        "push_time": int(now_ts),
        "version": int(gset.SF_API_VERSION or 17),
        "vehicle_type": int(gset.SF_VEHICLE_TYPE_CODE or 1),
        "order_sequence": str(shop_order_id)[-6:],
        "remark": rmk_final[:500],
    }
    if is_appoint and expect_ts:
        body["appoint_type"] = 1
        body["expect_time"] = int(expect_ts)
        # 用户期望上门时间 / 商家期望送达（骑士端展示、非考核字段）：业务日次日 12:00，秒级时间戳
        second_noon = _second_day_noon_unix_shanghai(delivery_date)
        body["shop_expect_time"] = str(int(second_noon))
    if decl is not None:
        body["declared_value"] = int(decl)
    body["is_person_direct"] = 1 if row.is_direct else 0
    body["receive"] = {
        "user_name": (row.recv_name or "收件人")[:64],
        "user_phone": (row.recv_phone or "")[:20],
        "user_lng": _coord_str(recv_lng),
        "user_lat": _coord_str(recv_lat),
        "user_address": rec_full,
        "city_name": _sf_receive_city_name(row, env_city, snap=regeo_snap),
    }
    body["shop"] = {
        "shop_name": (getattr(store, "store_name", None) or "门店")[:128],
        "shop_phone": p_phone[:20],
        "shop_address": p_addr[:200],
        "shop_lng": _coord_str(s_lng),
        "shop_lat": _coord_str(s_lat),
    }
    body["order_detail"] = {
        "total_price": int(total_fen),
        "product_type": int(gset.SF_DEFAULT_PRODUCT_TYPE or 1),
        "weight_gram": int(w_gram),
        "product_num": int(n_meals),
        "product_type_num": 1,
        "user_money": int(total_fen),
        "shop_money": 0,
        "product_detail": [
            {
                "product_name": _sf_product_display_name(row, n_meals=n_meals, gset=gset),
                "product_num": int(n_meals),
            }
        ],
    }
    return body


@dataclass
class _PreparedSfPush:
    item: SfSameCityPreviewRow
    stop_id: str
    soid: str
    snap_db: dict[str, Any]
    pld: dict[str, Any]
    agg_cur: _Agg | None
    member_ids: set[int]
    existing_push_id: int | None = None


def _fulfillment_ids_from_agg(db: Session, agg: _Agg | None) -> tuple[list[int], list[int], set[int]]:
    ff_mids: list[int] = []
    ff_oids: list[int] = []
    if agg is None:
        return ff_mids, ff_oids, set()
    for sl in agg.sub_lines:
        if sl.get("is_delivered"):
            continue
        if int(sl.get("units") or 0) <= 0:
            continue
        try:
            ff_mids.append(int(sl["member_id"]))
        except (KeyError, TypeError, ValueError):
            pass
    for sng in agg.singles:
        try:
            ff_oids.append(int(sng["id"]))
        except (KeyError, TypeError, ValueError):
            pass
    member_ids = _member_ids_receiving_on_agg(db, agg)
    return ff_mids, ff_oids, member_ids


def _fulfillment_ids_for_delivery_sheet_push(
    db: Session, agg: _Agg | None
) -> tuple[list[int], list[int], set[int]]:
    """大表合并推单仅履约订阅；单次卡另走 ``retail-smo-{id}`` 独立创单。"""
    ff_mids: list[int] = []
    if agg is None:
        return ff_mids, [], set()
    member_ids: set[int] = set()
    for sl in agg.sub_lines:
        if sl.get("is_delivered"):
            continue
        if int(sl.get("units") or 0) <= 0:
            continue
        try:
            mid = int(sl["member_id"])
        except (KeyError, TypeError, ValueError):
            continue
        ff_mids.append(mid)
        member_ids.add(mid)
    return ff_mids, [], member_ids


def _delivery_sheet_push_row(item: SfSameCityPreviewRow) -> SfSameCityPreviewRow:
    """大表推顺丰时仅含订阅份数；同停靠点单次卡不计入本单 product_num。"""
    sub = int(item.subscription_pending_units or 0)
    kg_unit = float(getattr(get_settings(), "SF_KG_PER_MEAL_UNIT", None) or 0.5)
    wkg = max(0.1, kg_unit * float(max(1, sub)))
    return item.model_copy(update={"single_meal_count": 0, "weight_kg": round(wkg, 2)})


def _member_label_for_sf_error(member: Member | None, member_id: int) -> str:
    if member is None:
        return str(member_id)
    return (member.phone or member.name or str(member_id)).strip()


def _member_address_has_valid_coords(addr: MemberAddress | None) -> bool:
    if addr is None or addr.lng is None or addr.lat is None:
        return False
    try:
        lg = float(addr.lng)
        lt = float(addr.lat)
    except (TypeError, ValueError):
        return False
    return math.isfinite(lg) and math.isfinite(lt)


def _validate_agg_subscription_sf_readiness(
    db: Session,
    agg: _Agg,
    *,
    delivery_date: date,
) -> str | None:
    """订阅合并推单：须起送日不晚于业务日，配送到家须有默认地址有效坐标。"""
    for x in agg.sub_lines:
        if x.get("is_delivered"):
            continue
        if int(x.get("units") or 0) <= 0:
            continue
        mid = int(x["member_id"])
        member = db.get(Member, mid)
        label = _member_label_for_sf_error(member, mid)
        if member is None:
            return f"会员{label}不存在"
        from app.services.member.member_delivery_state_service import pause_blocks_delivery_date

        if pause_blocks_delivery_date(member, delivery_date):
            return f"会员{label}待完善配送信息，不可推顺丰"
        ds = member.delivery_start_date
        if ds is None:
            return f"会员{label}未设置起送日，不可推顺丰"
        if ds > delivery_date:
            return (
                f"会员{label}起送日({ds.isoformat()})晚于业务日({delivery_date.isoformat()})，不可推顺丰"
            )
        if bool(member.store_pickup):
            continue
        addr = _load_default_address(db, mid, {})
        if not _member_address_has_valid_coords(addr):
            return f"会员{label}默认配送地址缺少有效坐标，不可推顺丰"
    return None


def _assert_sf_preview_rows_ready(
    db: Session,
    *,
    rows: list[SfSameCityPreviewRow],
    ags: dict[str, _Agg],
    delivery_date: date,
) -> None:
    """预览推单：订阅停靠点须满足起送日与地址坐标，否则整批报错便于管理端修正。"""
    errors: list[str] = []
    for row in rows:
        if int(row.subscription_pending_units or 0) <= 0:
            continue
        agg = ags.get(row.stop_id)
        if agg is None:
            continue
        stop_label = (row.group_area or row.address_line or row.stop_id[:8]).strip()
        err = _validate_agg_subscription_sf_readiness(db, agg, delivery_date=delivery_date)
        if err:
            errors.append(f"{stop_label}：{err}")
            continue
        if row.recv_lng is None or row.recv_lat is None:
            errors.append(f"{stop_label}：配送地址缺少有效坐标，不可推顺丰")
    if errors:
        raise ValueError("；".join(errors[:20]))


def _validate_sf_push_row(
    db: Session,
    item: SfSameCityPreviewRow,
    *,
    d: date,
    success_stop_ids: set[str],
    success_member_map: dict[str, set[int]],
    ags: dict[str, _Agg],
) -> SfSameCityPushItemResult | None:
    if not item.selected:
        return SfSameCityPushItemResult(
            stop_id=item.stop_id, ok=True, message="已跳过（未勾选）", sf_order_id=None
        )
    if item.stop_id in success_stop_ids:
        return SfSameCityPushItemResult(
            stop_id=item.stop_id,
            ok=False,
            message="本停靠点本日已推单成功。",
            sf_order_id=None,
        )
    agg_cur = ags.get(item.stop_id)
    if agg_cur is not None:
        mids_try = _member_ids_receiving_on_agg(db, agg_cur)
        if _member_overlap_with_other_success_stops(mids_try, item.stop_id, success_member_map):
            return SfSameCityPushItemResult(
                stop_id=item.stop_id,
                ok=False,
                message="本配送日内有会员已在其他停靠点成功推单，不能重复创单。",
                sf_order_id=None,
            )
        if int(item.subscription_pending_units or 0) > 0:
            err = _validate_agg_subscription_sf_readiness(db, agg_cur, delivery_date=d)
            if err:
                return SfSameCityPushItemResult(
                    stop_id=item.stop_id,
                    ok=False,
                    message=err,
                    sf_order_id=None,
                )
    # 无坐标必须按失败拦截（即使停靠点聚合缺失），禁止用默认坐标悄悄创单
    if int(item.subscription_pending_units or 0) > 0 and (
        item.recv_lng is None or item.recv_lat is None
    ):
        return SfSameCityPushItemResult(
            stop_id=item.stop_id,
            ok=False,
            message="配送地址缺少有效坐标，不可推顺丰",
            sf_order_id=None,
        )
    if item.is_insured and item.goods_value_yuan is None:
        return SfSameCityPushItemResult(
            stop_id=item.stop_id,
            ok=False,
            message="保价时须填写货值(元)。",
            sf_order_id=None,
        )
    if not item.push_immediately and item.expect_delivery_at is None:
        return SfSameCityPushItemResult(
            stop_id=item.stop_id,
            ok=False,
            message="非立即推单时须选择期望送达时间。",
            sf_order_id=None,
        )
    if not item.push_immediately and item.expect_delivery_at is not None:
        edt = item.expect_delivery_at
        if edt.tzinfo is None:
            edt = edt.replace(tzinfo=_SH)
        else:
            edt = edt.astimezone(_SH)
        t_today = today_shanghai()
        if d < t_today and edt.date() < t_today:
            return SfSameCityPushItemResult(
                stop_id=item.stop_id,
                ok=False,
                message="所选业务日已早于今日（上海），期望送达日期须为今日或之后。",
                sf_order_id=None,
            )
        if edt.timestamp() < time.time():
            return SfSameCityPushItemResult(
                stop_id=item.stop_id,
                ok=False,
                message="期望送达须晚于当前时间（上海）；请调整预约时间或使用立即推单。",
                sf_order_id=None,
            )
    return None


def _pop_independent_sf_push_wave(
    queue: list[_PreparedSfPush],
    success_member_map: dict[str, set[int]],
) -> list[_PreparedSfPush]:
    """从队列中取一批会员集合互不冲突、且不与已成功停靠点冲突的推单（可并行 HTTP）。"""
    if not queue:
        return []
    wave: list[_PreparedSfPush] = []
    wave_members: set[int] = set()
    still_queued: list[_PreparedSfPush] = []
    for prep in queue:
        if prep.member_ids & wave_members:
            still_queued.append(prep)
            continue
        if _member_overlap_with_other_success_stops(
            prep.member_ids, prep.stop_id, success_member_map
        ):
            still_queued.append(prep)
            continue
        wave.append(prep)
        wave_members |= prep.member_ids
    if not wave and still_queued:
        wave = [still_queued[0]]
        still_queued = still_queued[1:]
    queue[:] = still_queued
    return wave


def _sf_http_create_order(
    pld: dict[str, Any],
    *,
    dev_id: int,
    app_key: str,
) -> dict[str, Any]:
    with SfOpenClient() as client:
        return client.create_order(pld, dev_id=dev_id, app_key=app_key)


def _upsert_sf_push_row(
    db: Session,
    *,
    existing_push_id: int | None,
    store_id: int,
    delivery_date: date,
    stop_id: str,
    shop_order_id: str,
    error_code: int,
    error_msg: str,
    request_snapshot: dict[str, Any],
    response_json: dict[str, Any] | None,
    sf_order_id: str | None = None,
    sf_bill_id: str | None = None,
    push_kind: str = "delivery_sheet",
) -> SfSameCityPush:
    """落库或覆盖已有推单记录（监控页重试时更新原行，避免同停靠点重复失败行）。"""
    if existing_push_id is not None:
        row = db.get(SfSameCityPush, int(existing_push_id))
        if row is None:
            raise ValueError("推单记录不存在")
        if str(row.stop_id) != str(stop_id):
            raise ValueError("重试记录与停靠点不一致")
        if row.delivery_date != delivery_date or int(row.store_id) != int(store_id):
            raise ValueError("重试记录与业务日/门店不一致")
        row.shop_order_id = shop_order_id
        row.sf_order_id = sf_order_id
        row.sf_bill_id = sf_bill_id
        row.error_code = error_code
        row.error_msg = error_msg
        row.request_snapshot = request_snapshot
        row.response_json = response_json
        row.last_callback_at = None
        row.last_callback_kind = None
        row.sf_callback_order_status = None
        row.merchant_cancel_requested_at = None
        row.created_at = beijing_now_naive()
        db.commit()
        return row
    row = SfSameCityPush(
        store_id=int(store_id),
        delivery_date=delivery_date,
        stop_id=stop_id,
        push_kind=(push_kind or "delivery_sheet").strip() or "delivery_sheet",
        shop_order_id=shop_order_id,
        sf_order_id=sf_order_id,
        sf_bill_id=sf_bill_id,
        error_code=error_code,
        error_msg=error_msg,
        request_snapshot=request_snapshot,
        response_json=response_json,
    )
    db.add(row)
    db.commit()
    return row


def _persist_sf_push_success(
    db: Session,
    *,
    sid: int,
    d: date,
    prep: _PreparedSfPush,
    res: dict[str, Any],
    existing_push_id: int | None = None,
    push_kind: str = "delivery_sheet",
    meal_period: str | None = None,
) -> SfSameCityPushItemResult:
    from app.services.meal_period.constants import DEFAULT_MEAL_PERIOD
    from app.services.delivery.sf_order_fulfillment_service import (
        SF_PUSH_KIND_DINNER_DELIVERY_SHEET,
    )
    from app.models.enums import MealPeriod

    kind = (push_kind or "delivery_sheet").strip() or "delivery_sheet"
    period = (
        meal_period
        or (MealPeriod.DINNER.value if kind == SF_PUSH_KIND_DINNER_DELIVERY_SHEET else DEFAULT_MEAL_PERIOD)
    ).strip().lower()
    from app.services.order.single_meal_order_service import mark_single_meals_accepted_on_sf_push_no_commit

    r = res.get("result")
    sfo, sfb = None, None
    if isinstance(r, dict):
        sfo, sfb = r.get("sf_order_id"), r.get("sf_bill_id")
    snap = prep.snap_db if isinstance(prep.snap_db, dict) else {}
    raw_oids = snap.get("fulfillment_single_meal_order_ids")
    ff_oids: list[int] = []
    if isinstance(raw_oids, list):
        for x in raw_oids:
            try:
                ff_oids.append(int(x))
            except (TypeError, ValueError):
                pass
    if ff_oids:
        mark_single_meals_accepted_on_sf_push_no_commit(db, ff_oids)
    is_delivery_sheet_push = "fulfillment_member_ids" in snap
    if is_delivery_sheet_push:
        if period == MealPeriod.DINNER.value:
            from app.services.delivery.delivery_day_lock_service import (
                has_dinner_delivery_sheet_sf_push_created_on_delivery_day,
            )

            first_sheet_push_today = not has_dinner_delivery_sheet_sf_push_created_on_delivery_day(
                db, store_id=sid, delivery_date=d
            )
        else:
            from app.services.delivery.delivery_day_lock_service import (
                has_delivery_sheet_sf_push_created_on_delivery_day,
            )

            first_sheet_push_today = not has_delivery_sheet_sf_push_created_on_delivery_day(
                db, store_id=sid, delivery_date=d
            )
    else:
        first_sheet_push_today = False

    pus_row = _upsert_sf_push_row(
        db,
        existing_push_id=existing_push_id,
        store_id=sid,
        delivery_date=d,
        stop_id=prep.stop_id,
        shop_order_id=prep.soid,
        sf_order_id=str(sfo) if sfo is not None else None,
        sf_bill_id=str(sfb) if sfb is not None else None,
        error_code=0,
        error_msg="",
        request_snapshot=prep.snap_db,
        response_json=res if isinstance(res, dict) else None,
        push_kind=kind,
    )
    # 冻结快照只写上海当天及已过去的业务日。未来日不拍快照、不并入名单。
    # 当天完单仍按推单业务日扣次，不在这里跳过扣次。
    from app.services.delivery.delivery_day_lock_service import delivery_date_is_future

    allow_freeze_snapshot = is_delivery_sheet_push and not delivery_date_is_future(d)
    if allow_freeze_snapshot and first_sheet_push_today:
        from app.services.delivery.delivery_sheet_push_snapshot_service import (
            capture_delivery_sheet_absent_members_on_first_push,
            capture_delivery_sheet_units_on_first_push,
        )

        capture_delivery_sheet_absent_members_on_first_push(
            db, store_id=sid, delivery_date=d, meal_period=period
        )
        capture_delivery_sheet_units_on_first_push(
            db, store_id=sid, delivery_date=d, meal_period=period
        )
        db.commit()
    elif allow_freeze_snapshot:
        from app.services.delivery.delivery_sheet_push_snapshot_service import (
            merge_delivery_sheet_push_into_units_snapshot,
        )

        raw_mids = snap.get("fulfillment_member_ids")
        ff_mids: list[int] = []
        if isinstance(raw_mids, list):
            for x in raw_mids:
                try:
                    ff_mids.append(int(x))
                except (TypeError, ValueError):
                    pass
        if ff_mids:
            merge_delivery_sheet_push_into_units_snapshot(
                db,
                store_id=sid,
                delivery_date=d,
                fulfillment_member_ids=ff_mids,
                meal_period=period,
            )
            db.commit()
    if ff_oids:
        from app.services.order.single_meal_order_service import link_single_meal_orders_to_sf_push_no_commit

        link_single_meal_orders_to_sf_push_no_commit(db, ff_oids, pus_row)
        db.commit()
    return SfSameCityPushItemResult(
        stop_id=prep.stop_id,
        ok=True,
        message="已提交顺丰",
        sf_order_id=str(sfo) if sfo is not None else None,
    )


def push_sf_same_city(
    db: Session,
    body: SfSameCityPushIn,
    *,
    store_id: int | None = None,
    ags_hint: dict[str, _Agg] | None = None,
    retry_push_id: int | None = None,
    use_instant_shop: bool = False,
    push_kind: str | None = None,
    meal_period: str | None = None,
) -> SfSameCityPushOut:
    from app.services.delivery.sf_order_fulfillment_service import (
        SF_PUSH_KIND_DELIVERY_SHEET,
        SF_PUSH_KIND_DINNER_DELIVERY_SHEET,
    )
    from app.services.meal_period.constants import DEFAULT_MEAL_PERIOD
    from app.models.enums import MealPeriod

    kind = (push_kind or SF_PUSH_KIND_DELIVERY_SHEET).strip() or SF_PUSH_KIND_DELIVERY_SHEET
    period = (
        meal_period
        or (MealPeriod.DINNER.value if kind == SF_PUSH_KIND_DINNER_DELIVERY_SHEET else DEFAULT_MEAL_PERIOD)
    ).strip().lower()
    base = get_settings()
    d = body.delivery_date
    # 预约推单、自动推单、监控重试仍只允许当天及以前。
    # 及时单（use_instant_shop）额外放行次日；后天及以后仍拒绝。
    # 次日仍按未来日处理：成功创单不写冻结快照，避免提前锁住次日大表。完单扣次不在此改。
    from app.services.delivery.delivery_day_lock_service import reject_future_delivery_sheet_push

    reject_future_delivery_sheet_push(d, allow_next_day=use_instant_shop)
    sid = int(store_id) if store_id is not None else int(base.DEFAULT_STORE_ID)
    st_row = db.get(Store, sid)
    if not st_row:
        raise ValueError("门店不存在")
    tid = int(st_row.tenant_id)
    gset = merged_sf_integration_namespace(db, tid)
    if use_instant_shop:
        if not gset.SF_OPEN_DEV_ID or not (gset.SF_OPEN_SECRET or "").strip():
            raise ValueError("请先在租户对接配置或 .env 配置 SF_OPEN_DEV_ID、SF_OPEN_SECRET")
        if not (gset.SF_PICKUP_PHONE or "").strip() or not (gset.SF_PICKUP_ADDRESS or "").strip():
            raise ValueError("请配置租户对接或 .env 中的顺丰取件电话与取件地址。")
        gset = _apply_instant_sf_shop_gset(gset, st_row)
    elif not gset.SF_OPEN_DEV_ID or not (gset.SF_OPEN_SHOP_ID or "").strip() or not (gset.SF_OPEN_SECRET or "").strip():
        raise ValueError("请先在租户对接配置或 .env 配置 SF_OPEN_DEV_ID、SF_OPEN_SHOP_ID、SF_OPEN_SECRET")
    elif not (gset.SF_PICKUP_PHONE or "").strip() or not (gset.SF_PICKUP_ADDRESS or "").strip():
        raise ValueError("请配置租户对接或 .env 中的顺丰取件电话与取件地址。")
    store = get_store_config(db, store_id=sid)
    out: list[SfSameCityPushItemResult] = []
    now_ts = int(time.time())
    dev_id = int(gset.SF_OPEN_DEV_ID)
    app_key = (gset.SF_OPEN_SECRET or "").strip()
    concurrency = int(base.SF_PUSH_HTTP_CONCURRENCY or 1)
    batch_hint: str | None = None

    with _sf_push_serial_lock(db, store_id=sid, d=d):
        ags = ags_hint if ags_hint is not None else aggs_for_delivery_date(
            db, d, store_id=sid, meal_period=period
        )
        success_stop_ids = _active_success_push_stop_ids_set(
            db, store_id=sid, d=d, push_kind=kind
        )
        success_member_map = _success_stop_member_map(
            db, store_id=sid, d=d, ags_hint=ags, push_kind=kind
        )
        retry_stop_ids = {str(r.stop_id) for r in body.rows if r.selected}
        failed_push_by_stop = _failed_push_id_by_stop(
            db, store_id=sid, d=d, stop_ids=retry_stop_ids or None, push_kind=kind
        )
        cancelled_push_by_stop = _cancelled_success_push_id_by_stop(
            db, store_id=sid, d=d, stop_ids=retry_stop_ids or None, push_kind=kind
        )

        pending: list[_PreparedSfPush] = []
        for item in body.rows:
            skip = _validate_sf_push_row(
                db,
                item,
                d=d,
                success_stop_ids=success_stop_ids,
                success_member_map=success_member_map,
                ags=ags,
            )
            if skip is not None:
                out.append(skip)
                # 推前校验失败必须落库，否则监控「创单失败」查不到、也不知道是哪个会员
                if not skip.ok:
                    # 零售行记在单次零售推单上，避免和订阅大表推单混在同一类
                    fail_kind = (
                        _SF_PUSH_KIND_SINGLE_MEAL_RETAIL
                        if parse_retail_sheet_stop_id(item.stop_id) is not None
                        else kind
                    )
                    retry_existing = (
                        int(retry_push_id)
                        if retry_push_id is not None
                        else failed_push_by_stop.get(str(item.stop_id))
                    )
                    _persist_pre_push_validation_failure_best_effort(
                        db,
                        store_id=sid,
                        delivery_date=d,
                        item=item,
                        agg_cur=ags.get(item.stop_id),
                        err_msg=skip.message or "推单前校验失败",
                        push_kind=fail_kind,
                        gset=gset,
                        existing_push_id=retry_existing,
                    )
                continue
            retail_oid = parse_retail_sheet_stop_id(item.stop_id)
            if retail_oid is not None:
                # 勾选的零售单走独立创单：接驳用大表店铺，及时单用零售店铺
                dispatch_mode = (
                    SF_RETAIL_DISPATCH_INSTANT if use_instant_shop else SF_RETAIL_DISPATCH_RELAY
                )
                try:
                    retail_result = push_single_meal_retail_to_sf(
                        db,
                        order_id=retail_oid,
                        store_id=sid,
                        dispatch_mode=dispatch_mode,
                    )
                except ValueError as e:
                    retail_result = SfSameCityPushItemResult(
                        stop_id=item.stop_id,
                        ok=False,
                        message=str(e),
                        sf_order_id=None,
                    )
                    # HTTP 失败时零售推单自己已落库；只有推前校验异常才在这里补一行
                    already_failed = _failed_push_id_by_stop(
                        db,
                        store_id=sid,
                        d=d,
                        stop_ids={str(item.stop_id)},
                        push_kind=_SF_PUSH_KIND_SINGLE_MEAL_RETAIL,
                    )
                    if str(item.stop_id) not in already_failed:
                        _persist_pre_push_validation_failure_best_effort(
                            db,
                            store_id=sid,
                            delivery_date=d,
                            item=item,
                            agg_cur=None,
                            err_msg=str(e),
                            push_kind=_SF_PUSH_KIND_SINGLE_MEAL_RETAIL,
                            gset=gset,
                            existing_push_id=None,
                        )
                out.append(retail_result)
                continue
            if int(item.subscription_pending_units or 0) <= 0:
                out.append(
                    SfSameCityPushItemResult(
                        stop_id=item.stop_id,
                        ok=True,
                        message="已跳过（仅单次卡，将独立推顺丰）",
                        sf_order_id=None,
                    )
                )
                continue
            agg_cur = ags.get(item.stop_id)
            soid = f"OKF{d:%Y%m%d}{item.stop_id[:12]}{uuid.uuid4().hex[:8]}"
            if len(soid) > 64:
                soid = soid[:64]
            # 大表推单备注：份数 + 用户/地址备注 + 可选商家说明；去掉单次点餐标签与历史冗余
            final_remark = _resolve_delivery_sheet_push_remark(item.remark, agg_cur)
            item_push = item.model_copy(update={"remark": final_remark})
            snap_preview: dict[str, Any] = item_push.model_dump(mode="json")
            item_ds = _delivery_sheet_push_row(item_push)
            pld = _create_order_payload(
                item_ds,
                shop_order_id=soid,
                gset=gset,
                store=store,
                now_ts=now_ts,
                delivery_date=d,
            )
            ff_mids, ff_oids, member_ids = _fulfillment_ids_for_delivery_sheet_push(db, agg_cur)
            snap_db = _sf_push_request_snapshot(
                snap_preview,
                pld,
                gset=gset,
                fulfillment_member_ids=ff_mids,
                fulfillment_single_meal_order_ids=ff_oids,
            )
            existing_push_id = (
                int(retry_push_id)
                if retry_push_id is not None
                else failed_push_by_stop.get(str(item.stop_id))
                or cancelled_push_by_stop.get(str(item.stop_id))
            )
            pending.append(
                _PreparedSfPush(
                    item=item_ds,
                    stop_id=item.stop_id,
                    soid=soid,
                    snap_db=snap_db,
                    pld=pld,
                    agg_cur=agg_cur,
                    member_ids=member_ids,
                    existing_push_id=existing_push_id,
                )
            )

        api_push_count = 0
        queue = pending
        while queue:
            wave = _pop_independent_sf_push_wave(queue, success_member_map)
            if not wave:
                break

            http_results: dict[str, tuple[_PreparedSfPush, dict[str, Any] | BaseException]] = {}

            if concurrency <= 1 or len(wave) == 1:
                for prep in wave:
                    try:
                        res = _sf_http_create_order(prep.pld, dev_id=dev_id, app_key=app_key)
                        http_results[prep.stop_id] = (prep, res)
                    except BaseException as e:
                        http_results[prep.stop_id] = (prep, e)
                    api_push_count += 1
                    if concurrency <= 1 and api_push_count % _SF_PUSH_THROTTLE_EVERY == 0:
                        time.sleep(_SF_PUSH_THROTTLE_SEC)
            else:
                workers = min(concurrency, len(wave))
                with ThreadPoolExecutor(max_workers=workers) as pool:
                    fut_map = {
                        pool.submit(_sf_http_create_order, prep.pld, dev_id=dev_id, app_key=app_key): prep
                        for prep in wave
                    }
                    for fut in as_completed(fut_map):
                        prep = fut_map[fut]
                        try:
                            http_results[prep.stop_id] = (prep, fut.result())
                        except BaseException as e:
                            http_results[prep.stop_id] = (prep, e)

            balance_halt = False
            for prep in wave:
                packed = http_results.get(prep.stop_id)
                if packed is None:
                    continue
                _, raw = packed
                if isinstance(raw, BaseException):
                    db.rollback()
                    err_code, _raw, user_msg = classify_sf_push_exception(raw)
                    if is_sf_balance_insufficient(error_code=err_code, message=_raw):
                        balance_halt = True
                        batch_hint = MSG_BALANCE_INSUFFICIENT
                    try:
                        _persist_fail(
                            db,
                            d,
                            prep.stop_id,
                            prep.soid,
                            prep.snap_db,
                            err_code,
                            user_msg,
                            store_id=sid,
                            push_kind=kind,
                            existing_push_id=prep.existing_push_id,
                        )
                    except Exception:
                        logger.exception(
                            "顺丰创单失败落库异常 store_id=%s stop_id=%s",
                            sid,
                            prep.stop_id,
                        )
                    out.append(
                        SfSameCityPushItemResult(
                            stop_id=prep.stop_id,
                            ok=False,
                            message=user_msg,
                            sf_order_id=None,
                        )
                    )
                    continue
                try:
                    result = _persist_sf_push_success(
                        db,
                        sid=sid,
                        d=d,
                        prep=prep,
                        res=raw,
                        existing_push_id=prep.existing_push_id,
                        push_kind=kind,
                        meal_period=period,
                    )
                    success_stop_ids.add(prep.stop_id)
                    if prep.agg_cur is not None:
                        success_member_map[prep.stop_id] = _member_ids_receiving_on_agg(
                            db, prep.agg_cur
                        )
                    out.append(result)
                except Exception as e:
                    db.rollback()
                    user_msg = sf_push_user_message(error_code=-2, message=str(e))
                    # 成功行可能已 commit：按 shop_order_id 找回并覆盖为失败，避免「通知失败但监控无记录」
                    fail_existing_id = prep.existing_push_id
                    if fail_existing_id is None:
                        try:
                            fail_existing_id = db.scalar(
                                select(SfSameCityPush.id).where(
                                    SfSameCityPush.shop_order_id == prep.soid
                                )
                            )
                        except Exception:
                            fail_existing_id = None
                    try:
                        _persist_fail(
                            db,
                            d,
                            prep.stop_id,
                            prep.soid,
                            prep.snap_db,
                            -2,
                            user_msg,
                            store_id=sid,
                            push_kind=kind,
                            existing_push_id=fail_existing_id,
                        )
                    except Exception:
                        logger.exception(
                            "顺丰推单后处理失败落库异常 store_id=%s stop_id=%s",
                            sid,
                            prep.stop_id,
                        )
                    out.append(
                        SfSameCityPushItemResult(
                            stop_id=prep.stop_id,
                            ok=False,
                            message=user_msg,
                            sf_order_id=None,
                        )
                    )

            if balance_halt:
                # 余额不足后未发起的剩余单也必须落库失败记录，便于监控检索与充值后重试
                for prep in queue:
                    try:
                        _persist_fail(
                            db,
                            d,
                            prep.stop_id,
                            prep.soid,
                            prep.snap_db,
                            -1,
                            MSG_SKIPPED_AFTER_BALANCE,
                            store_id=sid,
                            push_kind=kind,
                            existing_push_id=prep.existing_push_id,
                        )
                    except Exception:
                        logger.exception(
                            "余额不足跳过单落库异常 store_id=%s stop_id=%s",
                            sid,
                            prep.stop_id,
                        )
                    out.append(
                        SfSameCityPushItemResult(
                            stop_id=prep.stop_id,
                            ok=False,
                            message=MSG_SKIPPED_AFTER_BALANCE,
                            sf_order_id=None,
                        )
                    )
                queue.clear()
                break

        order_index = {row.stop_id: idx for idx, row in enumerate(body.rows)}
        out.sort(key=lambda r: order_index.get(r.stop_id, len(body.rows)))
        # 批次结束再核对：任何 ok=False 都必须有监控失败行（落库异常时补写）
        _ensure_failed_push_rows(
            db,
            store_id=sid,
            delivery_date=d,
            results=out,
            items_by_stop={str(r.stop_id): r for r in body.rows},
            ags=ags,
            push_kind=kind,
            gset=gset,
        )

    if batch_hint is None and any(
        not r.ok and is_sf_balance_insufficient(error_code=None, message=r.message) for r in out
    ):
        batch_hint = MSG_BALANCE_INSUFFICIENT

    return SfSameCityPushOut(results=out, hint=batch_hint)


def push_sf_dinner_same_city(
    db: Session,
    body: SfSameCityPushIn,
    *,
    store_id: int | None = None,
) -> SfSameCityPushOut:
    """晚餐配送大表推顺丰：独立 push_kind，与午餐推单互不影响。"""
    from app.services.delivery.sf_order_fulfillment_service import SF_PUSH_KIND_DINNER_DELIVERY_SHEET
    from app.models.enums import MealPeriod

    return push_sf_same_city(
        db,
        body,
        store_id=store_id,
        push_kind=SF_PUSH_KIND_DINNER_DELIVERY_SHEET,
        meal_period=MealPeriod.DINNER.value,
    )


def push_sf_dinner_same_city_instant(
    db: Session,
    body: SfSameCityPushIn,
    *,
    store_id: int | None = None,
) -> SfSameCityPushOut:
    """晚餐配送大表：推送到及时单账号（门店零售 shop，全部立即推单）。

    业务日允许上海当天、历史补推和次日；后天及以后拒绝。次日创单不写冻结快照。
    """
    from app.services.delivery.sf_order_fulfillment_service import SF_PUSH_KIND_DINNER_DELIVERY_SHEET
    from app.models.enums import MealPeriod

    forced_rows = [
        r.model_copy(update={"push_immediately": True, "expect_delivery_at": None}) for r in body.rows
    ]
    forced_body = SfSameCityPushIn(delivery_date=body.delivery_date, rows=forced_rows)
    return push_sf_same_city(
        db,
        forced_body,
        store_id=store_id,
        use_instant_shop=True,
        push_kind=SF_PUSH_KIND_DINNER_DELIVERY_SHEET,
        meal_period=MealPeriod.DINNER.value,
    )


def _persist_fail(
    db: Session,
    d: date,
    stop_id: str,
    shop_order_id: str,
    snap: dict,
    err_code: int,
    err_msg: str,
    *,
    store_id: int,
    push_kind: str = "delivery_sheet",
    existing_push_id: int | None = None,
) -> None:
    _upsert_sf_push_row(
        db,
        existing_push_id=existing_push_id,
        store_id=int(store_id),
        delivery_date=d,
        stop_id=stop_id,
        shop_order_id=shop_order_id,
        error_code=err_code,
        error_msg=err_msg,
        request_snapshot=snap,
        response_json=None,
        push_kind=push_kind,
    )


def _rollback_sf_push_session_quietly(db: Session) -> None:
    """落库失败后回滚，避免脏会话挡住后续成功单。"""
    try:
        db.rollback()
    except Exception:
        logger.exception("顺丰推单会话回滚失败")


def _persist_pre_push_validation_failure_minimal(
    db: Session,
    *,
    store_id: int,
    delivery_date: date,
    item: SfSameCityPreviewRow,
    agg_cur: _Agg | None,
    err_msg: str,
    push_kind: str,
    existing_push_id: int | None = None,
) -> None:
    """完整快照写失败时的最小失败行：至少能在监控里看到停靠点、手机号、原因。"""
    soid = f"OKF{delivery_date:%Y%m%d}{item.stop_id[:12]}{uuid.uuid4().hex[:8]}"
    if len(soid) > 64:
        soid = soid[:64]
    mids: list[int] = []
    if agg_cur is not None:
        for sl in agg_cur.sub_lines or []:
            try:
                mids.append(int(sl["member_id"]))
            except (KeyError, TypeError, ValueError):
                continue
    snap: dict[str, Any] = {
        "preview_row": item.model_dump(mode="json"),
        "sf_create_order": {"validation_failed": True, "reason": (err_msg or "")[:500]},
        "fulfillment_member_ids": mids,
        "fulfillment_single_meal_order_ids": [],
    }
    _persist_fail(
        db,
        delivery_date,
        item.stop_id,
        soid,
        snap,
        -1,
        (err_msg or "推单前校验失败")[:1024],
        store_id=int(store_id),
        push_kind=push_kind,
        existing_push_id=existing_push_id,
    )


def _persist_pre_push_validation_failure_best_effort(
    db: Session,
    *,
    store_id: int,
    delivery_date: date,
    item: SfSameCityPreviewRow,
    agg_cur: _Agg | None,
    err_msg: str,
    push_kind: str,
    gset: Any,
    existing_push_id: int | None = None,
) -> None:
    """
    推前校验失败必须落库。完整快照失败时回滚再写最小行，避免监控空白。
    """
    try:
        _persist_pre_push_validation_failure(
            db,
            store_id=store_id,
            delivery_date=delivery_date,
            item=item,
            agg_cur=agg_cur,
            err_msg=err_msg,
            push_kind=push_kind,
            gset=gset,
            existing_push_id=existing_push_id,
        )
        return
    except Exception:
        logger.exception(
            "推前校验失败落库异常 store_id=%s stop_id=%s",
            store_id,
            item.stop_id,
        )
        _rollback_sf_push_session_quietly(db)
    try:
        _persist_pre_push_validation_failure_minimal(
            db,
            store_id=store_id,
            delivery_date=delivery_date,
            item=item,
            agg_cur=agg_cur,
            err_msg=err_msg,
            push_kind=push_kind,
            existing_push_id=existing_push_id,
        )
    except Exception:
        logger.exception(
            "推前校验失败最小行落库仍失败 store_id=%s stop_id=%s",
            store_id,
            item.stop_id,
        )
        _rollback_sf_push_session_quietly(db)


def _ensure_failed_push_rows(
    db: Session,
    *,
    store_id: int,
    delivery_date: date,
    results: list[SfSameCityPushItemResult],
    items_by_stop: dict[str, SfSameCityPreviewRow],
    ags: dict[str, _Agg],
    push_kind: str,
    gset: Any,
) -> None:
    """批次结果里 ok=False 的停靠点，若尚未有失败行则补写。"""
    failed = [r for r in results if not r.ok]
    if not failed:
        return
    have = _failed_push_id_by_stop(
        db,
        store_id=int(store_id),
        d=delivery_date,
        stop_ids={str(r.stop_id) for r in failed},
        push_kind=push_kind,
    )
    for r in failed:
        key = str(r.stop_id)
        # 零售单失败已按 single_meal_retail 落库，不要再补一条大表推单
        if parse_retail_sheet_stop_id(key) is not None:
            continue
        if key in have:
            continue
        item = items_by_stop.get(key)
        if item is None:
            continue
        _persist_pre_push_validation_failure_best_effort(
            db,
            store_id=int(store_id),
            delivery_date=delivery_date,
            item=item,
            agg_cur=ags.get(key),
            err_msg=r.message or "推单失败",
            push_kind=push_kind,
            gset=gset,
            existing_push_id=None,
        )


def _persist_pre_push_validation_failure(
    db: Session,
    *,
    store_id: int,
    delivery_date: date,
    item: SfSameCityPreviewRow,
    agg_cur: _Agg | None,
    err_msg: str,
    push_kind: str,
    gset: Any,
    existing_push_id: int | None = None,
) -> None:
    """推前校验失败也落库，便于监控页检索与客服重试（此前仅计入通知失败数）。"""
    soid = f"OKF{delivery_date:%Y%m%d}{item.stop_id[:12]}{uuid.uuid4().hex[:8]}"
    if len(soid) > 64:
        soid = soid[:64]
    ff_mids, ff_oids, _ = _fulfillment_ids_for_delivery_sheet_push(db, agg_cur)
    snap_preview: dict[str, Any] = item.model_dump(mode="json")
    snap_db = _sf_push_request_snapshot(
        snap_preview,
        {"validation_failed": True, "reason": (err_msg or "")[:500]},
        gset=gset,
        fulfillment_member_ids=ff_mids,
        fulfillment_single_meal_order_ids=ff_oids,
    )
    _persist_fail(
        db,
        delivery_date,
        item.stop_id,
        soid,
        snap_db,
        -1,
        (err_msg or "推单前校验失败")[:1024],
        store_id=int(store_id),
        push_kind=push_kind,
        existing_push_id=existing_push_id,
    )


def cancel_sf_same_city_push(
    db: Session,
    *,
    push_id: int,
    cancel_reason: str | None = None,
) -> dict[str, Any]:
    """
    调用顺丰开放平台 ``POST …/cancelorder?sign=``，同步返回顺丰 JSON。

    同城开放平台约定示例字段（与三方封装一致）：``order_id`` + ``order_type``
    （``1``=顺丰订单号，``2``=商家订单号）、可选 ``cancel_code`` / ``cancel_reason``。
    """
    row = db.get(SfSameCityPush, push_id)
    if row is None:
        raise HTTPException(status_code=404, detail="推单记录不存在")
    st_row = db.get(Store, int(row.store_id)) if row.store_id else None
    if st_row is None:
        raise HTTPException(status_code=400, detail="推单记录缺少门店，无法确定租户顺丰配置")
    tid = int(st_row.tenant_id)
    gset = merged_sf_integration_namespace(db, tid)
    if not gset.SF_OPEN_DEV_ID or not (gset.SF_OPEN_SHOP_ID or "").strip() or not (
        gset.SF_OPEN_SECRET or ""
    ).strip():
        raise HTTPException(status_code=400, detail="请先在租户对接或 .env 配置 SF_OPEN_DEV_ID、SF_OPEN_SHOP_ID、SF_OPEN_SECRET")
    try:
        ec_int = int(row.error_code) if row.error_code is not None else None
    except (TypeError, ValueError):
        ec_int = None
    has_sf_id = bool((row.sf_order_id or "").strip())
    create_ok = ec_int == 0
    # 仅「明确创单成功」或「已有顺丰单号」才允许调顺丰 cancel（后者兼容异常/历史数据）
    if not create_ok and not has_sf_id:
        em = (row.error_msg or "").strip()
        bits = [
            "本条推单在系统中标记为「未成功创单」（error_code≠0），且未保存顺丰订单号，无法在顺丰侧取消。"
            " 常见原因：请求顺丰 createorder 时被拒绝或超时落库失败。"
        ]
        if row.error_code is not None:
            bits.append(f"落地 error_code={row.error_code}。")
        if em:
            bits.append(em[:300])
        raise HTTPException(status_code=400, detail=" ".join(bits))
    st = row.sf_callback_order_status
    if st is not None and int(st) in (2, 17, 22, 31):
        raise HTTPException(status_code=400, detail="当前顺丰回调状态已为取消、完结或取消中，如需核对请以顺丰控制台为准")
    sfo = (row.sf_order_id or "").strip()
    shop_oid = (row.shop_order_id or "").strip()
    if not sfo and not shop_oid:
        raise HTTPException(status_code=400, detail="缺少顺丰单号与商家订单号")
    reason = (cancel_reason or "").strip() or "商家发起取消"
    now_ts = int(time.time())
    dev_id = int(gset.SF_OPEN_DEV_ID)
    body: dict[str, Any] = {
        "cancel_code": 313,
        "cancel_reason": reason[:200],
        "dev_id": dev_id,
        "push_time": now_ts,
    }
    if sfo:
        body["order_id"] = sfo
        body["order_type"] = 1
    else:
        body["order_id"] = shop_oid[:64]
        body["order_type"] = 2
        body["shop_id"] = str(gset.SF_OPEN_SHOP_ID or "").strip()
        body["shop_type"] = int(gset.SF_OPEN_SHOP_TYPE or 1)
    with SfOpenClient() as httpc:
        try:
            res = httpc.cancel_order(
                body, dev_id=dev_id, app_key=(gset.SF_OPEN_SECRET or "").strip()
            )
        except SfOpenApiError as e:
            raise HTTPException(status_code=400, detail=str(e)) from e

    row.sf_callback_order_status = 31
    row.merchant_cancel_requested_at = beijing_now_naive()
    row.last_callback_at = beijing_now_naive()
    row.last_callback_kind = "merchant_cancel"
    db.commit()

    if isinstance(res, dict):
        return {"message": "顺丰已受理取消", "sf_response": res}
    return {"message": "顺丰已受理取消", "sf_response": None}


# 推单批次结果中不计入 total/success/failed 的跳过文案（非实际创单尝试）
_SF_PUSH_RESULT_SKIP_MESSAGES = frozenset(
    {
        "已跳过（未勾选）",
        "已跳过（仅单次卡，将独立推顺丰）",
    }
)


def summarize_sf_push_batch_results(
    results: list[SfSameCityPushItemResult],
) -> tuple[int, int, int]:
    """
    统计推单批次结果：total / success / failed。

    不含「未勾选」「仅单次卡跳过」等 ok=True 但未调用顺丰的行，避免手动推单误把跳过计为成功。
    """
    attempted = [
        r for r in results if (r.message or "").strip() not in _SF_PUSH_RESULT_SKIP_MESSAGES
    ]
    total = len(attempted)
    success = sum(1 for r in attempted if r.ok)
    failed = total - success
    return total, success, failed


@dataclass
class SfNightlyAutoPushStoreResult:
    """每日 08:50 自动推单单店结果，供系统消息摘要。"""

    total: int = 0
    success: int = 0
    failed: int = 0
    skip_reason: str | None = None
    push_out: SfSameCityPushOut | None = None
    failure_details: list[str] | None = None


def auto_push_sf_today_business_day_for_store(
    db: Session, *, store_id: int
) -> SfNightlyAutoPushStoreResult:
    """
    定时任务（上海 08:50）：向顺丰推送「当日」上海业务日、当前仍待推的配送大表停靠点（与手动推单同一套预览/合并逻辑）。
    本函数只推午餐大表；零售单不在定时任务内自动推。
    门店须启用 ``sf_nightly_auto_push_enabled`` 且处于营业状态。
    """
    st = db.get(Store, int(store_id))
    if st is None or not st.is_active:
        return SfNightlyAutoPushStoreResult(skip_reason="门店未营业")
    if not bool(getattr(st, "sf_nightly_auto_push_enabled", False)):
        return SfNightlyAutoPushStoreResult(skip_reason="未启用自动推单")
    d = today_shanghai()
    rows, ags, sf_configured, _instant_ok = _build_sf_same_city_preview_bundle(
        db, delivery_date=d, store_id=int(store_id)
    )
    if not sf_configured:
        logger.info("顺丰自动推单跳过（未配置顺丰） store_id=%s", store_id)
        return SfNightlyAutoPushStoreResult(skip_reason="未配置顺丰")
    # 定时推单走立即推单，不传 expect_time，避免骑士端展示期望送达时间
    pending: list[SfSameCityPreviewRow] = []
    for r in rows:
        if not (r.selected and not r.already_pushed and int(r.subscription_pending_units or 0) > 0):
            continue
        agg = ags.get(r.stop_id)
        pending.append(
            r.model_copy(
                update={
                    "push_immediately": True,
                    "expect_delivery_at": None,
                    "remark": _resolve_delivery_sheet_push_remark(r.remark, agg),
                }
            )
        )
    if not pending:
        logger.info("顺丰自动推单跳过（无待推停靠点） store_id=%s date=%s", store_id, d)
        return SfNightlyAutoPushStoreResult(skip_reason="无待推停靠点")
    body = SfSameCityPushIn(delivery_date=d, rows=pending)
    out = push_sf_same_city(db, body, store_id=int(store_id), ags_hint=ags)
    from app.services.admin.admin_system_notification_service import compute_sf_push_notification_counts

    total, success, failed = compute_sf_push_notification_counts(
        db,
        store_id=int(store_id),
        delivery_date=d,
        push_results=out.results,
        meal_period="lunch",
    )
    from app.services.admin.admin_system_notification_service import (
        build_sf_push_failure_details,
        list_cancelled_success_sf_push_failure_lines,
    )

    failure_details = build_sf_push_failure_details(
        db,
        results=out.results,
        preview_rows=rows,
        ags=ags,
    )
    # 本批未再推、但当天已取消的成功单也要出现在失败明细里，与失败计数一致
    failed_stop_ids = {str(r.stop_id) for r in out.results if not r.ok}
    failure_details.extend(
        list_cancelled_success_sf_push_failure_lines(
            db,
            store_id=int(store_id),
            delivery_date=d,
            meal_period="lunch",
            exclude_stop_ids=failed_stop_ids,
        )
    )
    return SfNightlyAutoPushStoreResult(
        total=total,
        success=success,
        failed=failed,
        push_out=out,
        failure_details=failure_details or None,
    )


def run_sf_nightly_auto_push_for_all_stores(db: Session) -> None:
    """
    启用自动推单的全部门店依次推当日午餐配送大表（订阅合并），并写入系统消息。

    单次零售/商城订单不在此任务内自动推顺丰，一律在订单管理或配送大表手动推单，避免与餐段/备餐口径混淆。
    """
    from app.services.admin.admin_system_notification_service import upsert_sf_nightly_push_notification

    business_date = today_shanghai()
    with _sf_nightly_auto_push_global_lock(db) as acquired:
        if not acquired:
            logger.warning("顺丰自动推单跳过：另一实例正在执行")
            return
        ids = list(
            db.scalars(
                select(Store.id).where(
                    Store.is_active.is_(True),
                    Store.sf_nightly_auto_push_enabled.is_(True),
                )
            ).all()
        )
        for sid in ids:
            sid_int = int(sid)
            total = success = failed = 0
            skip_reason: str | None = None
            failure_details: list[str] | None = None
            try:
                result = auto_push_sf_today_business_day_for_store(db, store_id=sid_int)
                total = result.total
                success = result.success
                failed = result.failed
                skip_reason = result.skip_reason
                failure_details = result.failure_details
            except HTTPException as e:
                skip_reason = str(e.detail)
                logger.warning(
                    "顺丰自动推单跳过 store_id=%s detail=%s",
                    sid_int,
                    e.detail,
                )
            except ValueError as e:
                skip_reason = str(e)
                logger.warning("顺丰自动推单跳过 store_id=%s err=%s", sid_int, e)
            except Exception:
                skip_reason = "推单过程异常"
                logger.exception("顺丰自动推单失败 store_id=%s", sid_int)
            notice_details = list(failure_details or []) if skip_reason is None else []
            try:
                upsert_sf_nightly_push_notification(
                    db,
                    store_id=sid_int,
                    business_date=business_date,
                    total=total,
                    success=success,
                    failed=failed,
                    skip_reason=skip_reason,
                    failure_details=notice_details or None,
                    appendix=None,
                )
            except Exception:
                logger.exception("写入顺丰自动推单系统消息失败 store_id=%s", sid_int)
        try:
            db.commit()
        except Exception:
            logger.exception("顺丰自动推单任务提交失败")
            db.rollback()


def retry_sf_same_city_push_by_id(db: Session, *, push_id: int) -> SfSameCityPushItemResult:
    """监控页：创单失败或已取消的成功单，按当前大表数据重推单停靠点（覆盖原记录，不新增行）。"""
    row = db.get(SfSameCityPush, push_id)
    if row is None:
        raise HTTPException(status_code=404, detail="推单记录不存在")
    try:
        ec_int = int(row.error_code) if row.error_code is not None else -1
    except (TypeError, ValueError):
        ec_int = -1
    if ec_int == 0:
        if not _sf_push_row_is_cancelled(row):
            raise HTTPException(status_code=400, detail="创单已成功且未取消，无需重试")
    sid = int(row.store_id)
    d = row.delivery_date
    if d is None:
        raise HTTPException(status_code=400, detail="记录缺少业务日")
    from app.services.delivery.sf_order_fulfillment_service import _meal_period_from_push_kind

    kind = (getattr(row, "push_kind", None) or "").strip() or "delivery_sheet"
    period = _meal_period_from_push_kind(kind)
    # 不用 preview_sf_same_city：其全局「有一单缺坐标则整批报错」会拦住监控重试
    rows, ags, _, _ = _build_sf_same_city_preview_bundle(
        db, delivery_date=d, store_id=sid, meal_period=period
    )
    prow: SfSameCityPreviewRow | None = None
    for r in rows:
        if r.stop_id == row.stop_id:
            prow = r
            break
    if prow is None:
        snap_mids = set(member_ids_from_sf_push_snapshot(row.request_snapshot))
        overlap_rows: list[SfSameCityPreviewRow] = []
        if snap_mids:
            for r in rows:
                agg = ags.get(r.stop_id)
                if agg is None:
                    continue
                mids = set()
                for sl in agg.sub_lines:
                    try:
                        mids.add(int(sl["member_id"]))
                    except (KeyError, TypeError, ValueError):
                        pass
                if mids & snap_mids:
                    overlap_rows.append(r)
        if len(overlap_rows) > 1:
            raise HTTPException(
                status_code=400,
                detail="该记录为同址多会员合并单，现已改为按会员拆开推单。请到配送大表分别勾选推送。",
            )
        if len(overlap_rows) == 1:
            prow = overlap_rows[0]
        else:
            raise HTTPException(
                status_code=400,
                detail="当前业务日已无此停靠点待配送数据，请在配送大表核对或改用手动推单",
            )
    if prow.already_pushed:
        raise HTTPException(
            status_code=400,
            detail="该停靠点本日不可再推（本停靠点已成功创单，或同配送日内同一会员已在其他停靠点成功推单）。",
        )
    body = SfSameCityPushIn(delivery_date=d, rows=[prow])
    out = push_sf_same_city(
        db,
        body,
        store_id=sid,
        retry_push_id=int(push_id),
        push_kind=kind,
        meal_period=period,
        ags_hint=ags,
    )
    if not out.results:
        raise HTTPException(status_code=500, detail="重试无返回结果")
    return out.results[0]


def push_sf_same_city_instant(
    db: Session,
    body: SfSameCityPushIn,
    *,
    store_id: int | None = None,
) -> SfSameCityPushOut:
    """配送大表：推送到及时单账号（门店零售 shop，全部立即推单，无需预约时段）。

    业务日允许上海当天、历史补推和次日；后天及以后拒绝。次日创单不写冻结快照。
    """
    forced_rows = [
        r.model_copy(update={"push_immediately": True, "expect_delivery_at": None}) for r in body.rows
    ]
    forced_body = SfSameCityPushIn(delivery_date=body.delivery_date, rows=forced_rows)
    return push_sf_same_city(db, forced_body, store_id=store_id, use_instant_shop=True)


# 零售单推顺丰的两种运力。及时单走门店零售店铺；接驳单走租户对接店铺（与配送大表同一账号）。
SF_RETAIL_DISPATCH_INSTANT = "instant"
SF_RETAIL_DISPATCH_RELAY = "relay"


def normalize_single_meal_sf_dispatch_mode(raw: str | None) -> str:
    """把接口入参收成 instant / relay。空值按及时单。"""
    mode = (raw or SF_RETAIL_DISPATCH_INSTANT).strip().lower()
    if mode == SF_RETAIL_DISPATCH_INSTANT:
        return SF_RETAIL_DISPATCH_INSTANT
    if mode == SF_RETAIL_DISPATCH_RELAY:
        return SF_RETAIL_DISPATCH_RELAY
    raise ValueError("推单类型仅支持及时单（instant）或接驳单（relay）")


def apply_single_meal_sf_dispatch_account(gset: Any, store: Any, *, dispatch_mode: str) -> str:
    """按推单类型改写顺丰店铺，并返回规范化后的类型。

    及时单：覆盖为门店「零售推顺丰店铺ID」。
    接驳单：保留租户对接里的顺丰店铺，与配送大表创单用同一个号；不改用及时单店铺。
    两边都是立即创单（is_appoint=0），运力差别由顺丰在对应店铺上开通的产品决定。
    """
    mode = normalize_single_meal_sf_dispatch_mode(dispatch_mode)
    if mode == SF_RETAIL_DISPATCH_INSTANT:
        retail_shop = (getattr(store, "sf_retail_push_shop_id", None) or "").strip()
        if not retail_shop:
            raise ValueError(
                "请先在「门店设置」填写「零售推顺丰店铺ID」（及时单账号；与配送大表接驳店铺区分）"
            )
        gset.SF_OPEN_SHOP_ID = retail_shop
        shop_type = getattr(store, "sf_retail_push_shop_type", None)
        if shop_type is not None:
            gset.SF_OPEN_SHOP_TYPE = int(shop_type)
        return mode
    sheet_shop = str(getattr(gset, "SF_OPEN_SHOP_ID", None) or "").strip()
    if not sheet_shop:
        raise ValueError("请先在「租户对接」填写顺丰店铺编号（接驳单与配送大表共用该店铺）")
    return mode


# 商城订单推顺丰。临时单走门店零售店铺；接驳单走租户对接店铺（与配送大表同一账号）。
SF_STORE_RETAIL_DISPATCH_TEMP = "temp"
SF_STORE_RETAIL_DISPATCH_RELAY = "relay"


def normalize_store_retail_sf_dispatch_mode(raw: str | None) -> str:
    """商城订单推单类型：temp=临时单，relay=接驳单。空值按临时单。instant 与临时单同店铺。"""
    mode = (raw or SF_STORE_RETAIL_DISPATCH_TEMP).strip().lower()
    if mode in (SF_STORE_RETAIL_DISPATCH_TEMP, SF_RETAIL_DISPATCH_INSTANT):
        return SF_STORE_RETAIL_DISPATCH_TEMP
    if mode == SF_STORE_RETAIL_DISPATCH_RELAY:
        return SF_STORE_RETAIL_DISPATCH_RELAY
    raise ValueError("推单类型仅支持临时单（temp）或接驳单（relay）")


def apply_store_retail_sf_dispatch_account(gset: Any, store: Any, *, dispatch_mode: str) -> str:
    """按商城推单类型改写顺丰店铺，并返回规范化后的类型。

    临时单：覆盖为门店「零售推顺丰店铺ID」。
    接驳单：保留租户对接里的顺丰店铺，与配送大表创单用同一个号。
    两边都是立即创单，运力差别由顺丰在对应店铺上开通的产品决定。
    """
    mode = normalize_store_retail_sf_dispatch_mode(dispatch_mode)
    if mode == SF_STORE_RETAIL_DISPATCH_TEMP:
        retail_shop = (getattr(store, "sf_retail_push_shop_id", None) or "").strip()
        if not retail_shop:
            raise ValueError(
                "请先在「门店设置」填写「零售推顺丰店铺ID」（临时单账号；与配送大表接驳店铺区分）"
            )
        gset.SF_OPEN_SHOP_ID = retail_shop
        shop_type = getattr(store, "sf_retail_push_shop_type", None)
        if shop_type is not None:
            gset.SF_OPEN_SHOP_TYPE = int(shop_type)
        return mode
    sheet_shop = str(getattr(gset, "SF_OPEN_SHOP_ID", None) or "").strip()
    if not sheet_shop:
        raise ValueError("请先在「租户对接」填写顺丰店铺编号（接驳单与配送大表共用该店铺）")
    return mode


@dataclass
class _PreparedSingleMealRetailSfPush:
    """单次零售推顺丰：校验与报文准备结果（HTTP 前释放 DB 连接时使用）。"""

    order_id: int
    store_id: int
    stop_id: str
    d: date
    soid: str
    pld: dict[str, Any]
    snap_preview: dict[str, Any]
    snap_db: dict[str, Any]
    gset: Any
    existing_push_id: int | None
    fs: str
    dev_id: int
    app_key: str
    dispatch_mode: str


def _prepare_single_meal_retail_sf_push(
    db: Session,
    *,
    order_id: int,
    store_id: int,
    dispatch_mode: str = SF_RETAIL_DISPATCH_INSTANT,
) -> _PreparedSingleMealRetailSfPush:
    """单次零售推顺丰：校验并构建报文（含按需高德），不持锁、不发起 HTTP。"""
    from app.services.order.single_meal_order_service import single_meal_fulfillment_allows_dispatch

    order = db.get(SingleMealOrder, int(order_id))
    if order is None or int(order.store_id) != int(store_id):
        raise ValueError("订单不存在或不属于当前门店")
    if (order.pay_status or "").strip() != "已支付":
        raise ValueError("仅已支付订单可推送顺丰")
    if bool(order.store_pickup):
        raise ValueError("门店自提订单无需发顺丰到家，可使用「门店自配送」指派配送员")
    if not order.member_address_id:
        raise ValueError("订单无收货地址，无法推顺丰")

    fs = str(order.fulfillment_status or "").strip().lower()
    if not single_meal_fulfillment_allows_dispatch(order.fulfillment_status):
        raise ValueError("仅「待发货」或「顺丰取消」订单可推送顺丰（待取货/配送中或已完成的订单请勿重复操作）")

    st_row = db.get(Store, int(store_id))
    if not st_row:
        raise ValueError("门店不存在")
    tid = int(st_row.tenant_id)
    gset = merged_sf_integration_namespace(db, tid)
    if not gset.SF_OPEN_DEV_ID or not (gset.SF_OPEN_SECRET or "").strip():
        raise ValueError("请先在租户对接或环境变量配置顺丰开发者 dev_id 与 secret")
    if not (gset.SF_PICKUP_PHONE or "").strip() or not (gset.SF_PICKUP_ADDRESS or "").strip():
        raise ValueError("请配置顺丰取件电话与取件地址（租户对接或 .env）")

    gset = copy(gset)
    mode = apply_single_meal_sf_dispatch_account(gset, st_row, dispatch_mode=dispatch_mode)

    addr = db.get(MemberAddress, int(order.member_address_id))
    if not addr:
        raise ValueError("收货地址不存在")

    dish = db.get(MenuDish, int(order.dish_id)) if order.dish_id else None
    snap = (getattr(order, "dish_name", None) or "").strip()
    dish_name = snap or ((dish.name or "餐品").strip() if dish else None) or "餐品"

    base = get_settings()
    kg_unit = float(getattr(base, "SF_KG_PER_MEAL_UNIT", None) or 0.5)
    weight_kg = max(0.01, kg_unit * max(1, int(order.quantity or 1)))

    recv_lng = float(addr.lng) if addr.lng is not None else None
    recv_lat = float(addr.lat) if addr.lat is not None else None

    recv_phone = (addr.contact_phone or "").strip()
    recv_name = (addr.contact_name or "").strip()

    base_remark = f"单次点餐 #{order.id}".strip()
    addr_rmk = (addr.remarks or "").strip()
    retail_remark = f"{base_remark} {addr_rmk}".strip()[:2000] if addr_rmk else base_remark[:2000]

    stop_id = f"retail-smo-{order.id}"
    d = order.delivery_date
    if d is None:
        raise ValueError("订单缺少供餐日")

    if _has_active_success_push(db, d, stop_id, store_id=int(store_id)):
        raise ValueError(
            "该订单在供餐日仍有进行中的顺丰单，请勿重复推送（可在顺丰订单监控核对；若已取消请稍候同步后再推）"
        )

    row_sfc = SfSameCityRowBase(
        stop_id=stop_id,
        pickup_phone=(gset.SF_PICKUP_PHONE or "")[:20],
        map_location_text=(addr.map_location_text or "").strip(),
        door_detail=(addr.door_detail or "").strip(),
        recv_address=(addr.map_location_text or "").strip(),
        recv_building=(addr.door_detail or "").strip(),
        recv_name=recv_name or "收件人",
        recv_phone=recv_phone,
        recv_lng=recv_lng,
        recv_lat=recv_lat,
        product_category=dish_name[:80],
        weight_kg=weight_kg,
        push_immediately=True,
        expect_delivery_at=None,
        remark=retail_remark,
        is_direct=False,
        vehicle_type=(gset.SF_DEFAULT_VEHICLE_TYPE or "小轿车").strip(),
        is_insured=False,
        goods_value_yuan=None,
        subscription_pending_units=0,
        single_meal_count=max(1, int(order.quantity or 1)),
    )

    store_cfg = get_store_config(db, store_id=int(store_id))

    class _StoreWrap:
        __slots__ = ("store_name", "store_lng", "store_lat")

        def __init__(self, name: str | None, lng: float | None, lat: float | None):
            self.store_name = name
            self.store_lng = lng
            self.store_lat = lat

    store = _StoreWrap(store_cfg.store_name, store_cfg.store_lng, store_cfg.store_lat)

    now_ts = int(time.time())
    soid = f"OKFSMO{order.id}{uuid.uuid4().hex[:10]}"
    if len(soid) > 64:
        soid = soid[:64]

    snap_preview: dict[str, Any] = row_sfc.model_dump(mode="json")
    pld = _create_order_payload(
        row_sfc,
        shop_order_id=soid,
        gset=gset,
        store=store,
        now_ts=now_ts,
        delivery_date=d,
    )
    snap_db = _sf_push_request_snapshot(
        snap_preview,
        pld,
        gset=gset,
        fulfillment_single_meal_order_ids=[int(order.id)],
    )
    # 落库区分本次是及时单还是接驳单，便于事后核对走了哪个店铺
    snap_db["sf_dispatch_mode"] = mode

    failed_push_by_stop = _failed_push_id_by_stop(
        db,
        store_id=int(store_id),
        d=d,
        stop_ids={stop_id},
        push_kind=_SF_PUSH_KIND_SINGLE_MEAL_RETAIL,
    )
    existing_push_id = failed_push_by_stop.get(stop_id)

    return _PreparedSingleMealRetailSfPush(
        order_id=int(order.id),
        store_id=int(store_id),
        stop_id=stop_id,
        d=d,
        soid=soid,
        pld=pld,
        snap_preview=snap_preview,
        snap_db=snap_db,
        gset=gset,
        existing_push_id=existing_push_id,
        fs=fs,
        dev_id=int(gset.SF_OPEN_DEV_ID),
        app_key=(gset.SF_OPEN_SECRET or "").strip(),
        dispatch_mode=mode,
    )


def _finalize_single_meal_retail_sf_push_after_http(
    db: Session,
    prep: _PreparedSingleMealRetailSfPush,
    *,
    sf_response: dict[str, Any] | None,
    sf_error: SfOpenApiError | None,
    other_error: Exception | None = None,
) -> SfSameCityPushItemResult:
    """单次零售推顺丰：持锁落库（HTTP 已完成或已失败）。"""
    from app.services.order.single_meal_order_service import (
        link_single_meal_orders_to_sf_push_no_commit,
        mark_single_meals_sf_awaiting_pickup_on_push_no_commit,
    )

    with _sf_retail_order_push_lock(db, order_id=int(prep.order_id)):
        if _has_active_success_push(db, prep.d, prep.stop_id, store_id=int(prep.store_id)):
            raise ValueError(
                "该订单在供餐日仍有进行中的顺丰单，请勿重复推送（若顺丰侧已取消请稍候状态同步后再推）"
            )

        if sf_error is not None:
            db.rollback()
            ec = int(sf_error.error_code) if sf_error.error_code is not None else -1
            user_msg = sf_push_user_message(error_code=ec, message=str(sf_error))
            _persist_fail(
                db,
                prep.d,
                prep.stop_id,
                prep.soid,
                prep.snap_db,
                ec,
                user_msg,
                store_id=int(prep.store_id),
                push_kind=_SF_PUSH_KIND_SINGLE_MEAL_RETAIL,
                existing_push_id=prep.existing_push_id,
            )
            raise ValueError(user_msg) from sf_error

        if other_error is not None:
            db.rollback()
            _persist_fail(
                db,
                prep.d,
                prep.stop_id,
                prep.soid,
                prep.snap_db,
                -2,
                str(other_error)[:1000],
                store_id=int(prep.store_id),
                push_kind=_SF_PUSH_KIND_SINGLE_MEAL_RETAIL,
                existing_push_id=prep.existing_push_id,
            )
            raise ValueError(f"推单异常: {other_error!s}") from other_error

        if sf_response is None:
            raise ValueError("推单异常: 顺丰无响应")

        res = sf_response
        r = res.get("result")
        sfo, sfb = None, None
        if isinstance(r, dict):
            sfo, sfb = r.get("sf_order_id"), r.get("sf_bill_id")
        row_db = _upsert_sf_push_row(
            db,
            existing_push_id=prep.existing_push_id,
            store_id=int(prep.store_id),
            delivery_date=prep.d,
            stop_id=prep.stop_id,
            shop_order_id=prep.soid,
            sf_order_id=str(sfo) if sfo is not None else None,
            sf_bill_id=str(sfb) if sfb is not None else None,
            error_code=0,
            error_msg="",
            request_snapshot=prep.snap_db,
            response_json=res if isinstance(res, dict) else None,
            push_kind=_SF_PUSH_KIND_SINGLE_MEAL_RETAIL,
        )
        link_single_meal_orders_to_sf_push_no_commit(db, [int(prep.order_id)], row_db)
        mark_single_meals_sf_awaiting_pickup_on_push_no_commit(db, [int(prep.order_id)])
        order = db.get(SingleMealOrder, int(prep.order_id))
        if order is not None:
            db.add(order)
        db.commit()
        kind_label = "接驳单" if prep.dispatch_mode == SF_RETAIL_DISPATCH_RELAY else "及时单"
        msg = (
            f"已重新提交顺丰{kind_label}"
            if prep.fs == "sf_cancelled"
            else f"已提交顺丰{kind_label}"
        )
        return SfSameCityPushItemResult(
            stop_id=prep.stop_id,
            ok=True,
            message=msg,
            sf_order_id=str(sfo) if sfo is not None else None,
        )


def push_single_meal_retail_to_sf_bulk_item(
    *,
    order_id: int,
    store_id: int,
    dispatch_mode: str = SF_RETAIL_DISPATCH_INSTANT,
) -> dict[str, Any]:
    """
    批量推单次零售：准备 → 释放 DB → HTTP → 短连接落库。
    避免长时间占用连接池。``dispatch_mode`` 为 instant（及时单）或 relay（接驳单）。
    """
    from app.db.session import SessionLocal

    sdb = SessionLocal()
    try:
        try:
            prep = _prepare_single_meal_retail_sf_push(
                sdb,
                order_id=int(order_id),
                store_id=int(store_id),
                dispatch_mode=dispatch_mode,
            )
        except ValueError as e:
            return {"order_id": int(order_id), "ok": False, "message": str(e)}
    finally:
        sdb.close()

    sf_res: dict[str, Any] | None = None
    sf_err: SfOpenApiError | None = None
    other_err: Exception | None = None
    try:
        sf_res = _sf_http_create_order(prep.pld, dev_id=prep.dev_id, app_key=prep.app_key)
    except SfOpenApiError as e:
        sf_err = e
    except Exception as e:
        other_err = e

    sdb = SessionLocal()
    try:
        try:
            r = _finalize_single_meal_retail_sf_push_after_http(
                sdb,
                prep,
                sf_response=sf_res,
                sf_error=sf_err,
                other_error=other_err,
            )
            return {
                "order_id": int(order_id),
                "ok": True,
                "message": r.message or "已提交顺丰",
                "sf_order_id": r.sf_order_id,
            }
        except ValueError as e:
            return {"order_id": int(order_id), "ok": False, "message": str(e)}
    finally:
        sdb.close()


def run_retail_sf_bulk_in_waves(
    order_ids: list[int],
    *,
    push_one: Callable[[int], dict[str, Any]],
) -> dict[str, Any]:
    """
    零售/商城批量推顺丰：按波次执行，余额不足止损，顺序模式下节流。
    禁止一次性 submit 全部订单，避免外呼与连接池尖峰。
    """
    from app.services.sf_open.user_messages import (
        MSG_BALANCE_INSUFFICIENT,
        MSG_SKIPPED_AFTER_BALANCE,
        is_sf_balance_insufficient,
    )

    oids = [int(x) for x in order_ids]
    if not oids:
        return {"results": []}

    concurrency = int(get_settings().SF_PUSH_HTTP_CONCURRENCY or 1)
    results: list[dict[str, Any]] = []
    balance_halt = False
    hint: str | None = None
    api_push_count = 0
    queue = list(oids)

    while queue:
        if balance_halt:
            for oid in queue:
                results.append(
                    {"order_id": int(oid), "ok": False, "message": MSG_SKIPPED_AFTER_BALANCE}
                )
            break

        wave_size = 1 if concurrency <= 1 else min(concurrency, len(queue))
        wave = queue[:wave_size]
        queue = queue[wave_size:]

        if concurrency <= 1 or len(wave) == 1:
            for oid in wave:
                item = push_one(int(oid))
                results.append(item)
                api_push_count += 1
                if concurrency <= 1 and api_push_count % _SF_PUSH_THROTTLE_EVERY == 0:
                    time.sleep(_SF_PUSH_THROTTLE_SEC)
                if not item.get("ok") and is_sf_balance_insufficient(
                    error_code=None, message=str(item.get("message") or "")
                ):
                    balance_halt = True
                    hint = MSG_BALANCE_INSUFFICIENT
                    break
        else:
            workers = len(wave)
            with ThreadPoolExecutor(max_workers=workers) as pool:
                fut_map = {pool.submit(push_one, int(oid)): int(oid) for oid in wave}
                for fut in as_completed(fut_map):
                    item = fut.result()
                    results.append(item)
                    if not item.get("ok") and is_sf_balance_insufficient(
                        error_code=None, message=str(item.get("message") or "")
                    ):
                        balance_halt = True
                        hint = MSG_BALANCE_INSUFFICIENT

    results.sort(key=lambda x: int(x["order_id"]))
    out: dict[str, Any] = {"results": results}
    if hint:
        out["hint"] = hint
    return out


def push_single_meal_retail_to_sf(
    db: Session,
    *,
    order_id: int,
    store_id: int,
    dispatch_mode: str = SF_RETAIL_DISPATCH_INSTANT,
) -> SfSameCityPushItemResult:
    """
    订单管理：单次点餐直推顺丰 ``createorder``。

    ``dispatch_mode=instant`` 使用门店「零售推顺丰店铺ID」（及时单）。
    ``dispatch_mode=relay`` 使用租户对接顺丰店铺（接驳单，与配送大表同一账号）。
    dev_id/secret/取件信息两种都走租户合并配置。
    """
    prep = _prepare_single_meal_retail_sf_push(
        db,
        order_id=int(order_id),
        store_id=int(store_id),
        dispatch_mode=dispatch_mode,
    )
    sf_res: dict[str, Any] | None = None
    sf_err: SfOpenApiError | None = None
    other_err: Exception | None = None
    try:
        sf_res = _sf_http_create_order(prep.pld, dev_id=prep.dev_id, app_key=prep.app_key)
    except SfOpenApiError as e:
        sf_err = e
    except Exception as e:
        other_err = e
    return _finalize_single_meal_retail_sf_push_after_http(
        db,
        prep,
        sf_response=sf_res,
        sf_error=sf_err,
        other_error=other_err,
    )
