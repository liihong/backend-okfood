import { ref, computed } from 'vue'

/**
 * 登录表单预填：仅本地 .env 可选配置，勿把真实密码提交到仓库。
 */
export const LOGIN_PRESET_USER = String(import.meta.env.VITE_ADMIN_LOGIN_PRESET_USER ?? '').trim()
export const LOGIN_PRESET_PASSWORD = String(
  import.meta.env.VITE_ADMIN_LOGIN_PRESET_PASSWORD ?? '',
).trim()
export const ADMIN_TOKEN_KEY = 'okfood_admin_access_token'
export const ADMIN_KIND_KEY = 'okfood_admin_kind'
/** 管理端登录展示名称（与 JWT sub 登录账号区分） */
export const ADMIN_DISPLAY_NAME_KEY = 'okfood_admin_display_name'
/** 管理端当前操作门店（多店时须与后端 store_id 一致） */
export const ADMIN_STORE_ID_KEY = 'okfood_admin_store_id'
const ENV_API_BASE = String(import.meta.env.VITE_API_BASE_URL || '').trim()
export const API_BASE = ENV_API_BASE.replace(/\/$/, '')

export const adminAccessToken = ref('')
export const rememberLogin = ref(false)
/** 管理端当前门店 id，默认 1；可通过 VITE_ADMIN_DEFAULT_STORE_ID 覆盖 */
const ENV_DEFAULT_STORE_ID = Number(import.meta.env.VITE_ADMIN_DEFAULT_STORE_ID) || 1
export const adminStoreId = ref(ENV_DEFAULT_STORE_ID)
/** `full` | `delivery` | `support` | `system`，与登录 JWT / 接口 admin_kind 一致 */
export const adminKind = ref('full')
/** 租户订阅状态（店主/配送/客服续费提醒） */
export const adminTenantSubscription = ref(null)
/** 侧栏门店品牌（名称、Logo；未配置时前端回落默认 OK饭） */
export const adminStoreBranding = ref(null)
/** 默认侧栏品牌文案 */
export const DEFAULT_SIDEBAR_STORE_NAME = 'OK饭'
/** 登录后展示名称（优先于 JWT 登录账号显示） */
export const adminDisplayName = ref('')
/** 会员列表：会员档案页写入，营业概览预览读取 */
export const memberList = ref([])

export const isLoggedIn = computed(() => Boolean(String(adminAccessToken.value || '').trim()))

/** @type {import('vue-router').Router | null} */
let adminRouter = null

/** @param {import('vue-router').Router} r */
export function registerAdminRouter(r) {
  adminRouter = r
}

/**
 * 解析管理端 JWT payload（仅客户端展示用，勿用于安全决策）。
 * @param {string | undefined | null} token
 * @returns {object | null} 含 role、sub；失败为 null
 */
function peekJwtPayload(token) {
  const t = String(token || '').trim()
  if (!t) return null
  try {
    const seg = t.split('.')[1]
    if (!seg) return null
    const b64 = seg.replace(/-/g, '+').replace(/_/g, '/')
    const padLen = (4 - (b64.length % 4)) % 4
    const padded = b64 + '='.repeat(padLen)
    const json = JSON.parse(atob(padded))
    const role = typeof json.role === 'string' ? json.role : null
    const subRaw = typeof json.sub === 'string' ? json.sub.trim() : ''
    return { role, sub: subRaw }
  } catch {
    return null
  }
}

/** @param {string | undefined | null} token */
function peekJwtRole(token) {
  const p = peekJwtPayload(token)
  return p && p.role != null ? p.role : null
}

/**
 * 管理端 JWT 的 subject（与后端 issue_admin_token 的 username 一致），用于顶栏展示登录名。
 * @param {string | undefined | null} token
 * @returns {string}
 */
export function peekAdminJwtUsername(token) {
  const p = peekJwtPayload(token)
  const s = (p && p.sub ? String(p.sub) : '').trim()
  return s
}

function persistAdminKind(kind) {
  const k =
    kind === 'delivery'
      ? 'delivery'
      : kind === 'support'
        ? 'support'
        : kind === 'system'
          ? 'system'
          : 'full'
  adminKind.value = k
  try {
    if (rememberLogin.value) {
      localStorage.setItem(ADMIN_KIND_KEY, k)
      sessionStorage.removeItem(ADMIN_KIND_KEY)
    } else {
      sessionStorage.setItem(ADMIN_KIND_KEY, k)
      localStorage.removeItem(ADMIN_KIND_KEY)
    }
  } catch {
    /* ignore */
  }
}

/** 根据当前 token（及可选的登录响应）刷新 adminKind：JWT role 优先，解析失败时用登录接口 admin_kind。 */
function applyAdminKindFromCurrentToken(loginPayload = null) {
  const t = String(adminAccessToken.value || '').trim()
  if (!t) {
    adminKind.value = 'full'
    return
  }
  const role = peekJwtRole(t)
  let kind = 'full'
  if (role === 'admin_delivery') kind = 'delivery'
  else if (role === 'admin_support') kind = 'support'
  else if (role === 'admin_system') kind = 'system'
  else if (role === 'admin') kind = 'full'
  else {
    const raw = loginPayload && loginPayload.admin_kind
    if (raw === 'delivery' || raw === 'support' || raw === 'system' || raw === 'full')
      kind =
        raw === 'delivery'
          ? 'delivery'
          : raw === 'support'
            ? 'support'
            : raw === 'system'
              ? 'system'
              : 'full'
  }
  persistAdminKind(kind)
}

