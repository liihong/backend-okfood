"""主食库。只给本周菜单按每天餐次选用，不和后厨食材出成率混在一起。"""

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.menu_staple import MenuStaple
from app.models.weekly_menu_slot import WeeklyMenuSlot
from app.schemas.menu_staple import StapleAdminOut, StapleUpsertIn


def _staple_out(row: MenuStaple) -> StapleAdminOut:
    return StapleAdminOut(
        id=int(row.id),
        name=row.name,
        is_enabled=bool(row.is_enabled),
        created_at=row.created_at.isoformat() if row.created_at else "",
    )


def assert_store_staple(db: Session, *, staple_id: int | None, store_id: int) -> int | None:
    """主食必须是本店的。空表示这一餐不配主食。停用的仍可留在已经选过的餐次上。"""
    if staple_id is None:
        return None
    row = db.get(MenuStaple, int(staple_id))
    if row is None or int(row.store_id) != int(store_id):
        raise HTTPException(status_code=400, detail="主食不存在或不属于本店")
    return int(row.id)


def list_staples_admin(db: Session, *, store_id: int, enabled_only: bool = False) -> list[StapleAdminOut]:
    stmt = select(MenuStaple).where(MenuStaple.store_id == int(store_id)).order_by(MenuStaple.id.desc())
    if enabled_only:
        stmt = stmt.where(MenuStaple.is_enabled.is_(True))
    return [_staple_out(row) for row in db.scalars(stmt).all()]


def get_staple_admin(db: Session, staple_id: int, *, store_id: int) -> StapleAdminOut:
    row = db.get(MenuStaple, int(staple_id))
    if row is None or int(row.store_id) != int(store_id):
        raise HTTPException(status_code=404, detail="主食不存在")
    return _staple_out(row)


def upsert_staple(db: Session, body: StapleUpsertIn, *, store_id: int) -> StapleAdminOut:
    sid = int(store_id)
    name = body.name.strip()
    if not name:
        raise HTTPException(status_code=400, detail="请填写主食名称")
    if body.id is not None:
        row = db.get(MenuStaple, int(body.id))
        if row is None or int(row.store_id) != sid:
            raise HTTPException(status_code=404, detail="主食不存在")
        row.name = name
        row.is_enabled = body.is_enabled
    else:
        row = MenuStaple(store_id=sid, name=name, is_enabled=body.is_enabled)
        db.add(row)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=400, detail="已有同名主食")
    db.refresh(row)
    return _staple_out(row)


def delete_staple(db: Session, staple_id: int, *, store_id: int) -> None:
    sid = int(store_id)
    row = db.get(MenuStaple, int(staple_id))
    if row is None or int(row.store_id) != sid:
        raise HTTPException(status_code=404, detail="主食不存在")
    used_on_slot = db.scalar(
        select(func.count())
        .select_from(WeeklyMenuSlot)
        .where(WeeklyMenuSlot.store_id == sid, WeeklyMenuSlot.staple_id == int(row.id))
    )
    if used_on_slot:
        raise HTTPException(status_code=400, detail="仍有本周菜单在用这款主食，请先改掉再删除")
    db.delete(row)
    db.commit()
