"""配送大表接驳清单：零售单按订单拆行，可勾选的才允许推。"""

from app.services.delivery.sf_same_city_service import (
    parse_retail_sheet_stop_id,
    retail_sheet_row_can_push,
    retail_sheet_stop_id,
)


def test_retail_sheet_stop_id_roundtrip():
    assert retail_sheet_stop_id(18) == "retail-smo-18"
    assert parse_retail_sheet_stop_id("retail-smo-18") == 18
    assert parse_retail_sheet_stop_id("retail-smo-") is None
    assert parse_retail_sheet_stop_id("abc") is None


def test_only_pending_or_sf_cancelled_retail_can_be_checked():
    assert retail_sheet_row_can_push(
        delivered=False, fulfillment_status="pending", active_push=False
    )
    assert retail_sheet_row_can_push(
        delivered=False, fulfillment_status="sf_cancelled", active_push=False
    )
    assert not retail_sheet_row_can_push(
        delivered=True, fulfillment_status="pending", active_push=False
    )
    assert not retail_sheet_row_can_push(
        delivered=False, fulfillment_status="accepted", active_push=False
    )
    assert not retail_sheet_row_can_push(
        delivered=False, fulfillment_status="pending", active_push=True
    )