function persistAdminDisplayName(name) {
  const n = String(name || '').trim()
  adminDisplayName.value = n
  try {
    if (rememberLogin.value) {
      if (n) localStorage.setItem(ADMIN_DISPLAY_NAME_KEY, n)
      else localStorage.removeItem(ADMIN_DISPLAY_NAME_KEY)
      sessionStorage.removeItem(ADMIN_DISPLAY_NAME_KEY)
    } else {
      if (n) sessionStorage.setItem(ADMIN_DISPLAY_NAME_KEY, n)
      else sessionStorage.removeItem(ADMIN_DISPLAY_NAME_KEY)
      localStorage.removeItem(ADMIN_DISPLAY_NAME_KEY)
    }
  } catch {
    /* ignore */
  }
}

/** 登录成功后须先 setAdminToken，再调用本函数传入登录返回的 data。 */
export function syncAdminKindFromLoginPayload(data) {
  applyAdminKindFromCurrentToken(data && typeof data === 'object' ? data : null)
  syncAdminTenantSubscriptionFromPayload(data)
  const branding = data && typeof data === 'object' ? data.store_branding : null
  if (branding && typeof branding === 'object') {
    syncAdminStoreBrandingFromPayload(branding)
  }
  const raw = data && typeof data === 'object' ? data.display_name : null
  persistAdminDisplayName(typeof raw === 'string' ? raw : '')
}

/** 登录响应是否已带回租户订阅（布局可跳过立即拉取） */
export function hasAdminTenantSubscriptionHydrated() {
  return adminTenantSubscription.value != null
}

/** 登录响应是否已带回侧栏品牌（布局可跳过立即拉取） */
export function hasAdminStoreBrandingHydrated() {
  return adminStoreBranding.value != null
}

/** 从登录或订阅接口同步租户续费状态 */
export function syncAdminTenantSubscriptionFromPayload(data) {
  const raw = data && typeof data === 'object' ? data.tenant_subscription : null
  if (!raw || typeof raw !== 'object') {
    adminTenantSubscription.value = null
    return
  }
  adminTenantSubscription.value = {
    expires_at: raw.expires_at != null ? String(raw.expires_at) : null,
    days_until_expiry:
      raw.days_until_expiry == null || Number.isNaN(Number(raw.days_until_expiry))
        ? null
        : Number(raw.days_until_expiry),
    status: typeof raw.status === 'string' ? raw.status : 'unset',
    remind_days: Number(raw.remind_days) > 0 ? Number(raw.remind_days) : 30,
  }
}

/** 拉取当前租户订阅状态（续费提醒横幅） */
export async function fetchAdminTenantSubscription() {
  if (!String(adminAccessToken.value || '').trim()) {
    adminTenantSubscription.value = null
    return null
  }
  if (adminKind.value === 'system') {
    adminTenantSubscription.value = null
    return null
  }
  try {
    const data = await apiJson('/api/admin/tenant-subscription', {}, { auth: true })
    syncAdminTenantSubscriptionFromPayload({ tenant_subscription: data })
    return adminTenantSubscription.value
  } catch {
    return adminTenantSubscription.value
  }
}

/** 从门店配置或品牌接口同步侧栏展示 */
export function syncAdminStoreBrandingFromPayload(data) {
  const raw = data && typeof data === 'object' ? data : null
  if (!raw) {
    adminStoreBranding.value = null
    return
  }
  const nameRaw = raw.store_name != null ? String(raw.store_name).trim() : ''
  const logoRaw = raw.store_logo_url != null ? String(raw.store_logo_url).trim() : ''
  const tidNum = Number(raw.tenant_id)
  const tenantId = Number.isFinite(tidNum) && tidNum > 0 ? tidNum : null
  if (!nameRaw && !logoRaw && tenantId == null) {
    adminStoreBranding.value = null
    return
  }
  adminStoreBranding.value = {
    store_name: nameRaw || null,
    store_logo_url: logoRaw || null,
    tenant_id: tenantId,
  }
}

/** 拉取当前门店侧栏品牌（店主/配送/客服登录后） */
export async function fetchAdminStoreBranding() {
  if (!String(adminAccessToken.value || '').trim()) {
    adminStoreBranding.value = null
    return null
  }
  if (adminKind.value === 'system') {
    adminStoreBranding.value = null
    return null
  }
  try {
    const data = await apiJson('/api/admin/store-branding', {}, { auth: true })
    syncAdminStoreBrandingFromPayload(data)
    return adminStoreBranding.value
  } catch {
    return adminStoreBranding.value
  }
}

export function hydrateTokenFromStorage() {
  try {
    const fromLocal = localStorage.getItem(ADMIN_TOKEN_KEY)
    const fromSess = sessionStorage.getItem(ADMIN_TOKEN_KEY)
    adminAccessToken.value = (fromLocal || fromSess || '').trim()
    rememberLogin.value = Boolean(fromLocal)
    applyAdminKindFromCurrentToken()
    adminDisplayName.value = (
      localStorage.getItem(ADMIN_DISPLAY_NAME_KEY) ||
      sessionStorage.getItem(ADMIN_DISPLAY_NAME_KEY) ||
      ''
    ).trim()
    hydrateAdminStoreFromStorage()
  } catch {
    /* ignore */
  }
}

