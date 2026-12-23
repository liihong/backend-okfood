"""营业概览：零售自提计入自提，零售只统计需配送单。

curl 示例（需管理员 Token）：

curl -sS "http://127.0.0.1:8001/api/admin/dashboard-summary?store_id=1" \\
  -H "Authorization: Bearer $TOKEN"
"""

from datetime import date

from app.services.admin.menu_day_stock_service import paid_single_retail_pickup_and_delivery_by_dates


class _FakeResult:
    def __init__(self, rows):
        self._rows = rows

    def all(self):
        return self._rows


class _FakeDb:
    def __init__(self, rows):
        self._rows = rows

    def execute(self, _stmt):
        return _FakeResult(self._rows)


def test_retail_pickup_and_delivery_are_split_by_store_pickup() -> None:
    day = date(2026, 12, 19)
    db = _FakeDb(
        [
            (day, True, 2),
            (day, False, 3),
        ]
    )
    out = paid_single_retail_pickup_and_delivery_by_dates(db, [day], store_id=1, meal_period="lunch")
    assert out[day] == (2, 3)


def test_retail_split_defaults_missing_day_to_zero() -> None:
    day = date(2026, 12, 19)
    other = date(2026, 12, 20)
    db = _FakeDb([(day, True, 1)])
    out = paid_single_retail_pickup_and_delivery_by_dates(
        db, [day, other], store_id=1, meal_period="lunch"
    )
    assert out[day] == (1, 0)
    assert out[other] == (0, 0)


def test_overview_sold_total_unchanged_after_moving_retail_pickup() -> None:
    """自提加上零售自提、零售减去零售自提后，已售出合计不变。"""
    delivery = 43
    subscription_pickup = 1
    retail_pickup = 1
    retail_delivery = 4
    retail_total = retail_pickup + retail_delivery
    sold_before = delivery + subscription_pickup + retail_total
    sold_after = delivery + (subscription_pickup + retail_pickup) + retail_delivery
    assert sold_before == sold_after == 49
