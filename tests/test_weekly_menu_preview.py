"""周菜单预览：不传 week_start 时同时返回上周、本周、下周。"""

from datetime import date

from app.services.admin import admin_service


class _EmptyResult:
    def all(self):
        return []


class _DummyDb:
    def execute(self, *_args, **_kwargs):
        return _EmptyResult()


def test_weekly_preview_includes_last_week(monkeypatch) -> None:
    # 2026-12-10 周四，本周一 12-07，上周一 11-30，下周一 12-14
    monkeypatch.setattr(admin_service, "today_shanghai", lambda: date(2026, 12, 10))
    monkeypatch.setattr(
        "app.services.admin.menu_day_stock_service.weekly_slot_stock_extras",
        lambda *_args, **_kwargs: [],
    )

    data = admin_service.admin_weekly_menu_preview(_DummyDb(), None, store_id=1, meal_period="lunch")
    assert data["last_week_start"] == "2026-11-30"
    assert data["this_week_start"] == "2026-12-07"
    assert data["next_week_start"] == "2026-12-14"
    assert data["last_week"] == []
    assert data["this_week"] == []
    assert data["next_week"] == []
    assert data["meal_period"] == "lunch"


def test_weekly_preview_with_week_start_stays_single_week(monkeypatch) -> None:
    monkeypatch.setattr(
        admin_service,
        "_weekly_slots_payload",
        lambda *_args, **_kwargs: [{"slot": 1}],
    )

    data = admin_service.admin_weekly_menu_preview(
        _DummyDb(), date(2026, 12, 9), store_id=1, meal_period="dinner"
    )
    assert data["week_start"] == "2026-12-07"
    assert data["slots"] == [{"slot": 1}]
    assert "last_week_start" not in data
    assert "this_week_start" not in data
