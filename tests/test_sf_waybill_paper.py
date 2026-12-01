"""顺丰备餐面单：锁定 76×130，不受打印机档案更大尺寸影响；袋贴模板不受影响。"""

from app.schemas.store_print import (
    DELIVERY_ENJOY_MEAL_KEY,
    DELIVERY_MEAL_FULL_KEY,
    SF_WAYBILL_PAPER_HEIGHT_MM,
    SF_WAYBILL_PAPER_WIDTH_MM,
    LabelItemIn,
)
from app.services.print.label_renderer import render_label_payload


def _delivery_item() -> LabelItemIn:
    return LabelItemIn(
        region="中心医院",
        store_name="OK饭",
        address="3号楼502",
        name="李女士",
        phone_masked="132****6633",
        meal_category="午餐卡",
        units=1,
        delivery_date="2026-07-29",
        order_no="ZX001",
        sf_order_id="SF6504306526672",
        order_kind="delivery",
    )


def test_meal_full_locks_sf_standard_paper_despite_profile_100x150() -> None:
    payload = render_label_payload(
        _delivery_item(),
        DELIVERY_MEAL_FULL_KEY,
        paper_width_mm=100,
        paper_height_mm=150,
    )
    assert payload.lodop_layout is not None
    layout = payload.lodop_layout
    assert layout.paper_width_mm == SF_WAYBILL_PAPER_WIDTH_MM
    assert layout.paper_height_mm == SF_WAYBILL_PAPER_HEIGHT_MM
    assert layout.layout_style == "sf_waybill"
    assert layout.content_height_mm == float(SF_WAYBILL_PAPER_HEIGHT_MM)


def test_compact_template_keeps_profile_paper_size() -> None:
    payload = render_label_payload(
        _delivery_item(),
        "delivery_compact",
        paper_width_mm=80,
        paper_height_mm=60,
    )
    assert payload.lodop_layout is not None
    assert payload.lodop_layout.paper_width_mm == 80
    assert payload.lodop_layout.paper_height_mm == 60
    assert payload.lodop_layout.layout_style != "sf_waybill"


def test_enjoy_meal_still_locks_75x50() -> None:
    payload = render_label_payload(
        _delivery_item(),
        DELIVERY_ENJOY_MEAL_KEY,
        paper_width_mm=100,
        paper_height_mm=150,
    )
    assert payload.lodop_layout is not None
    assert payload.lodop_layout.paper_width_mm == 75
    assert payload.lodop_layout.paper_height_mm == 50