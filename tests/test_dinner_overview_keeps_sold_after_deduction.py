"""晚餐营业概览的到家销售含已出餐但扣次后不再应送的会员，与配送大表一致。"""

from datetime import date
from types import SimpleNamespace

from app.services.delivery.delivery_sheet_service import delivery_sheet_metrics_for_dinner_date


def test_dinner_overview_keeps_home_sales_after_balance_deduction(monkeypatch) -> None:
    still_selling = SimpleNamespace(id=11)
    deducted_after_delivery = SimpleNamespace(id=22)
    seen_pickup_home: set[int] = set()

    monkeypatch.setattr(
        "app.services.delivery.delivery_sheet_service.is_subscription_delivery_day",
        lambda _d: True,
    )
    monkeypatch.setattr(
        "app.services.delivery.delivery_sheet_service.DeliverySheetDaySnapshots.load",
        lambda *args, **kwargs: SimpleNamespace(meal_period="dinner"),
    )
    monkeypatch.setattr(
        "app.services.delivery.delivery_sheet_service._store_delivered_member_ids_on_date",
        lambda *args, **kwargs: {22},
    )
    monkeypatch.setattr(
        "app.services.delivery.delivery_sheet_service._home_members_for_dinner_delivery_sheet",
        lambda *args, **kwargs: ([still_selling], {}),
    )
    monkeypatch.setattr(
        "app.services.delivery.delivery_sheet_service._tenant_id_for_store",
        lambda db, store_id: 1,
    )

    def fake_extra(db, **kwargs):
        assert kwargs["already_home"] == {11}
        assert kwargs["day_delivered_member_ids"] == {22}
        return [deducted_after_delivery], {}, [], {}

    monkeypatch.setattr(
        "app.services.delivery.delivery_sheet_service.extra_delivered_ineligible_subscribers",
        fake_extra,
    )

    class _Units:
        def units_for(self, member):
            return 1

    monkeypatch.setattr(
        "app.services.delivery.delivery_sheet_service.DeliverySheetMealUnitsContext.from_day_snapshots",
        lambda day_snap, db=None: _Units(),
    )

    def fake_pickup(*args, **kwargs):
        seen_pickup_home.update(kwargs["already_home"])
        return 0, 0

    monkeypatch.setattr(
        "app.services.delivery.delivery_sheet_service._dinner_pickup_meal_split",
        fake_pickup,
    )

    metrics = delivery_sheet_metrics_for_dinner_date(
        None,
        delivery_date=date(2026, 12, 10),
        store_id=1,
    )

    assert metrics.home_pending_meal_total == 1
    assert metrics.home_delivered_meal_total == 1
    assert metrics.meal_total == 2
    assert seen_pickup_home == {11, 22}
