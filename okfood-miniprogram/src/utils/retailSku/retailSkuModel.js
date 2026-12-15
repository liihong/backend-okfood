/**
 * 商城零售 SKU 领域工具：规格可选性、默认规格、购物车行组装。
 * 供菜单页规格抽屉与商品详情页共用，避免重复逻辑。
 */

/** @typedef {object} RetailSkuPublic
 * @property {number} id
 * @property {string} [spec_label]
 * @property {string|null} [spec_color]
 * @property {string|null} [spec_size]
 * @property {string|number|null} [unit_price_yuan]
 * @property {string|number|null} [list_price_yuan]
 * @property {boolean} [is_on_shelf]
 * @property {boolean} [stock_limited]
 * @property {number|null} [stock_remaining]
 * @property {number|null} [sold_count]
 */

/** @typedef {object} RetailSpuDetailLike
 * @property {number} id
 * @property {string} title
 * @property {string|null} [subtitle]
 * @property {string|null} [cover_image_url]
 * @property {string[]|null} [gallery_urls]
 * @property {string|number|null} [price_min_yuan]
 * @property {RetailSkuPublic[]} [skus]
 */

/**
 * 判断 SKU 是否可在前端选择（上架且有库存）。
 * @param {RetailSkuPublic|null|undefined} sku
 */
export function isRetailSkuSelectable(sku) {
  if (!sku?.is_on_shelf) return false
  if (sku.stock_limited && sku.stock_remaining != null && Number(sku.stock_remaining) <= 0) {
    return false
  }
  return true
}

/**
 * 从列表中选取默认可售规格；若无则可售则回退第一项。
 * @param {RetailSkuPublic[]} skus
 */
export function pickDefaultRetailSku(skus) {
  const list = Array.isArray(skus) ? skus : []
  return list.find(isRetailSkuSelectable) || list[0] || null
}

/**
 * 线上历史数据只有规格名「蓝色 / S」。没有单独的颜色、尺码字段时，按这个格式拆开。
 * @param {RetailSkuPublic|null|undefined} sku
 * @returns {{ color: string, size: string } | null}
 */
function axesFromSpecLabel(sku) {
  const label = String(sku?.spec_label || '').trim()
  const parts = label.split(' / ')
  if (parts.length !== 2) return null
  const color = parts[0].trim()
  const size = parts[1].trim()
  if (!color || !size) return null
  return { color, size }
}

/** @param {RetailSkuPublic|null|undefined} sku */
export function retailSkuColor(sku) {
  const explicit = String(sku?.spec_color || '').trim()
  if (explicit) return explicit
  return axesFromSpecLabel(sku)?.color || ''
}

/** @param {RetailSkuPublic|null|undefined} sku */
export function retailSkuSize(sku) {
  const explicit = String(sku?.spec_size || '').trim()
  if (explicit) return explicit
  return axesFromSpecLabel(sku)?.size || ''
}

/**
 * 任一 SKU 带了颜色或尺码时，用两级选择；否则仍是一条规格名。
 * @param {RetailSkuPublic[]} skus
 * @returns {{ mode: 'matrix' | 'single', colors: string[], sizes: string[] }}
 */
export function buildRetailSpecAxes(skus) {
  const list = Array.isArray(skus) ? skus : []
  const colors = []
  const sizes = []
  const colorSeen = new Set()
  const sizeSeen = new Set()
  let usesAxes = false
  for (const sku of list) {
    const color = retailSkuColor(sku)
    const size = retailSkuSize(sku)
    if (color || size) usesAxes = true
    if (color && !colorSeen.has(color)) {
      colorSeen.add(color)
      colors.push(color)
    }
    if (size && !sizeSeen.has(size)) {
      sizeSeen.add(size)
      sizes.push(size)
    }
  }
  return { mode: usesAxes ? 'matrix' : 'single', colors, sizes }
}

/**
 * @param {RetailSkuPublic[]} skus
 * @param {string} color
 * @param {string} size
 */
