"""颜色 + 尺码只在有值时改写规格名，空值保持原规格名。"""

from app.services.retail.retail_spec import apparel_color_size, resolve_retail_spec, retail_spec_axes_key


def test_empty_axes_keep_original_label():
    label, color, size = resolve_retail_spec("  4码  ", None, "  ")
    assert label == "4码"
    assert color is None
    assert size is None
    assert retail_spec_axes_key(color, size) is None


def test_color_and_size_compose_label():
    label, color, size = resolve_retail_spec("手填的名字", " 黑色 ", " M ")
    assert label == "黑色 / M"
    assert color == "黑色"
    assert size == "M"
    assert retail_spec_axes_key(color, size) == ("黑色", "M")


def test_apparel_splits_combined_label_when_axes_empty():
    color, size = apparel_color_size(
        apparel=True, spec_label="蓝色 / XXL", spec_color=None, spec_size=None
    )
    assert color == "蓝色"
    assert size == "XXL"


def test_non_apparel_keeps_combined_label_as_spec():
    color, size = apparel_color_size(
        apparel=False, spec_label="大份 / 加料", spec_color=None, spec_size=None
    )
    assert color is None
    assert size is None


def test_only_size_still_composes():
    label, color, size = resolve_retail_spec("4码", None, "L")
    assert label == "L"
    assert color is None
    assert size == "L"
