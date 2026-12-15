"""零售 SKU 规格：单规格名，或颜色 + 尺码。

颜色、尺码都为空时，行为与原来的 spec_label 完全一致。
任一有值时，规格名由二者拼接，订单、拣货、购物车仍只读 spec_label。
"""

from __future__ import annotations


def _clean(value: str | None, limit: int) -> str | None:
    text = (value or "").strip()
    if not text:
        return None
    return text[:limit]


def resolve_retail_spec(
    spec_label: str | None,
    spec_color: str | None,
    spec_size: str | None,
) -> tuple[str | None, str | None, str | None]:
    """返回 (规格名, 颜色, 尺码)。

    颜色或尺码有值时，规格名固定为「颜色 / 尺码」，避免各端展示和库存对不上。
    两者都空时，沿用调用方传入的规格名。
    """
    color = _clean(spec_color, 32)
    size = _clean(spec_size, 32)
    if color or size:
        label = " / ".join(part for part in (color, size) if part)
        return label[:128], color, size
    return _clean(spec_label, 128), None, None


def split_combined_spec_label(spec_label: str | None) -> tuple[str, str] | None:
    """把「蓝色 / S」拆成颜色和尺码。不是这个格式则返回 None。"""
    text = (spec_label or "").strip()
    parts = text.split(" / ")
    if len(parts) != 2:
        return None
    color, size = parts[0].strip(), parts[1].strip()
    if not color or not size:
        return None
    return color, size


def apparel_color_size(
    *,
    apparel: bool,
    spec_label: str | None,
    spec_color: str | None,
    spec_size: str | None,
) -> tuple[str | None, str | None]:
    """服装在颜色、尺码还没入库时，用规格名回填，避免再被当成一条默认规格。"""
    color = (spec_color or "").strip() or None
    size = (spec_size or "").strip() or None
    if apparel and not color and not size:
        split = split_combined_spec_label(spec_label)
        if split:
            return split
    return color, size


def retail_spec_axes_key(spec_color: str | None, spec_size: str | None) -> tuple[str, str] | None:
    """颜色、尺码都空时返回 None，不参与组合唯一校验。"""
    color = (spec_color or "").strip()
    size = (spec_size or "").strip()
    if not color and not size:
        return None
    return color, size