/** 从本地存储恢复管理端门店 id */
export function hydrateAdminStoreFromStorage() {
  try {
    const raw =
      localStorage.getItem(ADMIN_STORE_ID_KEY) ||
      sessionStorage.getItem(ADMIN_STORE_ID_KEY)
    const n = Number(raw)
    if (Number.isFinite(n) && n >= 1) adminStoreId.value = Math.floor(n)
  } catch {
    /* ignore */
  }
}

/** 切换管理端操作门店（写入与 token 相同的持久化策略） */
export function setAdminStoreId(storeId) {
  const sid = Math.max(1, Math.floor(Number(storeId) || ENV_DEFAULT_STORE_ID))
  adminStoreId.value = sid
  try {
    if (rememberLogin.value) {
      localStorage.setItem(ADMIN_STORE_ID_KEY, String(sid))
      sessionStorage.removeItem(ADMIN_STORE_ID_KEY)
    } else {
      sessionStorage.setItem(ADMIN_STORE_ID_KEY, String(sid))
      localStorage.removeItem(ADMIN_STORE_ID_KEY)
    }
  } catch {
    /* ignore */
  }
}

/** 管理端 API：未显式带 store_id 时自动追加当前门店 */
function appendAdminStoreIdQuery(path) {
  const p = String(path || '')
  if (!p.startsWith('/api/admin')) return p
  if (/[?&]store_id=/.test(p)) return p
  const sid = Math.max(1, Math.floor(Number(adminStoreId.value) || ENV_DEFAULT_STORE_ID))
  const sep = p.includes('?') ? '&' : '?'
  return `${p}${sep}store_id=${sid}`
}

export function setAdminToken(token) {
  adminAccessToken.value = String(token || '').trim()
  try {
    if (rememberLogin.value) {
      localStorage.setItem(ADMIN_TOKEN_KEY, adminAccessToken.value)
      sessionStorage.removeItem(ADMIN_TOKEN_KEY)
    } else {
      sessionStorage.setItem(ADMIN_TOKEN_KEY, adminAccessToken.value)
      localStorage.removeItem(ADMIN_TOKEN_KEY)
    }
  } catch {
    /* ignore */
  }
  applyAdminKindFromCurrentToken()
}

export function clearAdminToken() {
  adminAccessToken.value = ''
  adminKind.value = 'full'
  adminTenantSubscription.value = null
  adminStoreBranding.value = null
  adminDisplayName.value = ''
  try {
    sessionStorage.removeItem(ADMIN_TOKEN_KEY)
    localStorage.removeItem(ADMIN_TOKEN_KEY)
    sessionStorage.removeItem(ADMIN_KIND_KEY)
    localStorage.removeItem(ADMIN_KIND_KEY)
    sessionStorage.removeItem(ADMIN_DISPLAY_NAME_KEY)
    localStorage.removeItem(ADMIN_DISPLAY_NAME_KEY)
  } catch {
    /* ignore */
  }
}

/**
 * 401 时清空登录并跳转登录页。
 * @param {unknown} [err] 传入 apiJson 抛出的 Error（含 status）时，仅 status===401 才登出并返回 true。
 * @returns {boolean} 是否已处理为登出
 */
export function handleAdminLogout(err) {
  if (err != null) {
    const status =
      err && typeof err === 'object' && 'status' in err ? Number(err.status) : 0
    if (status !== 401) return false
  }
  memberList.value = []
  clearAdminToken()
  adminRouter?.push({ name: 'login' })
  return true
}

/** 后端统一响应 { code, data, msg }；成功码见 isApiSuccessCode */
export function isApiEnvelope(x) {
  return (
    x &&
    typeof x === 'object' &&
    typeof x.code === 'number' &&
    'data' in x &&
    typeof x.msg === 'string'
  )
}

/** 0 与200 均视为成功（文档/网关常见0；本仓库后端为 200） */
export function isApiSuccessCode(code) {
  return code === 0 || code === 200
}

/** 与后端 settings.MAX_UPLOAD_BYTES 一致（5MB） */
export const MAX_UPLOAD_MB = 5

export function errorMessageFromBody(data, fallback) {
  if (data && isApiEnvelope(data) && typeof data.msg === 'string' && data.msg) {
    return data.msg
  }
  const d = data && data.detail
  if (typeof d === 'string') return d
  if (Array.isArray(d)) {
    return d
      .map((x) => {
        if (typeof x === 'string') return x
        if (x && typeof x.msg === 'string') return x.msg
        return JSON.stringify(x)
      })
      .join('；')
  }
  return fallback
}

/** HTTP 状态码与代理英文文案 → 中文友好提示（如上传 413） */
export function humanizeHttpErrorMessage(status, data, fallback) {
  const uploadTooLargeMsg = `图片过大，请压缩后重试（单张不超过 ${MAX_UPLOAD_MB}MB）`
  if (status === 413) return uploadTooLargeMsg

  const msg = errorMessageFromBody(data, fallback)
  if (/content too large|request entity too large|payload too large/i.test(msg)) {
    return uploadTooLargeMsg
  }
  return msg
}

