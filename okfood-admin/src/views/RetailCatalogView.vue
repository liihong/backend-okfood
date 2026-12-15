<script setup>
defineOptions({ name: 'RetailCatalogView' })
import { ref, computed, onMounted, onActivated, onBeforeUnmount, nextTick } from 'vue'
import { ElMessageBox } from 'element-plus'
import RetailSpuEditView from './retail/RetailSpuEditView.vue'
import StatRollNumber from '../components/StatRollNumber.vue'
import { apiJson, adminAccessToken, handleAdminLogout, dishImageDisplayUrl } from '../admin/core.js'
import { showToast } from '../composables/useToast.js'

/** 无分类或分类已不存在的商品，归到左侧「未分类」 */
const UNCATEGORIZED = 'none'

/** 商品抽屉：null 为新建，数字为编辑中的 SPU */
const spuDrawerOpen = ref(false)
const editingSpuId = ref(/** @type {number | null} */ (null))
const storeId = ref(1)
const categories = ref([])
const spus = ref([])
const loadingCat = ref(false)
const loadingSpu = ref(false)
/** @type {import('vue').Ref<number | 'none' | null>} null 表示全部 */
const filterCatId = ref(null)
const keyword = ref('')
const catKeyword = ref('')
/** @type {import('vue').Ref<'all' | 'on' | 'off'>} */
const shelfFilter = ref('all')
const rollKey = ref(0)
const tableHostRef = ref(/** @type {HTMLElement | null} */ (null))
const tableHeight = ref(360)

const qs = computed(() => new URLSearchParams({ store_id: String(storeId.value || 1) }).toString())

