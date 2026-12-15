<template>
  <!-- 衣服：颜色横排，尺码竖排，每个尺码单独改数量 -->
  <view v-if="sizeListMode">
    <view v-if="axes.colors.length" class="spec-block">
      <text class="spec-block__label">颜色</text>
      <view class="spec-block__chips">
        <view
          v-for="color in axes.colors"
          :key="color"
          class="spec-chip spec-chip--pill"
          :class="{ 'spec-chip--on': color === selectedColor, 'spec-chip--disabled': colorDisabled(color) }"
          @tap="() => onPickColor(color)"
        >
          <text>{{ color }}</text>
        </view>
      </view>
    </view>
    <view class="spec-block">
      <text class="spec-block__label">尺码</text>
      <view class="size-list">
        <view
          v-for="row in sizeRows"
          :key="row.sku.id"
          class="size-row"
          :class="{ 'size-row--off': !row.selectable }"
        >
          <text class="size-row__name">{{ row.size }}</text>
          <text class="size-row__price">¥{{ row.price }}</text>
          <text v-if="!row.selectable" class="size-row__sold">售罄</text>
          <view v-else class="size-step">
            <view class="size-step__btn" @tap="() => onChangeSizeQty(row.sku, -1)">−</view>
            <text class="size-step__num">{{ qtyOf(row.sku) }}</text>
            <view class="size-step__btn" @tap="() => onChangeSizeQty(row.sku, 1)">+</view>
          </view>
        </view>
      </view>
      <text class="size-sum">共 {{ totalQty }} 件 ¥{{ totalAmount }}</text>
    </view>
  </view>

  <!-- 只有颜色、没有尺码：仍是一排规格 -->
  <view v-else-if="axes.mode === 'matrix'">
    <text class="spec-block__label">颜色</text>
    <view class="spec-block__chips">
      <view
        v-for="color in axes.colors"
        :key="color"
        class="spec-chip spec-chip--pill"
        :class="{ 'spec-chip--on': color === selectedColor, 'spec-chip--disabled': colorDisabled(color) }"
        @tap="() => onPickColor(color)"
      >
        <text>{{ color }}</text>
      </view>
    </view>
  </view>

  <!-- 旧商品：一条规格名 -->
  <view v-else>
    <text class="spec-block__label">选择规格</text>
    <view class="spec-block__chips">
      <view
        v-for="s in skus"
        :key="s.id"
        class="spec-chip"
        :class="{ 'spec-chip--on': selectedSkuId === s.id, 'spec-chip--disabled': !isRetailSkuSelectable(s) }"
        @tap="() => emit('select', s)"
      >
        <text>{{ s.spec_label || '默认' }}</text>
      </view>
    </view>
  </view>
</template>

<script setup>
import { computed, ref, watch } from 'vue'
import {
  buildRetailSpecAxes,
  clampRetailSizeQuantity,
  findRetailSkuByAxes,
  formatRetailSkuPriceText,
  isRetailSkuSelectable,
  retailSkuColor,
  retailSkuSize,
  retailSkuUsesSizeList,
} from '@/utils/retailSku/retailSkuModel.js'

const props = defineProps({
  skus: { type: Array, default: () => [] },
  selectedSkuId: { default: null },
})

const emit = defineEmits(['select', 'quantities'])

const qtyBySkuId = ref({})

const axes = computed(() => buildRetailSpecAxes(props.skus))
const sizeListMode = computed(() => retailSkuUsesSizeList(props.skus))

const selectedSku = computed(
  () => props.skus.find((s) => Number(s.id) === Number(props.selectedSkuId)) || null,
)

const selectedColor = computed(() => retailSkuColor(selectedSku.value))

/** 当前颜色下的尺码行，没有这个组合的尺码不展示 */
const sizeRows = computed(() => {
  if (!sizeListMode.value) return []
  return axes.value.sizes
    .map((size) => {
      const sku = findRetailSkuByAxes(props.skus, selectedColor.value, size)
      if (!sku) return null
      return {
        size: retailSkuSize(sku) || size,
        sku,
        price: formatRetailSkuPriceText(sku, null),
        selectable: isRetailSkuSelectable(sku),
      }
    })
    .filter(Boolean)
})

const totalQty = computed(() => sizeRows.value.reduce((sum, row) => sum + qtyOf(row.sku), 0))