export async function apiJson(path, init = {}, { auth = false } = {}) {
  const reqPath = auth ? appendAdminStoreIdQuery(path) : path
  const url = `${API_BASE}${reqPath}`
  const headers = {
    'Content-Type': 'application/json',
    ...(init.headers || {}),
  }
  if (auth && adminAccessToken.value) {
    headers.Authorization = `Bearer ${adminAccessToken.value}`
  }
  const method = String(init.method || 'GET').toUpperCase()
  const res = await fetch(url, {
    cache: method === 'GET' ? 'no-store' : 'default',
    ...init,
    headers,
  })
  const text = await res.text()
  let data = null
  try {
    data = text ? JSON.parse(text) : null
  } catch {
    /* 非 JSON */
  }
  if (!res.ok) {
    const msg = humanizeHttpErrorMessage(res.status, data, `请求失败 (${res.status})`)
    const err = new Error(msg)
    err.status = res.status
    throw err
  }
  if (isApiEnvelope(data)) {
    if (!isApiSuccessCode(data.code)) {
      const err = new Error(data.msg || '请求失败')
      err.status = res.status
      throw err
    }
    return data.data
  }
  return data
}

/**
 * 二进制响应（如 xlsx）：成功返回 Blob。失败时抛出带 status 的 Error（与 apiJson 一致；401 由调用方 handleAdminLogout）。
 * @returns {Promise<{ blob: Blob, status: number }>}
 */
export async function apiBlob(path, init = {}, { auth = false } = {}) {
  const reqPath = auth ? appendAdminStoreIdQuery(path) : path
  const url = `${API_BASE}${reqPath}`
  const headers = {
    ...(init.headers || {}),
  }
  if (auth && adminAccessToken.value) {
    headers.Authorization = `Bearer ${adminAccessToken.value}`
  }
  const method = String(init.method || 'GET').toUpperCase()
  const res = await fetch(url, {
    cache: method === 'GET' ? 'no-store' : 'default',
    ...init,
    headers,
  })
  const blob = await res.blob()
  if (!res.ok) {
    const status = res.status
    let text = ''
    try {
      text = await blob.text()
    } catch {
      text = ''
    }
    let data = null
    try {
      data = text ? JSON.parse(text) : null
    } catch {
      /* ignore */
    }
    const msg = humanizeHttpErrorMessage(status, data, `请求失败 (${status})`)
    const err = new Error(msg)
    err.status = status
    throw err
  }
  return { blob, status: res.status }
}

/** multipart 上传（不要设置 Content-Type，由浏览器带 boundary） */
export async function apiForm(path, formData, { auth = false } = {}) {
  const reqPath = auth ? appendAdminStoreIdQuery(path) : path
  const url = `${API_BASE}${reqPath}`
  const headers = {}
  if (auth && adminAccessToken.value) {
    headers.Authorization = `Bearer ${adminAccessToken.value}`
  }
  const res = await fetch(url, { method: 'POST', body: formData, headers })
  const text = await res.text()
  let data = null
  try {
    data = text ? JSON.parse(text) : null
  } catch {
    /* 非 JSON */
  }
  if (!res.ok) {
    const msg = humanizeHttpErrorMessage(res.status, data, `请求失败 (${res.status})`)
    const err = new Error(msg)
    err.status = res.status
    throw err
  }
  if (isApiEnvelope(data)) {
    if (!isApiSuccessCode(data.code)) {
      const err = new Error(data.msg || '请求失败')
      err.status = res.status
      throw err
    }
    return data.data
  }
  return data
}

