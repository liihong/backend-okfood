"""管理端主食。路径挂在 /api/admin/staple，和菜品、随餐饮分开注册。"""

from typing import Annotated

from fastapi import APIRouter, Depends, Query

from app.core.deps import SessionDep, admin_staff_subject, require_admin_tenant_store
from app.schemas.menu_staple import StapleUpsertIn
from app.services.admin import menu_staple_service as svc
from app.utils.response import dump_model, success

router = APIRouter(prefix="/admin", tags=["管理端-主食"])


def _store_id(db: SessionDep, admin_username: str, store_id: int) -> int:
    _, sid = require_admin_tenant_store(db, admin_username=admin_username, store_id=store_id)
    return sid


@router.get("/staples")
def list_staples(
    db: SessionDep,
    admin_username: str = Depends(admin_staff_subject),
    store_id: Annotated[int, Query(description="门店 id，默认 1")] = 1,
    enabled_only: bool = False,
):
    """主食列表。本周菜单的主食下拉用这份数据。"""
    sid = _store_id(db, admin_username, store_id)
    rows = svc.list_staples_admin(db, store_id=sid, enabled_only=enabled_only)
    return success(data=[dump_model(row) for row in rows], msg="获取成功")


@router.get("/staple/{staple_id}")
def staple_detail(
    staple_id: int,
    db: SessionDep,
    admin_username: str = Depends(admin_staff_subject),
    store_id: Annotated[int, Query(description="门店 id，默认 1")] = 1,
):
    """单条主食。"""
    sid = _store_id(db, admin_username, store_id)
    row = svc.get_staple_admin(db, staple_id, store_id=sid)
    return success(data=dump_model(row), msg="获取成功")


@router.post("/staple")
def save_staple(
    body: StapleUpsertIn,
    db: SessionDep,
    admin_username: str = Depends(admin_staff_subject),
    store_id: Annotated[int, Query(description="门店 id，默认 1")] = 1,
):
    """新建或更新主食。带 id 为更新。"""
    sid = _store_id(db, admin_username, store_id)
    row = svc.upsert_staple(db, body, store_id=sid)
    return success(data=dump_model(row), msg="主食已保存")


@router.delete("/staple/{staple_id}")
def remove_staple(
    staple_id: int,
    db: SessionDep,
    admin_username: str = Depends(admin_staff_subject),
    store_id: Annotated[int, Query(description="门店 id，默认 1")] = 1,
):
    """删除主食。仍被本周菜单选用时拒绝删除。"""
    sid = _store_id(db, admin_username, store_id)
    svc.delete_staple(db, staple_id, store_id=sid)
    return success(msg="主食已删除")