function fmtPriceYuan(v) {
  if (v === null || v === undefined || String(v).trim() === '') return null
  const n = Number(v)
  if (!Number.isFinite(n)) return null
  return n.toLocaleString('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })
}

function priceRangeText(row) {
  const lo = fmtPriceYuan(row.price_min_yuan)
  const hi = fmtPriceYuan(row.price_max_yuan)
  if (lo == null) return '—'
  if (hi == null || hi === lo) return `¥${lo}`
  return `¥${lo} ~ ¥${hi}`
}

function juiceBottleClass(row) {
  const t = `${row.title || ''}${row.subtitle || ''}`
  if (t.includes('3日') || t.includes('液断') || t.includes('绿')) return 'retail-juice--green'
  if (t.includes('粉') || t.includes('蜜桃') || t.includes('莓')) return 'retail-juice--pink'
  return 'retail-juice--orange'
}

function coversOf(row) {
  const url = dishImageDisplayUrl(row.cover_image_url)
  return url ? [url] : []
}

async function fetchCategories() {
  if (!adminAccessToken.value) return
  loadingCat.value = true
  try {
    const data = await apiJson(`/api/admin/catalog/retail-categories?${qs.value}`, {}, { auth: true })
    categories.value = Array.isArray(data) ? data : []
    const selected = filterCatId.value
    if (typeof selected === 'number' && !categories.value.some((c) => Number(c.id) === selected)) {
      filterCatId.value = null
    }
  } catch (e) {
    if (e?.status === 401) {
      alert('登录已过期')
      handleAdminLogout()
      return
    }
    showToast(e instanceof Error ? e.message : '分类加载失败', 'error')
  } finally {
    loadingCat.value = false
  }
}

/**
 * 一次拉全部门店商品，分类、上下架、搜索都在页面里筛。
 * 左侧件数才能和右侧列表对上，切换分类也不用再等接口。
 */
async function fetchSpus() {
  if (!adminAccessToken.value) return
  loadingSpu.value = true
  try {
    const p = new URLSearchParams({ store_id: String(storeId.value || 1) })
    const data = await apiJson(`/api/admin/catalog/retail-spus?${p.toString()}`, {}, { auth: true })
    spus.value = Array.isArray(data) ? data : []
  } catch (e) {
    if (e?.status === 401) {
      alert('登录已过期')
      handleAdminLogout()
      return
    }
    showToast(e instanceof Error ? e.message : '商品加载失败', 'error')
  } finally {
    loadingSpu.value = false
  }
}

function categoryName(id) {
  if (id == null || id === '') return '未分类'
  const c = categories.value.find((x) => Number(x.id) === Number(id))
  return c ? c.name : '未分类'
}

function knownCategoryId(id) {
  if (id == null || id === '') return null
  const hit = categories.value.find((c) => Number(c.id) === Number(id))
  return hit ? Number(hit.id) : null
}

function matchesKeyword(row) {
  const q = keyword.value.trim().toLowerCase()
  if (!q) return true
  const title = String(row.title || '').toLowerCase()
  const sub = String(row.subtitle || '').toLowerCase()
  return title.includes(q) || sub.includes(q)
}

function matchesShelf(row) {
  if (shelfFilter.value === 'on') return Boolean(row.is_on_shelf)
  if (shelfFilter.value === 'off') return !row.is_on_shelf
  return true
}

const keywordMatched = computed(() => spus.value.filter(matchesKeyword))

function inCurrentCategory(row) {
  const id = filterCatId.value
  const bucket = knownCategoryId(row.category_id)
  if (id == null) return true
  if (id === UNCATEGORIZED) return bucket == null
  return bucket === Number(id)
}

/** 上下架件数跟当前分类走，和标题上的件数对得上 */
const shelfStats = computed(() => {
  let on = 0
  let off = 0
  for (const row of keywordMatched.value) {
    if (!inCurrentCategory(row)) continue
    if (row.is_on_shelf) on += 1
    else off += 1
  }
  return { all: on + off, on, off }
})

/** 已套上搜索和上下架，还没套分类。左侧件数用这份 */
const scopedSpus = computed(() => keywordMatched.value.filter(matchesShelf))

const countByCategory = computed(() => {
  /** @type {Map<number, number>} */
  const map = new Map()
  let none = 0
  for (const row of scopedSpus.value) {
    const id = knownCategoryId(row.category_id)
    if (id == null) {
      none += 1
      continue
    }
    map.set(id, (map.get(id) || 0) + 1)
  }
  return { map, none, total: scopedSpus.value.length }
})

const visibleCategories = computed(() => {
  const q = catKeyword.value.trim().toLowerCase()
  if (!q) return categories.value
  return categories.value.filter((c) => String(c.name || '').toLowerCase().includes(q))
})

const filteredSpus = computed(() => {
  const id = filterCatId.value
  if (id == null) return scopedSpus.value
  if (id === UNCATEGORIZED) {
    return scopedSpus.value.filter((row) => knownCategoryId(row.category_id) == null)
  }
  return scopedSpus.value.filter((row) => knownCategoryId(row.category_id) === Number(id))
})

const currentCategory = computed(() => {
  const id = filterCatId.value
  if (typeof id !== 'number') return null
  return categories.value.find((c) => Number(c.id) === id) || null
})

const currentScopeName = computed(() => {
  if (filterCatId.value == null) return '全部'
  if (filterCatId.value === UNCATEGORIZED) return '未分类'
  return currentCategory.value?.name || '分类'
})

const showUncategorized = computed(
  () => countByCategory.value.none > 0 || filterCatId.value === UNCATEGORIZED,
)

const emptyText = computed(() => {
  if (keyword.value.trim() || shelfFilter.value !== 'all') return '没有符合条件的商品'
  if (filterCatId.value != null) return '这个分类还没有商品'
  return '暂无商品'
})

/** 新建商品时带上当前分类；「全部 / 未分类」不预填 */
const createCategoryId = computed(() => (typeof filterCatId.value === 'number' ? filterCatId.value : null))

function selectCategory(id) {
  filterCatId.value = id
}

function isCatActive(id) {
  if (id == null) return filterCatId.value == null
  if (id === UNCATEGORIZED) return filterCatId.value === UNCATEGORIZED
  return Number(filterCatId.value) === Number(id)
}

function countOf(id) {
  return countByCategory.value.map.get(Number(id)) || 0
}

const catDialog = ref(false)
const catSaving = ref(false)
const catEditingId = ref(null)
const catDialogTitle = computed(() => (catEditingId.value ? '编辑分类' : '新建分类'))

function defaultCatForm() {
  return {
    name: '',
    sort_order: 0,
    is_active: true,
    extra_delivery_enabled: false,
    delivery_fee_yuan: 5,
    delivery_max_qty: 5,
    delivery_qty_unit: '盒',
  }
}

const catForm = ref(defaultCatForm())

function categoryPayloadFromForm() {
  const name = String(catForm.value.name || '').trim()
  const base = {
    name,
    sort_order: Number(catForm.value.sort_order) || 0,
    is_active: Boolean(catForm.value.is_active),
  }
  if (catForm.value.extra_delivery_enabled) {
    return {
      ...base,
      delivery_pricing_mode: 'extra_rule',
      delivery_rule: {
        rule_type: 'qty_threshold_fee',
        qty_unit_label: String(catForm.value.delivery_qty_unit || '盒').trim() || '盒',
        fee_yuan: Number(catForm.value.delivery_fee_yuan) || 0,
        max_qty_inclusive: Math.max(1, Number(catForm.value.delivery_max_qty) || 5),
      },
    }
  }
  return { ...base, delivery_pricing_mode: 'included' }
}

function openCatCreate() {
  catEditingId.value = null
  catForm.value = defaultCatForm()
  catDialog.value = true
}

function openCatEdit(row) {
  catEditingId.value = row.id
  const extra = row.delivery_pricing_mode === 'extra_rule'
  const rule = row.delivery_rule && typeof row.delivery_rule === 'object' ? row.delivery_rule : {}
  catForm.value = {
    name: row.name,
    sort_order: row.sort_order,
    is_active: row.is_active,
    extra_delivery_enabled: extra,
    delivery_fee_yuan: Number(rule.fee_yuan) || 5,
    delivery_max_qty: Number(rule.max_qty_inclusive) || 5,
    delivery_qty_unit: rule.qty_unit_label || '盒',
  }
  catDialog.value = true
}

function onCatCommand(cmd, row) {
  if (cmd === 'edit') openCatEdit(row)
  else if (cmd === 'delete') void removeCategory(row)
}

async function saveCategory() {
  const name = String(catForm.value.name || '').trim()
  if (!name) {
    showToast('请输入分类名称', 'error')
    return
  }
  catSaving.value = true
  const sid = encodeURIComponent(String(storeId.value || 1))
  const creating = !catEditingId.value
  try {
    const payload = categoryPayloadFromForm()
    let saved = null
    if (catEditingId.value) {
      saved = await apiJson(`/api/admin/catalog/retail-categories/${catEditingId.value}?store_id=${sid}`, {
        method: 'PATCH',
        body: JSON.stringify(payload),
      }, { auth: true })
    } else {
      saved = await apiJson(`/api/admin/catalog/retail-categories?store_id=${sid}`, {
        method: 'POST',
        body: JSON.stringify(payload),
      }, { auth: true })
    }
    showToast('已保存')
    catDialog.value = false
    await fetchCategories()
    if (creating && saved && saved.id != null) {
      catKeyword.value = ''
      filterCatId.value = Number(saved.id)
    }
  } catch (e) {
    showToast(e instanceof Error ? e.message : '保存失败', 'error')
  } finally {
    catSaving.value = false
  }
}

async function removeCategory(row) {
  try {
    await ElMessageBox.confirm(
      `确定删除分类「${row.name}」？若该分类下仍有商品，将无法删除。`,
      '删除确认',
      {
        type: 'warning',
        confirmButtonText: '删除',
        cancelButtonText: '取消',
      },
    )
  } catch {
    return
  }
  const sid = encodeURIComponent(String(storeId.value || 1))
  try {
    await apiJson(`/api/admin/catalog/retail-categories/${row.id}?store_id=${sid}`, { method: 'DELETE' }, { auth: true })
    showToast('已删除')
    if (Number(filterCatId.value) === Number(row.id)) filterCatId.value = null
    await fetchCategories()
    await fetchSpus()
  } catch (e) {
    showToast(e instanceof Error ? e.message : '删除失败', 'error')
  }
}

function openSpuCreate() {
  editingSpuId.value = null
  spuDrawerOpen.value = true
}

function openSpuEdit(row) {
  editingSpuId.value = Number(row.id)
  spuDrawerOpen.value = true
}

async function removeSpu(row) {
  try {
    await ElMessageBox.confirm(
      `确定删除商品「${row.title}」？需先删除全部规格 SKU。`,
      '删除确认',
      {
        type: 'warning',
        confirmButtonText: '删除',
        cancelButtonText: '取消',
      },
    )
  } catch {
    return
  }
  const sid = encodeURIComponent(String(storeId.value || 1))
  try {
    await apiJson(`/api/admin/catalog/retail-spus/${row.id}?store_id=${sid}`, { method: 'DELETE' }, { auth: true })
    showToast('已删除')
    await fetchSpus()
  } catch (e) {
    showToast(e instanceof Error ? e.message : '删除失败', 'error')
  }
}

async function toggleSpuShelf(row) {
  const sid = encodeURIComponent(String(storeId.value || 1))
  try {
    await apiJson(`/api/admin/catalog/retail-spus/${row.id}?store_id=${sid}`, {
      method: 'PATCH',
      body: JSON.stringify({ is_on_shelf: !row.is_on_shelf }),
    }, { auth: true })
    row.is_on_shelf = !row.is_on_shelf
  } catch (e) {
    showToast(e instanceof Error ? e.message : '操作失败', 'error')
  }
}

function measureTable() {
  const host = tableHostRef.value
  if (!host) return
  const next = Math.floor(host.clientHeight)
  if (next > 120) tableHeight.value = next
}

let resizeObserver = null

async function reloadAll() {
  await Promise.all([fetchCategories(), fetchSpus()])
  rollKey.value += 1
  await nextTick()
  measureTable()
}

let firstActivation = true
onMounted(() => {
  void reloadAll()
  if (typeof ResizeObserver !== 'undefined' && tableHostRef.value) {
    resizeObserver = new ResizeObserver(() => measureTable())
    resizeObserver.observe(tableHostRef.value)
  } else {
    void nextTick(() => {
      measureTable()
      if (tableHostRef.value && typeof ResizeObserver !== 'undefined') {
        resizeObserver = new ResizeObserver(() => measureTable())
        resizeObserver.observe(tableHostRef.value)
      }
    })
  }
})
onActivated(() => {
  if (firstActivation) {
    firstActivation = false
    return
  }
  void reloadAll()
})
onBeforeUnmount(() => {
  resizeObserver?.disconnect()
})
</script>

<template>
  <div class="retail-page members-view-fill tab-content animate-up page-content-shell">
    <header class="retail-head">
      <div class="retail-title-row">
        <h1 class="retail-title">普通商品</h1>
        <span class="retail-scope">{{ currentScopeName }}</span>
        <el-tag
          v-if="currentCategory && !currentCategory.is_active"
          size="small"
          type="info"
          effect="plain"
        >已停用</el-tag>
        <el-tooltip
          v-if="currentCategory && currentCategory.delivery_pricing_mode === 'extra_rule'"
          :content="currentCategory.delivery_hint || '该分类另计配送费'"
          placement="bottom"
        >
          <el-tag size="small" type="warning" effect="plain">另配</el-tag>
        </el-tooltip>
        <span class="retail-count">
          <StatRollNumber :value="filteredSpus.length" :replay-key="rollKey" />
          <span>件</span>
        </span>
      </div>
      <div class="retail-head__tools">
        <el-input
          v-model="keyword"
          clearable
          class="retail-search"
          :placeholder="filterCatId == null ? '搜索商品名称' : '在当前分类中搜索'"
        />
        <el-radio-group v-model="shelfFilter" class="retail-shelf">
          <el-radio-button value="all">全部 {{ shelfStats.all }}</el-radio-button>
          <el-radio-button value="on">在售 {{ shelfStats.on }}</el-radio-button>
          <el-radio-button value="off">下架 {{ shelfStats.off }}</el-radio-button>
        </el-radio-group>
        <el-button type="primary" round @click="openSpuCreate">新建商品</el-button>
      </div>
    </header>

    <div class="retail-workbench">
      <aside class="retail-cats" v-loading="loadingCat">
        <div class="retail-cats__head">
          <span class="retail-cats__label">分类</span>
          <span class="retail-cats__total">{{ categories.length }}</span>
          <el-button link type="primary" @click="openCatCreate">新建</el-button>
        </div>
        <el-input
          v-model="catKeyword"
          clearable
          class="retail-cats__search"
          placeholder="搜索分类"
        />
        <div class="retail-cat-list">
          <div
            class="retail-cat-item"
            :class="{ 'is-active': isCatActive(null) }"
            role="button"
            tabindex="0"
            @click="selectCategory(null)"
            @keydown.enter.prevent="selectCategory(null)"
          >
            <span class="retail-cat-item__name">全部商品</span>
            <span class="retail-cat-item__count">{{ countByCategory.total }}</span>
          </div>

          <div
            v-for="c in visibleCategories"
            :key="c.id"
            class="retail-cat-item"
            :class="{ 'is-active': isCatActive(c.id), 'is-inactive': !c.is_active }"
            role="button"
            tabindex="0"
            @click="selectCategory(c.id)"
            @keydown.enter.prevent="selectCategory(c.id)"
          >
            <span class="retail-cat-item__name" :title="c.name">{{ c.name }}</span>
            <el-tag v-if="!c.is_active" size="small" type="info" effect="plain" class="retail-cat-item__tag">停</el-tag>
            <el-tooltip
              v-if="c.delivery_pricing_mode === 'extra_rule'"
              :content="c.delivery_hint || '另计配送费'"
              placement="right"
            >
              <el-tag size="small" type="warning" effect="plain" class="retail-cat-item__tag" @click.stop>配</el-tag>
            </el-tooltip>
            <span class="retail-cat-item__count">{{ countOf(c.id) }}</span>
            <el-dropdown trigger="click" @command="(cmd) => onCatCommand(cmd, c)">
              <el-button link type="primary" class="retail-cat-item__more" aria-label="分类操作" @click.stop>
                管理
              </el-button>
              <template #dropdown>
                <el-dropdown-menu>
                  <el-dropdown-item command="edit">编辑</el-dropdown-item>
                  <el-dropdown-item command="delete">删除</el-dropdown-item>
                </el-dropdown-menu>
              </template>
            </el-dropdown>
          </div>

          <p v-if="catKeyword.trim() && visibleCategories.length === 0" class="retail-cat-empty">没有这个分类</p>
          <p v-else-if="!loadingCat && categories.length === 0" class="retail-cat-empty">还没有分类</p>

          <div
            v-if="showUncategorized && !catKeyword.trim()"
            class="retail-cat-item"
            :class="{ 'is-active': filterCatId === UNCATEGORIZED }"
            role="button"
            tabindex="0"
            @click="selectCategory(UNCATEGORIZED)"
            @keydown.enter.prevent="selectCategory(UNCATEGORIZED)"
          >
            <span class="retail-cat-item__name">未分类</span>
            <span class="retail-cat-item__count">{{ countByCategory.none }}</span>
          </div>
        </div>
      </aside>

      <section class="table-container table-container--members-fill retail-goods">
        <div ref="tableHostRef" class="members-table-host" v-loading="loadingSpu">
          <el-table
            :data="filteredSpus"
            :height="tableHeight"
            border
            stripe
            :empty-text="emptyText"
            class="retail-table"
          >
            <el-table-column label="封面" width="88" align="center" class-name="retail-cover-col">
              <template #default="{ row }">
                <el-image
                  v-if="coversOf(row).length"
                  :src="coversOf(row)[0]"
                  :preview-src-list="coversOf(row)"
                  preview-teleported
                  fit="cover"
                  class="retail-thumb"
                />
                <div v-else class="retail-juice retail-juice--placeholder" :class="juiceBottleClass(row)" />
              </template>
            </el-table-column>
            <el-table-column label="商品名称" min-width="180" show-overflow-tooltip>
              <template #default="{ row }">
                <div class="retail-name">
                  <div class="retail-name__title">{{ row.title }}</div>
                  <div v-if="row.subtitle" class="retail-name__sub">{{ row.subtitle }}</div>
                </div>
              </template>
            </el-table-column>
            <el-table-column v-if="filterCatId == null" label="分类" width="108" show-overflow-tooltip>
              <template #default="{ row }">{{ categoryName(row.category_id) }}</template>
            </el-table-column>
            <el-table-column label="规格" width="72" align="center">
              <template #default="{ row }">{{ row.sku_count ?? 0 }}</template>
            </el-table-column>
            <el-table-column label="价格" width="132">
              <template #default="{ row }">
                <span class="retail-price">{{ priceRangeText(row) }}</span>
              </template>
            </el-table-column>
            <el-table-column label="上架" width="80" align="center">
              <template #default="{ row }">
                <el-switch :model-value="row.is_on_shelf" @change="toggleSpuShelf(row)" />
              </template>
            </el-table-column>
            <el-table-column prop="sort_order" label="排序" width="72" align="center" />
            <el-table-column label="操作" width="120" align="center" fixed="right">
              <template #default="{ row }">
                <el-button type="primary" link size="small" @click="openSpuEdit(row)">编辑</el-button>
                <el-button type="danger" link size="small" @click="removeSpu(row)">删除</el-button>
              </template>
            </el-table-column>
          </el-table>
        </div>
      </section>
    </div>

    <RetailSpuEditView
      v-model="spuDrawerOpen"
      :store-id="storeId"
      :spu-id="editingSpuId"
      :initial-category-id="createCategoryId"
      @saved="fetchSpus"
    />

    <el-dialog v-model="catDialog" :title="catDialogTitle" width="420px" destroy-on-close>
      <el-form label-width="80px">
        <el-form-item label="名称" required>
          <el-input v-model="catForm.name" maxlength="128" />
        </el-form-item>
        <el-form-item label="排序">
          <el-input-number v-model="catForm.sort_order" :min="0" controls-position="right" />
        </el-form-item>
        <el-form-item label="启用">
          <el-switch v-model="catForm.is_active" />
        </el-form-item>
        <el-form-item label="另计配送">
          <el-switch v-model="catForm.extra_delivery_enabled" />
          <span class="cat-form-hint">开启后按下方规则加收（单价不含该配送费）</span>
        </el-form-item>
        <template v-if="catForm.extra_delivery_enabled">
          <el-form-item label="未满件数">
            <el-input-number v-model="catForm.delivery_max_qty" :min="1" :max="100" controls-position="right" />
            <span class="cat-form-hint">件内收配送费，超出免收</span>
          </el-form-item>
          <el-form-item label="单位">
            <el-input v-model="catForm.delivery_qty_unit" maxlength="16" placeholder="盒" style="max-width:120px" />
          </el-form-item>
          <el-form-item label="配送费">
            <el-input-number
              v-model="catForm.delivery_fee_yuan"
              :min="0"
              :precision="2"
              :step="1"
              controls-position="right"
            />
            <span class="cat-form-hint">元 / 单（该分类）</span>
          </el-form-item>
        </template>
      </el-form>
      <template #footer>
        <el-button @click="catDialog = false">取消</el-button>
        <el-button type="primary" :loading="catSaving" @click="saveCategory">保存</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<style scoped>
.retail-page {
  gap: 12px;
  overflow: hidden;
  min-width: 0;
  padding-bottom: 0;
}

.retail-head {
  display: flex;
  flex-shrink: 0;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  min-width: 0;
}

.retail-title-row {
  display: flex;
  align-items: baseline;
  gap: 8px;
  min-width: 0;
  flex-shrink: 0;
}

.retail-title {
  margin: 0;
  font-size: 18px;
  font-weight: 700;
  line-height: 1.2;
  color: #1e293b;
  white-space: nowrap;
}

.retail-scope {
  font-size: 14px;
  font-weight: 600;
  color: var(--el-color-primary);
  white-space: nowrap;
}

.retail-count {
  display: inline-flex;
  align-items: baseline;
  gap: 2px;
  padding: 0.12rem 0.55rem 0.16rem;
  border-radius: 999px;
  background: var(--el-color-primary-light-9);
  color: var(--el-color-primary);
  font-size: 13px;
  font-weight: 800;
  white-space: nowrap;
}

.retail-count :deep(.stat-roll) {
  font-weight: 800;
  color: var(--el-color-primary);
}

.retail-head__tools {
  display: flex;
  align-items: center;
  justify-content: flex-end;
  gap: 10px;
  min-width: 0;
  flex: 1 1 auto;
  overflow-x: auto;
}

.retail-search {
  width: 220px;
  flex: 0 0 220px;
}

.retail-shelf {
  flex-shrink: 0;
}

.retail-head__tools :deep(.el-button),
.retail-head__tools :deep(.el-input__wrapper),
.retail-head__tools :deep(.el-radio-button__inner) {
  height: 32px;
}

.retail-head__tools :deep(.el-radio-button__inner) {
  display: inline-flex;
  align-items: center;
  padding-top: 0;
  padding-bottom: 0;
  line-height: 30px;
}

.retail-workbench {
  flex: 1 1 0%;
  min-height: 0;
  display: flex;
  align-items: stretch;
  gap: 12px;
}

.retail-cats {
  width: 248px;
  flex: 0 0 248px;
  display: flex;
  flex-direction: column;
  min-height: 0;
  padding: 10px 10px 8px;
  background: #fff;
  border: 1px solid #f1f5f9;
  border-radius: var(--okfood-surface-radius, 14px);
  box-sizing: border-box;
}

.retail-cats__head {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-shrink: 0;
  min-height: 28px;
}

.retail-cats__label {
  font-size: 14px;
  font-weight: 700;
  color: #1e293b;
}

.retail-cats__total {
  font-size: 12px;
  font-weight: 700;
  color: #94a3b8;
  font-variant-numeric: tabular-nums;
}

.retail-cats__head .el-button {
  margin-left: auto;
}

.retail-cats__search {
  flex-shrink: 0;
  margin: 8px 0;
}

.retail-cat-list {
  flex: 1 1 0%;
  min-height: 0;
  overflow: auto;
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.retail-cat-item {
  display: flex;
  align-items: center;
  gap: 4px;
  min-height: 34px;
  padding: 4px 6px 4px 8px;
  border-radius: 8px;
  cursor: pointer;
  color: #334155;
}

.retail-cat-item:hover {
  background: #f8fafc;
}

.retail-cat-item.is-active {
  background: var(--el-color-primary-light-9);
  color: var(--el-color-primary);
}

.retail-cat-item.is-inactive .retail-cat-item__name {
  color: #94a3b8;
}

.retail-cat-item__name {
  flex: 1 1 auto;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: 13px;
  font-weight: 600;
}

.retail-cat-item__tag {
  flex-shrink: 0;
}

.retail-cat-item__count {
  flex-shrink: 0;
  min-width: 1.25rem;
  text-align: right;
  font-size: 12px;
  font-weight: 700;
  color: #94a3b8;
  font-variant-numeric: tabular-nums;
}

.retail-cat-item.is-active .retail-cat-item__count {
  color: var(--el-color-primary);
}

.retail-cat-item__more {
  flex-shrink: 0;
  padding: 0 2px;
  font-weight: 600;
}

.retail-cat-empty {
  margin: 8px 4px;
  font-size: 12px;
  color: #94a3b8;
}

.retail-goods {
  background: #fff;
}

.retail-goods.table-container--members-fill > .members-table-host::after {
  content: none;
}

.retail-thumb,
.retail-juice--placeholder {
  width: 56px;
  height: 56px;
  border-radius: 8px;
  display: block;
  margin: 0 auto;
}

.retail-goods :deep(.retail-cover-col .cell) {
  line-height: 0;
  overflow: visible;
}

.retail-juice--orange {
  background: linear-gradient(145deg, #fdba74, #ea580c);
}
.retail-juice--green {
  background: linear-gradient(145deg, #86efac, #16a34a);
}
.retail-juice--pink {
  background: linear-gradient(145deg, #f9a8d4, #db2777);
}

.retail-name__title {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-weight: 600;
  color: #1e293b;
  line-height: 1.35;
}

.retail-name__sub {
  margin-top: 2px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: 12px;
  font-weight: 500;
  color: #94a3b8;
  line-height: 1.35;
}

.retail-price {
  white-space: nowrap;
  font-variant-numeric: tabular-nums;
  font-weight: 600;
  color: #1e293b;
}

.retail-page :deep(.el-table__header th.el-table__cell:hover) {
  background-color: var(--okfood-el-table-header-bg) !important;
  color: var(--okfood-el-table-header-text) !important;
}

.cat-form-hint {
  display: block;
  margin-top: 6px;
  font-size: 12px;
  color: #64748b;
  line-height: 1.4;
}

@media (max-width: 960px) {
  .retail-head {
    flex-wrap: wrap;
  }
  .retail-head__tools {
    width: 100%;
    justify-content: flex-start;
  }
  .retail-workbench {
    flex-direction: column;
  }
  .retail-cats {
    width: 100%;
    flex: 0 0 auto;
    max-height: 220px;
  }
}
</style>