/** 菜品图展示：相对路径 /static/... 需拼 API 根地址 */
export function dishImageDisplayUrl(u) {
  const s = (u || '').trim()
  if (!s) return ''
  if (/^https?:\/\//i.test(s) || s.startsWith('data:')) return s
  if (s.startsWith('/')) return `${API_BASE}${s}`
  return s
}

/** 已带管理员 Token 的 API 请求（供子组件使用） */
export function adminApiAuthenticated(path, init = {}) {
  return apiJson(path, init, { auth: true })
}

/** 月卡 / 周卡周期默认总次数；次卡为单次 +1（与充值选项一致） */
export function planDefaultTotal(planType) {
  if (planType === '月卡') return 24
  if (planType === '周卡') return 6
  if (planType === '次卡') return 1
  return null
}

/** 餐段资格 → 午餐 / 晚餐 / 全餐 */
export function mealScopeLabelFromPeriods(periods) {
  const set = new Set(Array.isArray(periods) ? periods.map((x) => String(x || '').trim().toLowerCase()) : [])
  const hasLunch = set.has('lunch')
  const hasDinner = set.has('dinner')
  if (hasLunch && hasDinner) return '全餐'
  if (hasDinner) return '晚餐'
  if (hasLunch) return '午餐'
  return '午餐'
}

/**
 * 卡包入账次数按餐段拆开：meals_grant 会原样写入每个勾选餐段，不是午晚合计。
 * 例：午餐+24次、晚餐+24次、午餐+48次 晚餐+48次
 * @param {{ meals_grant?: unknown, meal_periods?: unknown } | null | undefined} tpl
 * @returns {{ period: 'lunch' | 'dinner', label: string, text: string }[]}
 */
export function mealsGrantCreditParts(tpl) {
  const n = Number(tpl?.meals_grant)
  const txt = Number.isFinite(n) && n > 0 ? String(Math.trunc(n)) : '—'
  const ps = Array.isArray(tpl?.meal_periods) ? tpl.meal_periods : []
  const hasLunch = ps.includes('lunch')
  const hasDinner = ps.includes('dinner')
  /** @type {{ period: 'lunch' | 'dinner', label: string, text: string }[]} */
  const parts = []
  if (hasLunch) parts.push({ period: 'lunch', label: '午餐', text: `午餐+${txt}次` })
  if (hasDinner) parts.push({ period: 'dinner', label: '晚餐', text: `晚餐+${txt}次` })
  if (!parts.length) parts.push({ period: 'lunch', label: '午餐', text: `午餐+${txt}次` })
  return parts
}

/**
 * 入账次数展示文案（与开卡入账逻辑一致：每个勾选餐段各加 meals_grant）
 * @param {{ meals_grant?: unknown, meal_periods?: unknown } | null | undefined} tpl
 * @param {string} [joiner]
 */
export function mealsGrantCreditLabel(tpl, joiner = '  ') {
  return mealsGrantCreditParts(tpl)
    .map((p) => p.text)
    .join(joiner)
}

/** 管理端方案 A：「周卡 · 全餐」 */
export function formatPlanTypeDisplay(planType, periods) {
  const pt = String(planType || '次卡').trim() || '次卡'
  return `${pt} · ${mealScopeLabelFromPeriods(periods)}`
}

/**
 * 租户卡包套餐展示：优先种类 + 餐段（与会员编辑下拉、档案库套餐筛选一致）
 * @param {Record<string, unknown> | null | undefined} tpl
 */
export function membershipTemplatePlanLabel(tpl) {
  const kind = String(tpl?.kind_label || '').trim() || String(tpl?.name || '').trim() || '会员卡'
  if (kind.includes('·') || kind.includes('午餐') || kind.includes('晚餐') || kind.includes('全餐')) {
    return kind
  }
  return `${kind} · ${mealScopeLabelFromPeriods(tpl?.meal_periods)}`
}

/** API 日期字段规范为 YYYY-MM-DD */
function adminUserYmd(v) {
  if (v == null || v === '') return ''
  const s = String(v).trim()
  return s.length >= 10 ? s.slice(0, 10) : s
}

function ymdParts(ymd) {
  const s = adminUserYmd(ymd)
  if (s.length < 10) return null
  const y = Number(s.slice(0, 4))
  const m = Number(s.slice(5, 7))
  const d = Number(s.slice(8, 10))
  if (!Number.isFinite(y) || !Number.isFinite(m) || !Number.isFinite(d)) return null
  return { y, m, d }
}

/**
 * 请假列表两行文案：第一行年份，第二行月日。
 * 同年只写一个年份；跨年写成「2026年~2027年」。
 */
function formatLeaveDisplayParts(rangeStart, rangeEnd) {
  const rs = adminUserYmd(rangeStart)
  const re = adminUserYmd(rangeEnd)
  const a = ymdParts(rs)
  const b = re && re !== rs ? ymdParts(re) : null
  if (!a || (re && re !== rs && !b)) {
    const raw = [rs, re && re !== rs ? re : ''].filter(Boolean).join('~')
    return { leave_year: '', leave_date: raw, leave_detail: raw }
  }
  const startMd = `${a.m}月${a.d}号`
  if (!b) {
    return {
      leave_year: `${a.y}年`,
      leave_date: startMd,
      leave_detail: `${a.y}年${startMd}`,
    }
  }
  const endMd = `${b.m}月${b.d}号`
  if (a.y === b.y) {
    return {
      leave_year: `${a.y}年`,
      leave_date: `${startMd}~${endMd}`,
      leave_detail: `${a.y}年${startMd}~${endMd}`,
    }
  }
  return {
    leave_year: `${a.y}年~${b.y}年`,
    leave_date: `${startMd}~${endMd}`,
    leave_detail: `${a.y}年${startMd}~${b.y}年${endMd}`,
  }
}

function emptyLeaveListFields() {
  return {
    leave_kind: '',
    leave_badge: '',
    leave_year: '',
    leave_date: '',
    leave_detail: '',
  }
}

/**
 * 一组请假字段格式化成列表「请假时间」。
 * 区间优先于「仅明日」。年份与月日拆开，避免窄列把「2026年1月…」截断。
 */
function formatLeaveListFields(rangeStart, rangeEnd, isLeavedTomorrow, tomorrowTarget) {
  const rs = adminUserYmd(rangeStart)
  const re = adminUserYmd(rangeEnd)
  if (rs && re) {
    const parts = formatLeaveDisplayParts(rs, re)
    return {
      leave_kind: rs === re ? 'range_single' : 'range_multi',
      leave_badge: '',
      ...parts,
    }
  }
  if (isLeavedTomorrow === true) {
    const td = adminUserYmd(tomorrowTarget)
    if (!td) {
      return {
        leave_kind: 'tomorrow',
        leave_badge: '',
        leave_year: '',
        leave_date: '',
        leave_detail: '目标日未绑定',
      }
    }
    return {
      leave_kind: 'tomorrow',
      leave_badge: '',
      ...formatLeaveDisplayParts(td, td),
    }
  }
  return emptyLeaveListFields()
}

/**
 * 列表「请假时间」。
 * 午餐主档有请假时保持原展示；主档没有时才回退晚餐池。
 * 纯晚餐会员的请假只写在 dinner_*，否则这一列会是空的。不改状态标签的优先级。
 */
function buildLeaveListFields(raw) {
  const lunch = formatLeaveListFields(
    raw.leave_range_start,
    raw.leave_range_end,
    raw.is_leaved_tomorrow,
    raw.tomorrow_leave_target_date,
  )
  if (lunch.leave_kind) return lunch
  return formatLeaveListFields(
    raw.dinner_leave_range_start,
    raw.dinner_leave_range_end,
    raw.dinner_is_leaved_tomorrow,
    raw.dinner_tomorrow_leave_target_date,
  )
}

/** 周/月卡次数用尽：午晚余次都为 0，且曾有起送日或累计总次数（与后台 inactive_only 口径一致） */
export function memberCardExpired(raw, balance = null) {
  if (!raw || typeof raw !== 'object') return false
  const bal = balance != null ? Number(balance) || 0 : Number(raw.balance) || 0
  const dinnerBal = Number(raw.dinner_balance) || 0
  if (bal > 0 || dinnerBal > 0) return false
  const ds = raw.delivery_start_date
  if (ds != null && String(ds).trim()) return true
  const mqt = Number(raw.meal_quota_total)
  return Number.isFinite(mqt) && mqt > 0
}

/**
 * 会员状态展示：优先使用后端 lifecycle_label（只读，不改档案）。
 * overlays 中「请假中」「待续费」覆盖主标签，与 member_lifecycle_service 一致。
 * 纯晚餐请假由接口写入 overlays「请假中」，这里的优先级不动；午/全餐仍按原叠层。
 */
export function resolveMemberStatusFromLifecycle(raw, balance = null) {
  if (!raw || typeof raw !== 'object') return '未开卡'
  const overlays = Array.isArray(raw.lifecycle_overlays) ? raw.lifecycle_overlays : []
  if (overlays.includes('请假中')) return '请假中'
  if (overlays.includes('待续费')) return '待续费'
  if (overlays.includes('明日暂停')) return '明日暂停'

  const label =
    raw.lifecycle_label != null && String(raw.lifecycle_label).trim()
      ? String(raw.lifecycle_label).trim()
      : ''
  if (label) return label

  // 兼容未返回 lifecycle 的旧响应（兜底，不影响档案）
  const bal = balance != null ? Number(balance) || 0 : Number(raw.balance) || 0
  const active = raw.is_active !== false
  const deferred = raw.delivery_deferred === true
  const onLeaveToday = raw.is_on_leave_today === true
  const membershipRefundedAt =
    raw.membership_refunded_at != null && String(raw.membership_refunded_at).trim()
      ? String(raw.membership_refunded_at).trim()
      : null
  if (membershipRefundedAt) return '已退款'
  if (deferred) return '已暂停'
  if (active && onLeaveToday) return '请假中'
  const dinnerBal = Number(raw.dinner_balance) || 0
  if (memberCardExpired(raw, bal) || (active && bal === 0 && dinnerBal === 0)) return '已过期'
  if (!active) return '未开卡'
  if ((bal > 0 && bal <= 2) || (dinnerBal > 0 && dinnerBal <= 2)) return '待续费'
  return '正常配送中'
}

/** 档案是否应展示晚餐剩余：有晚餐资格，或晚餐池仍有余次/累计。 */
export function memberShowsDinnerRemain(row) {
  if (!row || typeof row !== 'object') return false
  const periods = Array.isArray(row.entitled_meal_periods) ? row.entitled_meal_periods : []
  if (periods.map((x) => String(x || '').trim().toLowerCase()).includes('dinner')) return true
  return (Number(row.dinner_balance) || 0) > 0 || (Number(row.dinner_meal_quota_total) || 0) > 0
}

/** 纯晚餐卡默认不展示午餐行；仍有午餐余次/累计时例外。 */
export function memberShowsLunchRemain(row) {
  if (!row || typeof row !== 'object') return true
  const periods = Array.isArray(row.entitled_meal_periods) ? row.entitled_meal_periods : []
  const set = new Set(periods.map((x) => String(x || '').trim().toLowerCase()))
  if (set.has('lunch') || !set.size) return true
  if (set.has('dinner') && !set.has('lunch')) {
    return (Number(row.balance) || 0) > 0 || (Number(row.meal_quota_total) || 0) > 0
  }
  return true
}

/** 生效中且任一展示中的餐段余次 ≤2，用于列表标红。 */
export function memberRemainLow(row) {
  if (!row || row.is_active === false) return false
  if (memberShowsLunchRemain(row) && (Number(row.balance) || 0) <= 2) return true
  if (memberShowsDinnerRemain(row) && (Number(row.dinner_balance) || 0) <= 2) return true
  return false
}

/**
 * 累计入账文案：开卡/续卡叠加的分母，不随每日扣次减少。
 * 午晚同额时只写一个数字，续卡后 48→96 即可看出。
 */
export function memberQuotaHint(row, displayTotal = null) {
  if (!row || typeof row !== 'object') return ''
  const lunchQ = Number(row.meal_quota_total) || 0
  const dinnerQ = Number(row.dinner_meal_quota_total) || 0
  const showLunch = memberShowsLunchRemain(row)
  const showDinner = memberShowsDinnerRemain(row)
  if (showLunch && showDinner) {
    if (lunchQ > 0 && dinnerQ > 0 && lunchQ === dinnerQ) return `累计 ${lunchQ}`
    if (lunchQ > 0 && dinnerQ > 0) return `累计 ${lunchQ}+${dinnerQ}`
    if (lunchQ > 0) return `累计 ${lunchQ}`
    if (dinnerQ > 0) return `累计 ${dinnerQ}`
    return ''
  }
  if (showDinner && dinnerQ > 0) return `累计 ${dinnerQ}`
  if (displayTotal != null && Number(displayTotal) > 0) return `累计 ${displayTotal}`
  if (lunchQ > 0) return `累计 ${lunchQ}`
  return ''
}

/**
 * 累计入账数字：开卡/续卡叠加，不随每日扣次减少。午晚同额只写一个数。
 */
export function memberQuotaTotalText(row, displayTotal = null) {
  const hint = memberQuotaHint(row, displayTotal)
  const n = String(hint || '').replace(/^累计\s*/, '').trim()
  return n || '—'
}

/** GET /api/admin/users 单条映射为表格行 */
export function mapAdminUserToRow(raw, idx) {
  if (!raw || typeof raw !== 'object') {
    return {
      id: `row-${idx}`,
      name: '—',
      phone: '',
      balance: 0,
      delivery_start_date: '',
      balanceLabel: '0',
      remainQuotaHint: '',
      remainQuotaText: '—',
      remainLunchText: '0',
      remainDinnerText: '—',
      remainTooltip: '',
      showLunchRemain: true,
      showDinnerRemain: false,
      remainLow: false,
      remainLunchLow: false,
      remainDinnerLow: false,
      totalQuota: null,
      area: '—',
      delivery_region_id: null,
      address: '',
      map_location_text: '',
      door_detail: '',
      plan: '次卡',
      planBase: '次卡',
      entitled_meal_periods: [],
      meal_scope_label: '午餐',
      remarks: '',
      daily_meal_units: 1,
      daily_meal_units_pending: null,
      dinner_daily_meal_units: 1,
      dinner_daily_meal_units_pending: null,
      meal_quota_total: 0,
      wechat_name: '',
      is_active: false,
      delivery_deferred: false,
      is_on_leave_today: false,
      tomorrow_leave: false,
      leave_kind: '',
      leave_badge: '',
      leave_year: '',
      leave_date: '',
      leave_detail: '',
      status: '未开卡',
      membership_refunded_at: null,
      store_pickup: false,
      skip_subscription_saturday: false,
      updated_at: '',
    }
  }
  const balance = Number(raw.balance) || 0
  const active = raw.is_active !== false
  const deferred = raw.delivery_deferred === true
  const onLeaveToday = raw.is_on_leave_today === true
  const tomorrowLeave = raw.is_leaved_tomorrow === true
  const membershipRefundedAt =
    raw.membership_refunded_at != null && String(raw.membership_refunded_at).trim()
      ? String(raw.membership_refunded_at).trim()
      : null

  const status = resolveMemberStatusFromLifecycle(raw, balance)

  const planBase = raw.plan_type || '次卡'
  const entitledPeriods = Array.isArray(raw.entitled_meal_periods) ? raw.entitled_meal_periods : []
  const plan =
    (raw.plan_type_display && String(raw.plan_type_display).trim()) ||
    formatPlanTypeDisplay(planBase, entitledPeriods)
  const totalQuota = planDefaultTotal(planBase)
  const mealQuotaTotal = Number(raw.meal_quota_total)
  const hasPersistedTotal = Number.isFinite(mealQuotaTotal) && mealQuotaTotal > 0
  // 累计入账分母：开卡/续卡叠加；列表主展示改为分餐段剩余
  const displayTotal = hasPersistedTotal
    ? mealQuotaTotal
    : totalQuota != null
      ? Math.max(totalQuota, balance)
      : null
  const dinnerBalance = Number(raw.dinner_balance) || 0
  const dinnerMealQuotaTotal = Number(raw.dinner_meal_quota_total) || 0
  const persistQuota = hasPersistedTotal ? mealQuotaTotal : 0
  const rowForRemain = {
    entitled_meal_periods: entitledPeriods,
    balance,
    dinner_balance: dinnerBalance,
    meal_quota_total: persistQuota,
    dinner_meal_quota_total: dinnerMealQuotaTotal,
    is_active: active,
  }
  const showLunchRemain = memberShowsLunchRemain(rowForRemain)
  const showDinnerRemain = memberShowsDinnerRemain(rowForRemain)
  const remainLunchText = showLunchRemain ? String(balance) : '—'
  const remainDinnerText = showDinnerRemain ? String(dinnerBalance) : '—'
  const remainQuotaHint = memberQuotaHint(rowForRemain, displayTotal)
  const remainQuotaText = memberQuotaTotalText(rowForRemain, displayTotal)
  const balanceLabel = `${remainLunchText} / ${remainDinnerText} / ${remainQuotaText}`
  const remainTooltipBits = []
  if (showLunchRemain) remainTooltipBits.push(`午餐剩余 ${balance} 次`)
  if (showDinnerRemain) remainTooltipBits.push(`晚餐剩余 ${dinnerBalance} 次`)
  if (remainQuotaHint) {
    remainTooltipBits.push(`总餐次 ${remainQuotaText}（开卡/续卡入账叠加，不随每日扣次减少）`)
  }

  const leaveList = buildLeaveListFields(raw)
  const lunchUnitsPendingRaw = raw.daily_meal_units_pending
  const lunchUnitsPendingNum =
    lunchUnitsPendingRaw == null || lunchUnitsPendingRaw === ''
      ? null
      : Math.floor(Number(lunchUnitsPendingRaw))
  const dailyMealUnitsPending =
    lunchUnitsPendingNum != null && lunchUnitsPendingNum >= 1 && lunchUnitsPendingNum <= 50
      ? lunchUnitsPendingNum
      : null
  const dinnerUnitsPendingRaw = raw.dinner_daily_meal_units_pending
  const dinnerUnitsPendingNum =
    dinnerUnitsPendingRaw == null || dinnerUnitsPendingRaw === ''
      ? null
      : Math.floor(Number(dinnerUnitsPendingRaw))
  const dinnerDailyMealUnitsPending =
    dinnerUnitsPendingNum != null && dinnerUnitsPendingNum >= 1 && dinnerUnitsPendingNum <= 50
      ? dinnerUnitsPendingNum
      : null

  const ds = raw.delivery_start_date
  let deliveryStartYmd = ''
  if (ds != null && String(ds).trim()) {
    const s = String(ds).trim()
    deliveryStartYmd = s.length >= 10 ? s.slice(0, 10) : s
  }

  return {
    id: raw.id != null ? raw.id : raw.phone || `row-${idx}`,
    name: raw.name || '—',
    phone: raw.phone || '',
    balance,
    delivery_start_date: deliveryStartYmd,
    balanceLabel,
    remainQuotaHint,
    remainQuotaText,
    remainLunchText,
    remainDinnerText,
    remainTooltip: remainTooltipBits.join('\n'),
    showLunchRemain,
    showDinnerRemain,
    remainLow: memberRemainLow(rowForRemain),
    remainLunchLow: showLunchRemain && active && balance <= 2,
    remainDinnerLow: showDinnerRemain && active && dinnerBalance <= 2,
    totalQuota,
    area: raw.area || '—',
    delivery_region_id:
      raw.delivery_region_id != null && raw.delivery_region_id !== ''
        ? Number(raw.delivery_region_id)
        : null,
    address: raw.address || '',
    map_location_text: typeof raw.map_location_text === 'string' ? raw.map_location_text : '',
    door_detail: typeof raw.door_detail === 'string' ? raw.door_detail : '',
    plan,
    planBase,
    entitled_meal_periods: entitledPeriods,
    meal_scope_label:
      (raw.meal_scope_label && String(raw.meal_scope_label).trim()) ||
      mealScopeLabelFromPeriods(entitledPeriods),
    dinner_balance: dinnerBalance,
    dinner_meal_quota_total: dinnerMealQuotaTotal,
    dinner_delivery_paused: raw.dinner_delivery_paused === true,
    dinner_deliver_on: adminUserYmd(raw.dinner_deliver_on),
    lunch_delivery_paused: raw.lunch_delivery_paused === true,
    dinner_is_leaved_tomorrow: raw.dinner_is_leaved_tomorrow === true,
    dinner_tomorrow_leave_target_date: adminUserYmd(raw.dinner_tomorrow_leave_target_date),
    dinner_leave_range_start: adminUserYmd(raw.dinner_leave_range_start),
    dinner_leave_range_end: adminUserYmd(raw.dinner_leave_range_end),
    remarks: raw.remarks ?? '',
    daily_meal_units: Math.max(1, Math.min(50, Number(raw.daily_meal_units) || 1)),
    daily_meal_units_pending: dailyMealUnitsPending,
    dinner_daily_meal_units: Math.max(1, Math.min(50, Number(raw.dinner_daily_meal_units) || 1)),
    dinner_daily_meal_units_pending: dinnerDailyMealUnitsPending,
    meal_quota_total: hasPersistedTotal ? mealQuotaTotal : 0,
    wechat_name: raw.wechat_name ?? '',
    is_active: active,
    delivery_deferred: deferred,
    is_on_leave_today: onLeaveToday,
    tomorrow_leave: active && !onLeaveToday && tomorrowLeave,
    leave_kind: leaveList.leave_kind,
    leave_badge: leaveList.leave_badge,
    leave_year: leaveList.leave_year,
    leave_date: leaveList.leave_date,
    leave_detail: leaveList.leave_detail,
    status,
    lifecycle_code:
      raw.lifecycle_code != null && String(raw.lifecycle_code).trim()
        ? String(raw.lifecycle_code).trim()
        : '',
    lifecycle_label:
      raw.lifecycle_label != null && String(raw.lifecycle_label).trim()
        ? String(raw.lifecycle_label).trim()
        : '',
    lifecycle_overlays: Array.isArray(raw.lifecycle_overlays) ? raw.lifecycle_overlays : [],
    setup_alert: raw.setup_alert === true,
    membership_refunded_at: membershipRefundedAt,
    store_pickup: raw.store_pickup === true,
    skip_subscription_saturday: raw.skip_subscription_saturday === true,
    updated_at: raw.updated_at != null ? String(raw.updated_at).trim() : '',
  }
}
