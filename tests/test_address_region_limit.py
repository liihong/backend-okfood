"""门店开关：选地址是否必须落在配送片区内。"""

from app.models.store import Store
from app.services.shared.store_config_service import is_address_region_limit_enabled


class _StoreRow:
    def __init__(self, enabled: bool) -> None:
        self.address_region_limit_enabled = enabled


class _Db:
    def __init__(self, row: _StoreRow | None) -> None:
        self.row = row

    def get(self, model: type, store_id: int) -> _StoreRow | None:
        assert model is Store
        assert store_id == 1
        return self.row


def test_missing_store_keeps_address_region_limit() -> None:
    assert is_address_region_limit_enabled(_Db(None), 1) is True


def test_switch_off_disables_address_region_limit() -> None:
    assert is_address_region_limit_enabled(_Db(_StoreRow(False)), 1) is False


def test_switch_on_keeps_address_region_limit() -> None:
    assert is_address_region_limit_enabled(_Db(_StoreRow(True)), 1) is True
