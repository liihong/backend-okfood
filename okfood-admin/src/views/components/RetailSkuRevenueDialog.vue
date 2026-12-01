<script setup>
/**
 * 财务中心：商城订单实收营业额。
 * 默认按商品（SPU）饼图展示；可展开 SKU 明细表。窗口与财务卡「商城订单」一致（日 / 月 / 累计）。
 */
import { computed, ref, watch } from 'vue'
import { apiJson, handleAdminLogout } from '../../admin/core.js'
import { showToast } from '../../composables/useToast.js'

const props = defineProps({
  visible: { type: Boolean, default: false },
  /** day | month | cumulative */
  window: { type: String, default: 'month' },
  /** window=day 时 YYYY-MM-DD */
  calendarDate: { type: String, default: '' },
  /** window=month 时 YYYY-MM */
  calendarMonth: { type: String, default: '' },
})

const emit = defineEmits(['update:visible'])

const loading = ref(false)
/** @type {import('vue').Ref<Array<SkuRow>>} */
const rows = ref([])
const orderCount = ref(0)
const amountYuan = ref('0')
const periodLabel = ref('')

/**
 * @typedef {Object} SkuRow
 * @property {number} retail_product_id
 * @property {string} sku_name
 * @property {string | null} spu_title
 * @property {string | null} spec_label
 * @property {number} quantity
 * @property {number} order_count
 * @property {string | number} amount_yuan
 */

const dialogVisible = computed({
  get: () => props.visible,
  set: (v) => emit('update:visible', v),
})

const dialogTitle = computed(() => {
  const label = periodText(periodLabel.value || fallbackPeriod())
  return `商城订单商品营业额 · ${label}`
})

/** 是否展开 SKU 粒度明细表 */
const showSkuDetail = ref(false)

/** 饼图色板（与财务页主色系统协调） */
const PIE_COLORS = [
  '#1a5c45',
  '#2d8a66',
  '#4cb88a',
  '#7dd3b0',
  '#3d8fd9',
  '#f4a261',
  '#e76f51',
  '#9b8ec4',
  '#6c757d',
]

/** 从 SKU 行解析商品（SPU）展示名 */
function productTitleOf(row) {
  const spu = String(row.spu_title || '').trim()
  if (spu) return spu
  const name = String(row.sku_name || '').trim()
  const sep = name.indexOf(' · ')
  if (sep > 0) return name.slice(0, sep)
  return name || '未命名商品'
}

/**
 * 按商品聚合营业额（不按 SKU / 规格拆分）
 * @type {import('vue').ComputedRef<Array<{ name: string; amount: number; quantity: number; share: number; color: string }>>}
 */
const productSlices = computed(() => {
  /** @type {Map<string, { name: string; amount: number; quantity: number }>} */
  const map = new Map()
  for (const row of rows.value) {
    const name = productTitleOf(row)
    const prev = map.get(name) || { name, amount: 0, quantity: 0 }
    prev.amount += Number(row.amount_yuan) || 0
    prev.quantity += Number(row.quantity) || 0
    map.set(name, prev)
  }
  const list = [...map.values()].sort((a, b) => b.amount - a.amount)
  const total = list.reduce((s, it) => s + it.amount, 0)
  return list.map((it, index) => ({
    ...it,
    share: total > 0 ? (it.amount / total) * 100 : 0,
    color: PIE_COLORS[index % PIE_COLORS.length],
  }))
})

/** 无数据时饼图占位；有数据时用 conic-gradient 绘制 */
const pieDiskStyle = computed(() => {
  const slices = productSlices.value
  if (!slices.length) {
    return { background: 'var(--el-fill-color-light, #e8ece9)' }
  }
  let acc = 0
  const stops = slices.map((s) => {
    const pct = s.share
    const start = acc
    acc += pct
    return `${s.color} ${start}% ${acc}%`
  })
  return { background: `conic-gradient(${stops.join(', ')})` }
})

const hasProductData = computed(() => productSlices.value.length > 0)

function fallbackPeriod() {
  if (props.window === 'day') return props.calendarDate || '当日'
  if (props.window === 'month') return props.calendarMonth || '当月'
  return '累计'
}

/** 2026-09-24 / 2026-09 → 中文日期 */
function periodText(raw) {
  const day = /^(\d{4})-(\d{2})-(\d{2})$/.exec(raw || '')
  if (day) return `${day[1]}年${Number(day[2])}月${Number(day[3])}日`
  const month = /^(\d{4})-(\d{2})$/.exec(raw || '')
  if (month) return `${month[1]}年${Number(month[2])}月`
  return raw || '累计'
}

