"""本周菜单主食：不传表示不动，显式 null 才清空。"""

import pytest
from pydantic import ValidationError

from app.schemas.admin import WeeklySlotAssignIn
from app.schemas.menu_staple import StapleUpsertIn


def test_staple_upsert_defaults_enabled() -> None:
    body = StapleUpsertIn(name="杂粮饭")
    assert body.is_enabled is True
    assert body.id is None


def test_staple_upsert_rejects_blank_name() -> None:
    with pytest.raises(ValidationError):
        StapleUpsertIn(name="")


def test_weekly_slot_omitted_staple_is_not_a_clear() -> None:
    omitted = WeeklySlotAssignIn(week_start="2026-12-07", slot=1, dish_id=3, meal_period="lunch")
    assert "staple_id" not in omitted.model_fields_set
    cleared = WeeklySlotAssignIn(
        week_start="2026-12-07",
        slot=1,
        dish_id=3,
        meal_period="dinner",
        staple_id=None,
    )
    assert "staple_id" in cleared.model_fields_set
    assert cleared.staple_id is None


def test_weekly_slot_rejects_non_positive_staple_id() -> None:
    with pytest.raises(ValidationError):
        WeeklySlotAssignIn(
            week_start="2026-12-07",
            slot=1,
            dish_id=3,
            meal_period="lunch",
            staple_id=0,
        )