const totalAmount = computed(() => {
  const sum = sizeRows.value.reduce((acc, row) => {
    const price = Number(row.sku.unit_price_yuan)
    const qty = qtyOf(row.sku)
    if (!Number.isFinite(price) || qty < 1) return acc
    return acc + price * qty
  }, 0)
  return sum.toFixed(2)
})

function qtyOf(sku) {
  return Number(qtyBySkuId.value[Number(sku?.id)] || 0)
}

function emitLines() {
  const lines = []
  for (const row of sizeRows.value) {
    const quantity = qtyOf(row.sku)
    if (quantity > 0) lines.push({ sku: row.sku, quantity })
  }
  emit('quantities', lines)
}

function resetQty() {
  qtyBySkuId.value = {}
  emitLines()
}

watch(
  () => props.skus,
  () => {
    resetQty()
  },
)

watch(selectedColor, (next, prev) => {
  if (next === prev) return
  resetQty()
})

function colorDisabled(color) {
  return !props.skus.some((s) => retailSkuColor(s) === color && isRetailSkuSelectable(s))
}

function onPickColor(color) {
  if (colorDisabled(color)) {
    uni.showToast({ title: '该颜色不可选', icon: 'none' })
    return
  }
  const sameColor = props.skus.filter((s) => retailSkuColor(s) === color)
  const keep = findRetailSkuByAxes(props.skus, color, retailSkuSize(selectedSku.value))
  const sku =
    (keep && isRetailSkuSelectable(keep) ? keep : null) ||
    sameColor.find((s) => isRetailSkuSelectable(s) && retailSkuSize(s)) ||
    sameColor.find(isRetailSkuSelectable) ||
    sameColor[0]
  if (sku) emit('select', sku)
}

function onChangeSizeQty(sku, delta) {
  if (!isRetailSkuSelectable(sku)) {
    uni.showToast({ title: '该尺码不可选', icon: 'none' })
    return
  }
  const next = clampRetailSizeQuantity(qtyOf(sku), delta, sku)
  if (next === qtyOf(sku) && delta > 0) {
    uni.showToast({ title: '已达库存上限', icon: 'none' })
    return
  }
  qtyBySkuId.value = { ...qtyBySkuId.value, [Number(sku.id)]: next }
  emitLines()
  if (next > 0) emit('select', sku)
}
</script>

<style lang="scss" scoped>
.spec-block + .spec-block {
  margin-top: 28rpx;
}

.spec-block__label {
  display: block;
  font-size: 26rpx;
  font-weight: 800;
  color: #334155;
  margin-bottom: 16rpx;
}

.spec-block__chips {
  display: flex;
  flex-wrap: wrap;
  gap: 16rpx;
}

.spec-chip {
  padding: 12rpx 28rpx;
  border-radius: 12rpx;
  border: 1rpx solid #e2e8f0;
  font-size: 24rpx;
  color: #334155;
  font-weight: 700;
}

.spec-chip--pill {
  border-radius: 999rpx;
}

.spec-chip--on {
  border-color: #0d5c46;
  background: #ecfdf5;
  color: #0d5c46;
}

.spec-chip--disabled {
  opacity: 0.45;
}

.size-list {
  display: flex;
  flex-direction: column;
}

.size-row {
  display: flex;
  flex-direction: row;
  align-items: center;
  gap: 16rpx;
  min-height: 88rpx;
  border-bottom: 1rpx solid #f1f5f9;
}

.size-row--off {
  opacity: 0.45;
}

.size-row__name {
  width: 120rpx;
  flex-shrink: 0;
  font-size: 28rpx;
  font-weight: 800;
  color: #1e293b;
}

.size-row__price {
  flex: 1;
  font-size: 26rpx;
  font-weight: 700;
  color: #64748b;
}

.size-row__sold {
  font-size: 24rpx;
  color: #94a3b8;
}

.size-step {
  display: flex;
  flex-direction: row;
  align-items: center;
  border: 1rpx solid #e2e8f0;
  border-radius: 8rpx;
  overflow: hidden;
}

.size-step__btn {
  width: 56rpx;
  height: 52rpx;
  display: flex;
  align-items: center;
  justify-content: center;
  font-size: 32rpx;
  color: #64748b;
  background: #fff;
}

.size-step__num {
  min-width: 48rpx;
  text-align: center;
  font-size: 26rpx;
  font-weight: 800;
  color: #1e293b;
}

.size-sum {
  display: block;
  margin-top: 16rpx;
  text-align: right;
  font-size: 24rpx;
  font-weight: 700;
  color: #64748b;
}
</style>
