"""晚餐门店自提核销走晚餐名单，午餐自提仍走午餐名单。"""

from datetime import date
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app.services.admin.admin_delivery_fulfillment_service import (
    _eligible_ids_pickup,
    _subscription_fulfilled_apply,
)


def test_dinner_pickup_ids_do_not_use_lunch_list(monkeypatch: pytest.MonkeyPatch) -> None:
    called: dict[str, bool] = {}

    def fake_dinner(db, **kwargs):
        called["dinner"] = True
        assert kwargs["store_id"] == 1
        return [SimpleNamespace(id=4599)], {}

    def fake_lunch(db, **kwargs):
        called["lunch"] = True
        return [SimpleNamespace(id=1)], {}

    monkeypatch.setattr(
        "app.services.dinner.eligibility.eligible_members_for_dinner_store_pickup",
        fake_dinner,
    )
    monkeypatch.setattr(
        "app.services.delivery.courier_service.eligible_members_for_store_pickup",
        fake_lunch,
    )
    ids = _eligible_ids_pickup(None, date(2026, 12, 1), store_id=1, meal_period="dinner")
    assert ids == {4599}
    assert called.get("dinner") is True
    assert "lunch" not in called


def test_lunch_pickup_ids_stay_on_lunch_list(monkeypatch: pytest.MonkeyPatch) -> None:
    called: dict[str, bool] = {}

    def fake_dinner(db, **kwargs):
        called["dinner"] = True
        return [SimpleNamespace(id=4599)], {}

    def fake_lunch(db, **kwargs):
        called["lunch"] = True
        return [SimpleNamespace(id=8)], {}

    monkeypatch.setattr(
        "app.services.dinner.eligibility.eligible_members_for_dinner_store_pickup",
        fake_dinner,
    )
    monkeypatch.setattr(
        "app.services.admin.admin_delivery_fulfillment_service.eligible_members_for_store_pickup",
        fake_lunch,
    )
    ids = _eligible_ids_pickup(None, date(2026, 12, 1), store_id=1, meal_period="lunch")
    assert ids == {8}
    assert called.get("lunch") is True
    assert "dinner" not in called


def test_dinner_pickup_mark_is_no_longer_rejected() -> None:
    with pytest.raises(HTTPException) as caught:
        _subscription_fulfilled_apply(
            None,
            member_id=4599,
            delivery_date=date(2026, 12, 1),
            operator_tag="admin:test",
            kind="pickup",
            ok_ids=set(),
            meal_period="dinner",
        )
    assert caught.value.status_code == 400
    assert "不支持" not in str(caught.value.detail)
