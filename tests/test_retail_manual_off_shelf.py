"""管理端手动建单：下架商品可开单，顾客下单仍拦截。"""

from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app.services.retail.retail_order_amount import assert_retail_product_orderable


def _sku(*, store_id: int = 1, on_shelf: bool = False, spu_id: int = 10) -> SimpleNamespace:
    return SimpleNamespace(store_id=store_id, is_on_shelf=on_shelf, spu_id=spu_id)


def _spu(*, store_id: int = 1, on_shelf: bool = False, category_id: int | None = None) -> SimpleNamespace:
    return SimpleNamespace(store_id=store_id, is_on_shelf=on_shelf, category_id=category_id)


def test_manual_order_allows_off_shelf_sku_and_spu() -> None:
    """手动建单跳过上下架，规格和商品都下架时仍返回 SPU。"""
    spu = _spu(on_shelf=False)
    row = assert_retail_product_orderable(
        None,
        product=_sku(on_shelf=False),
        store_id=1,
        spu=spu,
        require_on_shelf=False,
    )
    assert row is spu


def test_customer_order_still_rejects_off_shelf_spu() -> None:
    """默认路径（小程序下单）商品下架仍拒绝。"""
    with pytest.raises(HTTPException) as exc:
        assert_retail_product_orderable(
            None,
            product=_sku(on_shelf=True),
            store_id=1,
            spu=_spu(on_shelf=False),
        )
    assert exc.value.status_code == 400
    assert exc.value.detail == "商品已下架"


def test_customer_order_still_rejects_off_shelf_sku() -> None:
    """默认路径规格下架仍拒绝，且先于商品上下架判断。"""
    with pytest.raises(HTTPException) as exc:
        assert_retail_product_orderable(
            None,
            product=_sku(on_shelf=False),
            store_id=1,
            spu=_spu(on_shelf=True),
        )
    assert exc.value.status_code == 400
    assert exc.value.detail == "该规格已下架"


def test_manual_order_still_rejects_other_store_product() -> None:
    """手动建单也不允许跨门店商品。"""
    with pytest.raises(HTTPException) as exc:
        assert_retail_product_orderable(
            None,
            product=_sku(store_id=2, on_shelf=False),
            store_id=1,
            spu=_spu(on_shelf=False),
            require_on_shelf=False,
        )
    assert exc.value.status_code == 404
