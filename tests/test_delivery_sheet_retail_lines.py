"""配送大表并入单次零售：午餐/晚餐分开，片区合计含零售份数。

午晚餐运维视图不并入。营业概览 metrics 不走这条合并。

curl 示例（需管理员 Token，看 groups 里 order_kind=retail 的行）：

curl -sS "http://127.0.0.1:8000/api/admin/delivery-sheet/dinner?store_id=1&delivery_date=2026-12-04&include_member_stats=false" \\
  -H "Authorization: Bearer $TOKEN"
"""

from app.schemas.admin import (
    DeliverySheetGroupOut,
    DeliverySheetMemberOut,
    DeliverySheetOut,
    DeliverySheetStopOut,
)
from app.services.delivery.delivery_sheet_service import (
    _RetailSheetLine,
    _single_meal_sheet_period_clause,
    merge_retail_lines_into_delivery_groups,
    retail_sheet_meal_period_for_view,
)
from app.services.gift_coupon.service import member_ids_from_delivery_sheet


def _compiled(clause) -> str:
    return str(clause.compile(compile_kwargs={"literal_binds": True}))


def _sub_member(member_id: int = 7) -> DeliverySheetMemberOut:
    return DeliverySheetMemberOut(
        member_id=member_id,
        phone="13800000007",
        name="订阅会员",
        daily_meal_units=1,
        is_delivered=False,
    )


def _home_group() -> DeliverySheetGroupOut:
    member = _sub_member()
    return DeliverySheetGroupOut(
        area="中心医院区域",
        stops=[
            DeliverySheetStopOut(
                meal_count=1,
                pending_meal_count=1,
                delivered_meal_count=0,
                address_line="中心医院区域 东方国际",
                area="中心医院区域",
                members=[member],
            )
        ],
        stop_count=1,
        meal_total=1,
        pending_meal_total=1,
        delivered_meal_total=0,
    )


def _retail_line(**overrides) -> _RetailSheetLine:
    data = dict(
        order_id=91,
        member_id=8,
        name="零售客",
        phone="13900000008",
        quantity=2,
        is_delivered=False,
        store_pickup=False,
        area="中心医院区域",
        address_line="中心医院区域 3号楼",
        remarks=None,
        dish_title="鱼香肉丝",
        area_issue=False,
        missing_coords=False,
        sf_order_id=None,
    )
    data.update(overrides)
    return _RetailSheetLine(**data)


def test_lunch_and_dinner_views_pick_their_own_retail_period() -> None:
    assert retail_sheet_meal_period_for_view("lunch") == "lunch"
    assert retail_sheet_meal_period_for_view("dinner") == "dinner"
    assert retail_sheet_meal_period_for_view("lunch_dinner") is None


def test_dinner_clause_does_not_include_blank_period() -> None:
    sql = _compiled(_single_meal_sheet_period_clause("dinner"))
    assert "dinner" in sql
    assert "IS NULL" not in sql.upper()


def test_lunch_clause_keeps_historical_blank_period() -> None:
    sql = _compiled(_single_meal_sheet_period_clause("lunch")).upper()
    assert "LUNCH" in sql
    assert "IS NULL" in sql


def test_merge_puts_home_retail_in_region_and_pickup_aside() -> None:
    groups = [_home_group()]
    lines = [
        _retail_line(),
        _retail_line(
            order_id=92,
            member_id=9,
            name="自提客",
            phone="13700000009",
            quantity=1,
            store_pickup=True,
            area="门店自提",
            address_line="门店自提（到店取餐）",
            dish_title="番茄鸡蛋",
        ),
        _retail_line(
            order_id=93,
            member_id=10,
            name="二院客",
            phone="13600000010",
            quantity=3,
            area="二院区域",
            address_line="二院区域 住院部",
            dish_title="青菜",
        ),
    ]
    merged = merge_retail_lines_into_delivery_groups(
        groups, lines, {"中心医院区域", "二院区域"}
    )
    by_area = {g.area: g for g in merged}
    hospital = by_area["中心医院区域"]
    assert hospital.meal_total == 3
    assert hospital.stop_count == 2
    retail_members = [m for st in hospital.stops for m in st.members if m.order_kind == "retail"]
    assert len(retail_members) == 1
    assert retail_members[0].retail_order_id == 91
    assert retail_members[0].daily_meal_units == 2
    assert retail_members[0].meal_scope == "零售"
    assert by_area["二院区域"].meal_total == 3
    assert by_area["门店自提"].meal_total == 1
    assert by_area["门店自提"].stops[0].members[0].order_kind == "retail"
    assert merged[-1].area == "门店自提"


def test_merge_without_retail_does_not_rebuild_groups() -> None:
    groups = [_home_group()]
    assert merge_retail_lines_into_delivery_groups(groups, [], set()) is groups


def test_gift_coupon_skips_retail_rows() -> None:
    sub = _sub_member(7)
    retail = DeliverySheetMemberOut(
        member_id=8,
        phone="13900000008",
        name="零售客",
        daily_meal_units=2,
        order_kind="retail",
        retail_order_id=91,
        retail_dish_title="鱼香肉丝",
    )
    same_person_retail = DeliverySheetMemberOut(
        member_id=7,
        phone="13800000007",
        name="订阅会员",
        daily_meal_units=1,
        order_kind="retail",
        retail_order_id=94,
        retail_dish_title="米饭",
    )
    sheet = DeliverySheetOut(
        delivery_date="2026-12-04",
        groups=[
            DeliverySheetGroupOut(
                area="中心医院区域",
                stops=[
                    DeliverySheetStopOut(
                        meal_count=1,
                        pending_meal_count=1,
                        delivered_meal_count=0,
                        address_line="中心医院区域 东方国际",
                        area="中心医院区域",
                        members=[sub],
                    ),
                    DeliverySheetStopOut(
                        meal_count=1,
                        pending_meal_count=1,
                        delivered_meal_count=0,
                        address_line="中心医院区域 另一址",
                        area="中心医院区域",
                        members=[same_person_retail],
                    ),
                    DeliverySheetStopOut(
                        meal_count=2,
                        pending_meal_count=2,
                        delivered_meal_count=0,
                        address_line="中心医院区域 3号楼",
                        area="中心医院区域",
                        members=[retail],
                    ),
                ],
                stop_count=3,
                meal_total=4,
                pending_meal_total=4,
                delivered_meal_total=0,
            )
        ],
    )
    found = member_ids_from_delivery_sheet(sheet)
    assert set(found) == {7}
    assert found[7].name == "订阅会员"
