from datetime import date, datetime

from sqlalchemy import BigInteger, Date, DateTime, ForeignKey, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.core.timeutil import beijing_now_naive


class WeeklyMenuSlot(Base):
    """每周槽位：week_start（周一）+ slot（1–7）对应具体供餐日；本周/下周仅 week_start 不同。"""

    __tablename__ = "weekly_menu_slot"
    __table_args__ = (
        UniqueConstraint(
            "store_id", "week_start", "slot", "meal_period", name="uk_weekly_slot_store_week_slot_period"
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    store_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("stores.id", onupdate="CASCADE"), nullable=False, index=True
    )
    week_start: Mapped[date] = mapped_column(Date, nullable=False)
    slot: Mapped[int] = mapped_column(Integer, nullable=False)
    meal_period: Mapped[str] = mapped_column(
        String(16), nullable=False, default="lunch", comment="lunch=午餐；dinner=晚餐"
    )
    dish_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("menu_dish.id", onupdate="CASCADE"), nullable=False)
    paired_drink_id: Mapped[int | None] = mapped_column(
        BigInteger, nullable=True, comment="随餐饮，menu_drink.id，可空"
    )
    staple_id: Mapped[int | None] = mapped_column(
        BigInteger, nullable=True, comment="主食，menu_staple.id，按每天餐次设置，可空"
    )
    total_stock: Mapped[int | None] = mapped_column(
        Integer, nullable=True, default=None, comment="日总份(含订阅与单次)；NULL=未配置(单次卡不可售)"
    )
    created_at: Mapped[datetime] = mapped_column(DateTime, default=beijing_now_naive)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=beijing_now_naive, onupdate=beijing_now_naive)
