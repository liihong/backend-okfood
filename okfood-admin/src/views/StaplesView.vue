<script setup>
defineOptions({ name: 'StaplesView' })
import { computed, onMounted, reactive, ref } from 'vue'
import { ElMessageBox } from 'element-plus'
import { Search } from 'lucide-vue-next'
import AdminTable from '../components/AdminTable.vue'
import OkfoodAdminDialogShell from '../components/OkfoodAdminDialogShell.vue'
import { adminAccessToken, apiJson, handleAdminLogout } from '../admin/core.js'
import { showToast } from '../composables/useToast.js'

const rows = ref([])
const loading = ref(false)
const saving = ref(false)
const searchQuery = ref('')
const editorOpen = ref(false)
const editing = ref(false)

const form = reactive({
  id: null,
  name: '',
  is_enabled: true,
})

const filteredRows = computed(() => {
  const q = searchQuery.value.trim().toLowerCase()
  if (!q) return rows.value
  return rows.value.filter((item) => String(item.name || '').toLowerCase().includes(q))
})

async function fetchStaples() {
  if (!adminAccessToken.value) return
  loading.value = true
  try {
    const data = await apiJson('/api/admin/staples', {}, { auth: true })
    rows.value = Array.isArray(data) ? data : []
  } catch (error) {
    const status = error && typeof error.status === 'number' ? error.status : 0
    if (status === 401) {
      alert('登录已过期，请重新登录')
      handleAdminLogout()
      return
    }
    showToast(error instanceof Error ? error.message : '加载主食失败', 'error')
    rows.value = []
  } finally {
    loading.value = false
  }
}

function openCreate() {
  editing.value = false
  form.id = null
  form.name = ''
  form.is_enabled = true
  editorOpen.value = true
}

function openEdit(row) {
  editing.value = true
  form.id = row.id
  form.name = row.name || ''
  form.is_enabled = row.is_enabled !== false
  editorOpen.value = true
}

async function saveStaple() {
  const name = form.name.trim()
  if (!name) {
    showToast('请填写主食名称', 'error')
    return
  }
  if (!adminAccessToken.value) {
    showToast('请先登录', 'error')
    return
  }
  const body = { name, is_enabled: Boolean(form.is_enabled) }
  if (editing.value && form.id != null) body.id = form.id
  saving.value = true
  try {
    await apiJson('/api/admin/staple', { method: 'POST', body: JSON.stringify(body) }, { auth: true })
    showToast(editing.value ? '主食已更新' : '主食已创建', 'success')
    editorOpen.value = false
    await fetchStaples()
  } catch (error) {
    showToast(error instanceof Error ? error.message : '保存失败', 'error')
  } finally {
    saving.value = false
  }
}

async function deleteStaple(row) {
  if (!row?.id) return
  try {
    await ElMessageBox.confirm(
      `确定删除「${row.name}」？仍被本周菜单选用的主食不能删除。`,
      '删除确认',
      { type: 'warning', confirmButtonText: '删除', cancelButtonText: '取消' },
    )
  } catch {
    return
  }
  if (!adminAccessToken.value) {
    showToast('请先登录', 'error')
    return
  }
  try {
    await apiJson('/api/admin/staple/' + row.id, { method: 'DELETE' }, { auth: true })
    showToast('已删除', 'success')
    await fetchStaples()
  } catch (error) {
    const status = error && typeof error.status === 'number' ? error.status : 0
    if (status === 401) {
      alert('登录已过期，请重新登录')
      handleAdminLogout()
      return
    }
    showToast(error instanceof Error ? error.message : '删除失败', 'error')
  }
}

onMounted(() => {
  void fetchStaples()
})
</script>

<template>
  <section class="mkt-page tab-content animate-up staples-page">
    <header class="mkt-page-head">
      <div class="mkt-page-head__copy">
        <p class="mkt-kicker">菜单管理</p>
        <h1 class="mkt-title">主食管理</h1>
        <p class="mkt-intro">米饭、杂粮饭、面这类主食在这里维护。本周菜单每天的午晚餐从这份列表里选。</p>
      </div>
      <div class="staples-toolbar">
        <el-input v-model="searchQuery" clearable placeholder="按主食名称筛选…" class="staples-search">
          <template #prefix>
            <Search :size="16" stroke-width="2.25" aria-hidden="true" />
          </template>
        </el-input>
        <p class="staples-count">
          共 <strong>{{ filteredRows.length }}</strong> 款
        </p>
        <el-button type="primary" round @click="openCreate">新建主食</el-button>
      </div>
    </header>

    <AdminTable :data="filteredRows" :loading="loading" empty-text="还没有主食" size="small">
      <el-table-column prop="name" label="主食" min-width="180" />
      <el-table-column label="状态" width="100">
        <template #default="{ row }">
          {{ row.is_enabled !== false ? '启用' : '停用' }}
        </template>
      </el-table-column>
      <el-table-column label="操作" width="160" align="right">
        <template #default="{ row }">
          <el-button link type="primary" @click="openEdit(row)">编辑</el-button>
          <el-button link type="danger" @click="deleteStaple(row)">删除</el-button>
        </template>
      </el-table-column>
    </AdminTable>

    <OkfoodAdminDialogShell
      v-model:open="editorOpen"
      :title="editing ? '编辑主食' : '新建主食'"
      subtitle="选进某一天的午餐或晚餐后，会员看到的是这道菜配的主食。"
      size="md"
      fit-content
      :close-disabled="saving"
      :close-on-backdrop="!saving"
    >
      <div class="staples-form">
        <label class="staples-form__label" for="staple-name">名称</label>
        <el-input id="staple-name" v-model="form.name" placeholder="如：杂粮饭" clearable maxlength="200" />
        <div class="staples-form__switch">
          <span>状态</span>
          <el-switch v-model="form.is_enabled" />
          <span>{{ form.is_enabled ? '启用' : '停用' }}</span>
        </div>
      </div>
      <template #footer>
        <el-button round :disabled="saving" @click="editorOpen = false">取消</el-button>
        <el-button type="primary" round :loading="saving" @click="saveStaple">保存</el-button>
      </template>
    </OkfoodAdminDialogShell>
  </section>
</template>

<style scoped>
.staples-page > .mkt-page-head {
  align-items: center;
}
.staples-toolbar {
  display: flex;
  align-items: center;
  justify-content: flex-end;
  gap: 12px;
  flex: 1;
  min-width: 0;
}
.staples-search {
  width: 240px;
  max-width: 100%;
}
.staples-count {
  margin: 0;
  font-size: 13px;
  font-weight: 650;
  color: #5c6670;
  white-space: nowrap;
}
.staples-count strong {
  font-size: 1.25rem;
  font-weight: 800;
  color: var(--el-color-primary);
}
.staples-form {
  display: flex;
  flex-direction: column;
  gap: 10px;
}
.staples-form__label {
  font-size: 13px;
  font-weight: 700;
  color: #334155;
}
.staples-form__switch {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 13px;
  font-weight: 650;
  color: #334155;
}
</style>