function fmtYuan(raw) {
  const n = Number(raw)
  if (!Number.isFinite(n)) return '—'
  return n.toLocaleString('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })
}

const totalAmount = computed(() => {
  return rows.value.reduce((sum, row) => sum + (Number(row.amount_yuan) || 0), 0)
})

function shareText(amount) {
  const total = totalAmount.value
  const n = Number(amount) || 0
  if (total <= 0) return '—'
  return `${((n / total) * 100).toFixed(2)}%`
}

function buildQuery() {
  const params = new URLSearchParams({ window: props.window || 'month' })
  if (props.window === 'day' && props.calendarDate) {
    params.set('calendar_date', props.calendarDate)
  }
  if (props.window === 'month' && props.calendarMonth) {
    params.set('calendar_month', props.calendarMonth)
  }
  return params.toString()
}

async function loadRows() {
  loading.value = true
  try {
    const data = await apiJson(`/api/admin/finance/retail-sku-revenue?${buildQuery()}`, {}, { auth: true })
    rows.value = Array.isArray(data?.items) ? data.items : []
    orderCount.value = Number(data?.order_count) || 0
    amountYuan.value = data?.amount_yuan ?? '0'
    periodLabel.value = String(data?.period_label || '')
  } catch (e) {
    if (handleAdminLogout(e)) return
    showToast(e instanceof Error ? e.message : 'SKU 营业额加载失败', 'error')
    rows.value = []
    orderCount.value = 0
    amountYuan.value = '0'
  } finally {
    loading.value = false
  }
}

function summaryMethod({ columns, data }) {
  const qty = data.reduce((sum, row) => sum + (Number(row.quantity) || 0), 0)
  const amt = data.reduce((sum, row) => sum + (Number(row.amount_yuan) || 0), 0)
  return columns.map((col, index) => {
    if (index === 0) return '合计'
    if (col.property === 'quantity') return String(qty)
    if (col.property === 'amount_yuan') return `¥${fmtYuan(amt)}`
    if (col.property === 'order_count') return `${orderCount.value} 笔订单`
    return ''
  })
}

watch(
  () => props.visible,
  (open) => {
    if (open) {
      showSkuDetail.value = false
      void loadRows()
    }
  },
)
</script>

<template>
  <el-dialog
    v-model="dialogVisible"
    :title="dialogTitle"
    width="820px"
    destroy-on-close
    append-to-body
  >
    <el-alert
      type="info"
      :closable="false"
      show-icon
      title="仅统计当前仍为已支付的商城订单。用了优惠券的订单按券前金额比例分摊实收；下图按商品汇总，不区分规格 SKU。"
      class="sku-revenue-alert"
    />

    <section v-loading="loading" class="product-revenue-chart" aria-label="商品销售额饼图">
      <div v-if="hasProductData" class="product-revenue-layout">
        <div class="product-revenue-pie-wrap">
          <div
            class="product-revenue-pie"
            :style="pieDiskStyle"
            role="img"
            :aria-label="`共 ${productSlices.length} 个商品`"
          />
          <div class="product-revenue-pie-hole">
            <span class="product-revenue-pie-total-label">实收合计</span>
            <span class="product-revenue-pie-total">¥{{ fmtYuan(amountYuan) }}</span>
            <span class="product-revenue-pie-orders">{{ orderCount }} 笔订单</span>
          </div>
        </div>
        <ul class="product-revenue-legend">
          <li v-for="slice in productSlices" :key="slice.name" class="product-revenue-legend-item">
            <span class="product-revenue-swatch" :style="{ background: slice.color }" />
            <span class="product-revenue-name" :title="slice.name">{{ slice.name }}</span>
            <span class="product-revenue-meta">
              ¥{{ fmtYuan(slice.amount) }}
              <span class="product-revenue-pct">{{ slice.share.toFixed(2) }}%</span>
            </span>
          </li>
        </ul>
      </div>
      <p v-else-if="!loading" class="product-revenue-empty">该时段暂无已支付商城订单</p>

      <el-table
        class="product-revenue-table"
        :data="productSlices"
        stripe
        size="small"
        empty-text="该时段暂无数据"
      >
        <el-table-column prop="name" label="商品" min-width="200" show-overflow-tooltip />
        <el-table-column prop="quantity" label="销量" width="88" align="right" />
        <el-table-column label="占比" width="88" align="right">
          <template #default="{ row }">
            {{ row.share.toFixed(2) }}%
          </template>
        </el-table-column>
        <el-table-column label="营业额（元）" width="130" align="right">
          <template #default="{ row }">
            ¥{{ fmtYuan(row.amount) }}
          </template>
        </el-table-column>
      </el-table>

      <div class="sku-detail-toggle">
        <el-button text type="primary" @click="showSkuDetail = !showSkuDetail">
          {{ showSkuDetail ? '收起 SKU 明细' : '查看 SKU 明细（含规格）' }}
        </el-button>
      </div>
    </section>

    <el-table
      v-show="showSkuDetail"
      v-loading="loading"
      :data="rows"
      stripe
      max-height="460"
      empty-text="该时段暂无已支付商城订单"
      show-summary
      :summary-method="summaryMethod"
    >
      <el-table-column prop="sku_name" label="SKU" min-width="220" show-overflow-tooltip />
      <el-table-column prop="spec_label" label="规格" min-width="100" show-overflow-tooltip>
        <template #default="{ row }">
          {{ row.spec_label || '—' }}
        </template>
      </el-table-column>
      <el-table-column prop="quantity" label="销量" width="90" align="right" />
      <el-table-column prop="order_count" label="订单笔数" width="100" align="right" />
      <el-table-column label="占比" width="90" align="right">
        <template #default="{ row }">
          {{ shareText(row.amount_yuan) }}
        </template>
      </el-table-column>
      <el-table-column prop="amount_yuan" label="营业额（元）" width="140" align="right">
        <template #default="{ row }">
          ¥{{ fmtYuan(row.amount_yuan) }}
        </template>
      </el-table-column>
    </el-table>
    <template #footer>
      <el-button @click="dialogVisible = false">关闭</el-button>
    </template>
  </el-dialog>
</template>

<style scoped>
.sku-revenue-alert {
  margin-bottom: 12px;
}

.product-revenue-chart {
  min-height: 120px;
}

.product-revenue-layout {
  display: flex;
  flex-wrap: wrap;
  align-items: flex-start;
  gap: 20px 28px;
  margin-bottom: 16px;
}

.product-revenue-pie-wrap {
  position: relative;
  flex: 0 0 auto;
  width: 168px;
  height: 168px;
}

.product-revenue-pie {
  width: 100%;
  height: 100%;
  border-radius: 50%;
  box-shadow: inset 0 0 0 1px rgba(0, 0, 0, 0.06);
}

.product-revenue-pie-hole {
  position: absolute;
  inset: 22%;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  border-radius: 50%;
  background: var(--el-bg-color, #fff);
  text-align: center;
  line-height: 1.25;
  box-shadow: 0 0 0 1px var(--el-border-color-lighter, #ebeef5);
}

.product-revenue-pie-total-label {
  font-size: 11px;
  color: var(--el-text-color-secondary);
}

.product-revenue-pie-total {
  margin-top: 2px;
  font-size: 14px;
  font-weight: 800;
  color: var(--el-text-color-primary);
}

.product-revenue-pie-orders {
  margin-top: 2px;
  font-size: 10px;
  color: var(--el-text-color-secondary);
}

.product-revenue-legend {
  flex: 1 1 240px;
  margin: 0;
  padding: 0;
  list-style: none;
  display: flex;
  flex-direction: column;
  gap: 8px;
  max-height: 168px;
  overflow-y: auto;
}

.product-revenue-legend-item {
  display: grid;
  grid-template-columns: 12px 1fr auto;
  gap: 8px;
  align-items: center;
  font-size: 13px;
}

.product-revenue-swatch {
  width: 12px;
  height: 12px;
  border-radius: 3px;
  flex-shrink: 0;
}

.product-revenue-name {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  color: var(--el-text-color-primary);
}

.product-revenue-meta {
  white-space: nowrap;
  font-variant-numeric: tabular-nums;
  color: var(--el-text-color-regular);
}

.product-revenue-pct {
  margin-left: 6px;
  font-size: 12px;
  color: var(--el-text-color-secondary);
}

.product-revenue-empty {
  margin: 8px 0 16px;
  text-align: center;
  color: var(--el-text-color-secondary);
  font-size: 14px;
}

.product-revenue-table {
  margin-bottom: 4px;
}

.sku-detail-toggle {
  margin-bottom: 8px;
}
</style>
