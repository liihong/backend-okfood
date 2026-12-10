"""一次性：将指定会员全餐工单的「与午餐一起配送」快照改为分开配送。

用法：PYTHONPATH=. py -3.12 scripts/set_members_separate_lunch_dinner.py
"""
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.services.meal_period.combo_with_lunch import member_has_combo_delivered_with_lunch

# 租户1 快照曾为 1 的三位全餐会员
MEMBER_IDS = (248, 5531, 5550)


def main() -> None:
    eng = create_engine(get_settings().sqlalchemy_database_url)
    with eng.begin() as conn:
        r = conn.execute(
            text(
                """
                UPDATE member_card_orders o
                INNER JOIN members m ON m.id = o.member_id
                SET o.deliver_dinner_with_lunch_snapshot = 0
                WHERE m.id IN (248, 5531, 5550)
                  AND m.tenant_id = 1
                  AND o.pay_status = :paid AND o.applied_to_member = 1
                  AND JSON_CONTAINS(o.meal_periods_snapshot, '"lunch"')
                  AND JSON_CONTAINS(o.meal_periods_snapshot, '"dinner"')
                  AND o.deliver_dinner_with_lunch_snapshot = 1
                """
            ),
            {"paid": "已缴"},
        )
        print("rows_updated", r.rowcount)

    with Session(eng) as db:
        for mid in MEMBER_IDS:
            row = db.execute(
                text("SELECT name, phone FROM members WHERE id = :id"),
                {"id": mid},
            ).one()
            combo = member_has_combo_delivered_with_lunch(db, mid)
            print(mid, row.name, row.phone, "combo_after=", combo)

    with eng.connect() as conn:
        print("--- orders after ---")
        rows = conn.execute(
            text(
                """
                SELECT m.id, m.name, o.id, o.deliver_dinner_with_lunch_snapshot
                FROM members m
                JOIN member_card_orders o ON o.member_id = m.id
                WHERE m.id IN (248, 5531, 5550)
                  AND o.pay_status = :paid AND o.applied_to_member = 1
                  AND JSON_CONTAINS(o.meal_periods_snapshot, '"lunch"')
                  AND JSON_CONTAINS(o.meal_periods_snapshot, '"dinner"')
                """
            ),
            {"paid": "已缴"},
        )
        for row in rows:
            print(tuple(row))


if __name__ == "__main__":
    main()