export function findRetailSkuByAxes(skus, color, size) {
  const wantColor = String(color || '').trim()
  const wantSize = String(size || '').trim()
  const list = Array.isArray(skus) ? skus : []
  return list.find((sku) => retailSkuColor(sku) === wantColor && retailSkuSize(sku) === wantSize) || null
}

/**
 * 有尺码时用「颜色横排 + 尺码竖排」。没有尺码的商品仍走原来的规格芯片。
 * @param {RetailSkuPublic[]} skus
 */
export function retailSkuUsesSizeList(skus) {
  const list = Array.isArray(skus) ? skus : []
  if (list.length < 2) return false
  const axes = buildRetailSpecAxes(list)
  if (!(axes.mode === 'matrix' && axes.colors.length > 0 && axes.sizes.length > 0)) return false
  // 有一条对不上颜色+尺码时，保持原来的规格芯片，避免把普通商品拆乱
  return list.every((sku) => retailSkuColor(sku) && retailSkuSize(sku))
}

/**
 * 尺码行数量允许为 0，上限仍是库存和单笔 50。
 * @param {number} quantity
 * @param {number} delta
 * @param {RetailSkuPublic|null} sku
 */
export function clampRetailSizeQuantity(quantity, delta, sku) {
  let next = Math.max(0, (Number(quantity) || 0) + (Number(delta) || 0))
  if (sku?.stock_limited && sku.stock_remaining != null) {
    next = Math.min(next, Math.max(0, Number(sku.stock_remaining)))
  }
  return Math.min(next, 50)
}

/**
 * 选中规格后的展示价。
 * @param {RetailSkuPublic|null} sku
 * @param {RetailSpuDetailLike|null} detail
 */
export function formatRetailSkuPriceText(sku, detail) {
  if (sku?.unit_price_yuan != null) return Number(sku.unit_price_yuan).toFixed(2)
  const min = detail?.price_min_yuan
  return min != null ? Number(min).toFixed(2) : '0.00'
}

/** @param {RetailSkuPublic|null} sku */
export function formatRetailSkuListPriceText(sku) {
  const lp = sku?.list_price_yuan
  if (lp == null || String(lp).trim() === '') return ''
  return Number(lp).toFixed(2)
}

/**
 * 计算数量步进上限（库存与单笔上限 50）。
 * @param {number} quantity
 * @param {number} delta
 * @param {RetailSkuPublic|null} sku
 */
export function nextRetailSkuQuantity(quantity, delta, sku) {
  const d = Number(delta) || 0
  let next = Math.max(1, (Number(quantity) || 1) + d)
  if (sku?.stock_limited && sku.stock_remaining != null) {
    next = Math.min(next, Math.max(1, Number(sku.stock_remaining)))
  }
  return Math.min(next, 50)
}

/**
 * 组装写入本地购物车的商品快照。
 * @param {RetailSpuDetailLike} detail
 * @param {RetailSkuPublic} sku
 * @param {string} [coverUrl] 已优化或原始封面图
 * @returns {import('@/utils/retailCart/retailCartTypes.js').RetailCartProductInput|null}
 */
export function buildRetailCartProductFromSpu(detail, sku, coverUrl = '') {
  if (!detail || !sku) return null
  const title = sku.spec_label ? `${detail.title} · ${sku.spec_label}` : detail.title
  const cover =
    coverUrl ||
    (Array.isArray(detail.gallery_urls)
      ? String(detail.gallery_urls.find((u) => String(u || '').trim()) || '')
      : '') ||
    (detail.cover_image_url != null ? String(detail.cover_image_url) : '')
  return {
    retailProductId: Number(sku.id),
    spuId: Number(detail.id),
    spuTitle: detail.title,
    specLabel: sku.spec_label || '',
    title,
    unitPriceYuan: sku.unit_price_yuan,
    listPriceYuan: sku.list_price_yuan,
    coverImageUrl: cover,
    stockRemaining: sku.stock_remaining != null ? Number(sku.stock_remaining) : null,
    stockLimited: !!sku.stock_limited,
    soldCount: sku.sold_count != null ? Number(sku.sold_count) : 0,
  }
}