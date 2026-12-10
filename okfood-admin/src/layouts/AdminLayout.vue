<script setup>
import { computed, ref, watch, onMounted, onUnmounted, nextTick } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessageBox } from 'element-plus'
import {
  Users,
  Utensils,
  GlassWater,
  BarChart3,
  MapPin,
  DollarSign,
  ClipboardList,
  Package,
  ChevronsLeft,
  ChevronsRight,
  ChevronDown,
  PieChart,
  Settings,
  X,
  Bell,
  Truck,
  CreditCard,
  UserCircle,
  Building2,
  Boxes,
  Warehouse,
  MapPinned,
  Activity,
  Megaphone,
  Tags,
} from 'lucide-vue-next'
import {
  handleAdminLogout,
  apiJson,
  adminKind,
  adminAccessToken,
  adminDisplayName,
  hydrateTokenFromStorage,
  peekAdminJwtUsername,
  adminTenantSubscription,
  fetchAdminTenantSubscription,
  hasAdminTenantSubscriptionHydrated,
  adminStoreBranding,
  fetchAdminStoreBranding,
  hasAdminStoreBrandingHydrated,
  DEFAULT_SIDEBAR_STORE_NAME,
  dishImageDisplayUrl,
} from '../admin/core.js'
import { useAdminTabsStore } from '../stores/adminTabs.js'
import {
  ADMIN_TABS_MAX_CACHE,
  ADMIN_DELIVERY_WORKBENCH_TRIAD,
} from '../constants/adminTabComponents.js'
import { useAdminSystemNotifications } from '../composables/useAdminSystemNotifications.js'
import { useShanghaiLiveClock } from '../composables/useShanghaiLiveClock.js'
import { useToast } from '../composables/useToast.js'
import { resolveNotificationDeliveryDate } from '../utils/systemNotificationNav.js'
import OkfoodNavFruitIcon from '../components/OkfoodNavFruitIcon.vue'

/** 桌面侧栏收起状态本地持久化键 */
const SIDEBAR_COLLAPSED_KEY = 'okfood-admin-sidebar-collapsed'
/** 十套主色（蜜桃珊瑚为无记录时默认），与 `element-plus-okfood-theme.css` 中 html[data-admin-theme] 对齐 */
const ADMIN_THEME_STORAGE_KEY = 'okfood-admin-primary-theme'
/** 用户菜单内「主题色」三级项（与 localStorage / data-admin-theme 同步） */
const ADMIN_THEME_MENU_OPTIONS = [
  { value: 'primary-peach', label: '蜜桃珊瑚', swatch: '#e8927c' },
  { value: 'primary-mojito', label: '莫吉托', swatch: '#5cbf8e' },
  { value: 'primary-iris', label: '雾紫', swatch: '#8b7ec8' },
  { value: 'primary-sky', label: '晴空蓝', swatch: '#5aa3d4' },
  { value: 'primary-lagoon', label: '海盐青', swatch: '#3eb5b0' },
  { value: 'primary-apricot', label: '暖杏', swatch: '#e6a04a' },
  { value: 'primary-berry', label: '莓果', swatch: '#d45d7e' },
  { value: 'primary-caramel', label: '焦糖', swatch: '#c48952' },
  { value: 'primary-indigo', label: '靛蓝', swatch: '#6b7cd4' },
  { value: 'primary-sakura', label: '樱粉', swatch: '#e489b4' },
]
const ADMIN_THEME_VALID = ADMIN_THEME_MENU_OPTIONS.map((opt) => opt.value)

const activeAdminTheme = ref('primary-peach')

const route = useRoute()
const router = useRouter()
const tabsStore = useAdminTabsStore()
const { showToast } = useToast()
const {
  unreadItems,
  unacknowledgedCount,
  hasUnread,
  loading: notificationsLoading,
  acknowledgingId,
  acknowledgeNotification,
  subscribeLayoutPolling,
  unsubscribeLayoutPolling,
  fetchNotifications,
} = useAdminSystemNotifications()
const { liveClockHm, liveClockDate } = useShanghaiLiveClock()

const notificationPopoverVisible = ref(false)
const KIND_PENDING_MEAL_UNITS = 'pending_meal_units_apply_failed'
const pendingMealUnitsDialogVisible = ref(false)
const pendingMealUnitsLoading = ref(false)
const pendingMealUnitsApplying = ref(false)
const pendingMealUnitsNotificationId = ref(null)
const pendingMealUnitsStatus = ref({
  lunch_pending: 0,
  dinner_pending: 0,
  lunch_sheet_pushed_today: false,
  dinner_sheet_pushed_today: false,
  warning: '',
})

const isDeliveryOnly = computed(() => adminKind.value === 'delivery')
const isSupportOnly = computed(() => adminKind.value === 'support')
const isSystemOnly = computed(() => adminKind.value === 'system')

/** 店主、配送、客服账号展示系统消息铃铛（平台管理员除外） */
const showSystemNotifications = computed(() => !isSystemOnly.value)

/** 租户订阅即将到期时顶栏下方续费提醒 */
const showTenantRenewBanner = computed(() => {
  if (isSystemOnly.value) return false
  const sub = adminTenantSubscription.value
  return sub && sub.status === 'expiring_soon'
})

const tenantRenewBannerText = computed(() => {
  const sub = adminTenantSubscription.value
  if (!sub || sub.status !== 'expiring_soon') return ''
  const exp = sub.expires_at ? String(sub.expires_at) : '—'
  const days = sub.days_until_expiry
  const daysText = typeof days === 'number' ? `剩余 ${days} 天` : '即将到期'
  return `您的租户服务将于 ${exp} 到期（${daysText}），请及时联系平台续费，到期后将无法登录管理后台。`
})

const notificationBadgeText = computed(() => {
  const n = Number(unacknowledgedCount.value) || 0
  if (n <= 0) return ''
  return n > 9 ? '9+' : String(n)
})

/** 系统消息正文按行拆开，字段名（用户、手机号、下单时间等）单独加粗 */
function notificationMessageLines(message) {
  return String(message || '').split('\n').map((line) => {
    const matched = line.match(/^([\u4e00-\u9fffA-Za-z0-9]{1,8})：(.*)$/)
    if (!matched) return { label: '', text: line }
    return { label: matched[1], text: matched[2] }
  })
}

async function onAcknowledgeNotification(item) {
  const ok = await acknowledgeNotification(item?.id)
  if (ok) {
    showToast('已确认系统消息', 'success')
    if (unreadItems.value.length === 0) {
      notificationPopoverVisible.value = false
    }
  } else {
    showToast('确认失败，请稍后重试', 'error')
  }
}

function goSfMonitor(item) {
  const d = resolveNotificationDeliveryDate(item)
  notificationPopoverVisible.value = false
  const query = {}
  if (d) query.delivery_date = d
  if (Number(item?.failed) > 0) query.sf_create_status = 'fail'
  router.push({ path: '/delivery-sf-orders', query })
}

function goOrdersManage(item) {
  const d = resolveNotificationDeliveryDate(item)
  notificationPopoverVisible.value = false
  const query = d ? { delivery_date: d } : {}
  router.push({ name: 'orders-single-meal', query })
}

function parseCardOrderIdFromNotification(item) {
  const marker = String(item?.skip_reason || '').trim()
  const m1 = marker.match(/^card_order_id:(\d+)$/)
  if (m1) return Number(m1[1])
  const title = String(item?.title || '')
  const m2 = title.match(/工单#(\d+)/)
  if (m2) return Number(m2[1])
  return null
}

function goPackagingStock() {
  notificationPopoverVisible.value = false
  router.push({ path: '/packaging/stock' })
}

function goCardOrders(item) {
  notificationPopoverVisible.value = false
  const oid = parseCardOrderIdFromNotification(item)
  const query = oid ? { order_id: String(oid) } : {}
  router.push({ path: '/card-orders', query })
}

/** 明日份数落库失败：点开弹窗，店主或客服可手动执行。 */
async function openPendingMealUnitsDialog(item) {
  notificationPopoverVisible.value = false
  pendingMealUnitsNotificationId.value = item?.id ?? null
  pendingMealUnitsStatus.value = {
    lunch_pending: 0,
    dinner_pending: 0,
    lunch_sheet_pushed_today: false,
    dinner_sheet_pushed_today: false,
    warning: '',
  }
  pendingMealUnitsDialogVisible.value = true
  if (isDeliveryOnly.value) return
  pendingMealUnitsLoading.value = true
  try {
    const data = await apiJson('/api/admin/pending-meal-units/status', {}, { auth: true })
    pendingMealUnitsStatus.value = {
      lunch_pending: Number(data?.lunch_pending) || 0,
      dinner_pending: Number(data?.dinner_pending) || 0,
      lunch_sheet_pushed_today: Boolean(data?.lunch_sheet_pushed_today),
      dinner_sheet_pushed_today: Boolean(data?.dinner_sheet_pushed_today),
      warning: String(data?.warning || ''),
    }
  } catch (err) {
    showToast(err instanceof Error ? err.message : '读取待落库份数失败', 'error')
  } finally {
    pendingMealUnitsLoading.value = false
  }
}

async function submitPendingMealUnitsApply() {
  const nid = Number(pendingMealUnitsNotificationId.value)
  if (!Number.isFinite(nid) || nid <= 0) return
  const warning = String(pendingMealUnitsStatus.value.warning || '').trim()
  if (warning) {
    try {
      await ElMessageBox.confirm(warning, '确认立即落库', {
        type: 'warning',
        confirmButtonText: '仍然落库',
        cancelButtonText: '取消',
      })
    } catch {
      return
    }
  }
  pendingMealUnitsApplying.value = true
  try {
    const data = await apiJson(
      `/api/admin/system-notifications/${nid}/apply-pending-meal-units`,
      { method: 'POST' },
      { auth: true },
    )
    const lunch = Number(data?.lunch_applied) || 0
    const dinner = Number(data?.dinner_applied) || 0
    showToast(`已落库：午餐 ${lunch} 人，晚餐 ${dinner} 人`, 'success')
    pendingMealUnitsDialogVisible.value = false
    await fetchNotifications({ silent: true })
  } catch (err) {
    showToast(err instanceof Error ? err.message : '落库失败', 'error')
  } finally {
    pendingMealUnitsApplying.value = false
  }
}

/** 与模板绑定：明确布尔，避免 Element Plus 菜单缓存旧结构 */
const showFullAdminMenus = computed(() => !isDeliveryOnly.value && !isSystemOnly.value)
/** 仅店主完整账号：数据统计、门店配置 */
const showOwnerAdminMenus = computed(
  () => !isDeliveryOnly.value && !isSupportOnly.value && !isSystemOnly.value,
)
/** 平台管理员：租户维护等 */
const showSystemAdminMenus = computed(() => isSystemOnly.value)

const portalSubtitle = computed(() => {
  if (isDeliveryOnly.value) return '配送管理'
  if (isSupportOnly.value) return '客服工作台'
  if (isSystemOnly.value) return '平台管理'
  return '会员制经营系统'
})

/** 侧栏品牌：有门店配置则用配置，否则回落默认 OK饭 / OK */
const sidebarStoreName = computed(() => {
  const name = String(adminStoreBranding.value?.store_name || '').trim()
  return name || DEFAULT_SIDEBAR_STORE_NAME
})

const sidebarStoreLogoUrl = computed(() => {
  const url = dishImageDisplayUrl(adminStoreBranding.value?.store_logo_url)
  return url || ''
})

const sidebarUsesDefaultLogo = computed(() => !sidebarStoreLogoUrl.value)

/** 配送大表：第二行挂载筛选工具条（Teleport 目标） */
const isDeliveryPage = computed(() => route.name === 'delivery')

/** 顶栏 Tab 左侧图标（与参考稿一致），未配置则仅占位留白由样式控制 */
const TAB_ROUTE_ICONS = {
  dashboard: BarChart3,
  users: Users,
  'card-orders': ClipboardList,
  'orders-single-meal': Package,
  'orders-mall': Package,
  'orders-card-pack': Package,
  delivery: Truck,
  regions: MapPin,
  'delivery-range-check': MapPinned,
  couriers: UserCircle,
  'delivery-sf-orders': Activity,
  'stats-members': Users,
  'stats-finance': DollarSign,
  finance: DollarSign,
  menu: Utensils,
  'menu-drinks': GlassWater,
  'weekly-menu': Utensils,
  'packaging-skus': Warehouse,
  'packaging-dish-boxes': Warehouse,
  'packaging-standard': Warehouse,
  'packaging-stock': Warehouse,
  'packaging-ledger': Warehouse,
  'packaging-stocktake': Warehouse,
  'menu-retail-catalog': Boxes,
  'store-config': Settings,
  'system-tenants': Building2,
  'system-membership-templates': CreditCard,
  'system-dish-categories': Tags,
  'marketing-home-banners': Megaphone,
  'marketing-entry-poster': Megaphone,
  'marketing-menu-poster': Megaphone,
  'marketing-coupon-templates': Megaphone,
  'marketing-member-coupons': Megaphone,
  'marketing-gift-coupons': Megaphone,
  'marketing-douyin-products': Megaphone,
  'marketing-douyin-redemptions': Megaphone,
}

function tabLeadingIcon(routeName) {
  return TAB_ROUTE_ICONS[routeName] ?? null
}

const activeMenuPath = computed(() => route.path)

/** JWT sub：登录用户名；解码失败时再回落为角色占位名 */
const adminJwtLoginId = computed(() => peekAdminJwtUsername(adminAccessToken.value))

const adminNavbarDisplayName = computed(() => {
  const name = String(adminDisplayName.value || '').trim()
  if (name) return name
  const id = adminJwtLoginId.value
  if (id) return id
  if (isDeliveryOnly.value) return '配送工作台'
  if (isSupportOnly.value) return '客服工作台'
  if (isSystemOnly.value) return '平台管理'
  return '管理员'
})

/** 头像圈内短字：优先展示名称首字，其次登录账号首字 */
const adminNavbarAvatarChar = computed(() => {
  const name = String(adminDisplayName.value || '').trim()
  const id = adminJwtLoginId.value
  const fallback = adminNavbarDisplayName.value
  const src = name || id || fallback
  if (!src) return '?'
  const ch = src[0]
  return /[a-z]/i.test(ch) ? ch.toUpperCase() : ch
})

/** 将当前主题写入 :root，驱动 CSS 变量（见 element-plus-okfood-theme.css） */
function applyAdminTheme(theme) {
  const t = ADMIN_THEME_VALID.includes(theme) ? theme : 'primary-peach'
  activeAdminTheme.value = t
  try {
    document.documentElement.setAttribute('data-admin-theme', t)
  } catch {
    /* ignore */
  }
  try {
    localStorage.setItem(ADMIN_THEME_STORAGE_KEY, t)
  } catch {
    /* ignore */
  }
}

function onUserMenuCommand(command) {
  const theme = ADMIN_THEME_MENU_OPTIONS.find((opt) => opt.value === command)
  if (theme) {
    applyAdminTheme(theme.value)
    showToast(`已切换主题：${theme.label}`, 'success')
    return
  }
  if (command === 'logout') {
    handleAdminLogout()
  }
}
/** 桌面：侧栏收起偏好（持久化；Logo 旁双箭头按钮切换） */
const sidebarCollapsedPref = ref(false)

/** 窄屏：底部菜单是否打开。窄屏不留左侧图标栏。 */
const mobileMenuOpen = ref(false)

const isNarrowScreen = ref(
  typeof window !== 'undefined' && window.matchMedia('(max-width: 900px)').matches,
)

/** 窄屏顶栏胶囊对应的一级模块。页签短标题（如「今日营业」）不在手机顶栏展示。 */
const MOBILE_MODULE_BY_PREFIX = [
  { prefix: '/users', fruit: 'pomegranate', label: '会员档案' },
  { prefix: '/card-orders', fruit: 'cherry', label: '开卡工单' },
  { prefix: '/orders', fruit: 'banana', label: '订单管理' },
  { prefix: '/delivery', fruit: 'pitaya', label: '配送管理' },
  { prefix: '/regions', fruit: 'pitaya', label: '配送管理' },
  { prefix: '/couriers', fruit: 'pitaya', label: '配送管理' },
  { prefix: '/stats', fruit: 'pear', label: '数据统计' },
  { prefix: '/finance', fruit: 'pear', label: '数据统计' },
  { prefix: '/weekly-menu', fruit: 'apple', label: '菜单管理' },
  { prefix: '/menu', fruit: 'apple', label: '菜单管理' },
  { prefix: '/packaging', fruit: 'orange', label: '库存管理' },
  { prefix: '/marketing', fruit: 'bayberry', label: '小程序营销' },
  { prefix: '/system', fruit: 'mangosteen', label: '系统管理' },
  { prefix: '/store-config', fruit: 'mangosteen', label: '系统管理' },
  { prefix: '/dashboard', fruit: 'blueberry', label: '营业概览' },
]

let sidebarMediaQuery = null

function syncNarrowScreen() {
  if (!sidebarMediaQuery) return
  const narrow = sidebarMediaQuery.matches
  if (!narrow) mobileMenuOpen.value = false
  isNarrowScreen.value = narrow
}

/** 桌面收起只剩图标；窄屏侧栏改为底部清单，始终带文字，不收成图标栏 */
const sidebarCollapsed = computed(() =>
  isNarrowScreen.value ? false : sidebarCollapsedPref.value,
)

const mobileModule = computed(() => {
  const path = route.path || '/'
  const hit = MOBILE_MODULE_BY_PREFIX.find(
    (item) => path === item.prefix || path.startsWith(`${item.prefix}/`),
  )
  if (hit) return hit
  if (isDeliveryOnly.value) return { fruit: 'pitaya', label: '配送管理' }
  if (isSystemOnly.value) return { fruit: 'mangosteen', label: '系统管理' }
  return { fruit: 'blueberry', label: '营业概览' }
})

function toggleMobileMenu() {
  mobileMenuOpen.value = !mobileMenuOpen.value
}

function closeMobileMenu() {
  mobileMenuOpen.value = false
}

/** 侧栏 el-menu 根节点：滚动时临时显示滚动条 */
const sidebarMenuRef = ref(null)
let sidebarMenuScrollEndTimer = null
let unbindSidebarMenuScroll = null

function bindSidebarMenuScroll() {
  const raw = sidebarMenuRef.value?.$el
  const el = raw instanceof HTMLElement ? raw : null
  if (!el) return undefined

  const onScroll = () => {
    el.classList.add('is-scrolling')
    if (sidebarMenuScrollEndTimer != null) {
      window.clearTimeout(sidebarMenuScrollEndTimer)
    }
    sidebarMenuScrollEndTimer = window.setTimeout(() => {
      el.classList.remove('is-scrolling')
      sidebarMenuScrollEndTimer = null
    }, 700)
  }

  el.addEventListener('scroll', onScroll, { passive: true })
  return () => {
    el.removeEventListener('scroll', onScroll)
    if (sidebarMenuScrollEndTimer != null) {
      window.clearTimeout(sidebarMenuScrollEndTimer)
      sidebarMenuScrollEndTimer = null
    }
    el.classList.remove('is-scrolling')
  }
}

function toggleSidebar() {
  sidebarCollapsedPref.value = !sidebarCollapsedPref.value
}

/** 窄屏点到具体页面后收起清单；展开子菜单（index 不是路径）时保持打开 */
function onSidebarMenuSelect(index) {
  if (!isNarrowScreen.value) return
  if (typeof index === 'string' && index.startsWith('/')) {
    mobileMenuOpen.value = false
  }
}

onMounted(() => {
  hydrateTokenFromStorage()
  try {
    const saved = localStorage.getItem(ADMIN_THEME_STORAGE_KEY)
    if (saved && ADMIN_THEME_VALID.includes(saved)) {
      applyAdminTheme(saved)
    } else {
      applyAdminTheme('primary-peach')
    }
  } catch {
    applyAdminTheme('primary-peach')
  }
  if (showSystemNotifications.value) {
    subscribeLayoutPolling()
  }
  if (!isSystemOnly.value && adminAccessToken.value) {
    // 登录接口已带回订阅/品牌时跳过，减少登录后首屏 RTT；刷新页面无缓存则照常拉取
    if (!hasAdminTenantSubscriptionHydrated()) {
      void fetchAdminTenantSubscription()
    }
    if (!hasAdminStoreBrandingHydrated()) {
      void fetchAdminStoreBranding()
    }
  }
  sidebarMediaQuery = window.matchMedia('(max-width: 900px)')
  syncNarrowScreen()
  sidebarMediaQuery.addEventListener('change', syncNarrowScreen)
  try {
    if (localStorage.getItem(SIDEBAR_COLLAPSED_KEY) === '1') {
      sidebarCollapsedPref.value = true
    }
  } catch {
    /* 忽略私有模式等导致的存储异常 */
  }
  nextTick(() => {
    unbindSidebarMenuScroll = bindSidebarMenuScroll()
  })
})

onUnmounted(() => {
  unbindSidebarMenuScroll?.()
  unbindSidebarMenuScroll = null
  sidebarMediaQuery?.removeEventListener('change', syncNarrowScreen)
  unsubscribeLayoutPolling()
})

watch(sidebarCollapsedPref, (v) => {
  try {
    localStorage.setItem(SIDEBAR_COLLAPSED_KEY, v ? '1' : '0')
  } catch {
    /* 同上 */
  }
})

watch(
  () => route.fullPath,
  () => {
    mobileMenuOpen.value = false
    tabsStore.openFromRoute(route)
    /** 与大表 / 片区并列：三联页任一进入即在顶栏补全另外两个（店主、客服工作台） */
    const n = typeof route.name === 'string' ? route.name : ''
    if (
      showFullAdminMenus.value &&
      n &&
      ADMIN_DELIVERY_WORKBENCH_TRIAD.includes(n)
    ) {
      tabsStore.ensureDeliveryWorkbenchTriad(router, n)
    }
  },
  { immediate: true },
)

watch(
  () => adminAccessToken.value,
  (token) => {
    if (!String(token || '').trim()) {
      tabsStore.reset()
      notificationPopoverVisible.value = false
    } else if (showSystemNotifications.value) {
      fetchNotifications({ silent: true })
    }
  },
)

const openedTabs = computed(() => tabsStore.tabs)
const activeTabName = computed(() =>
  typeof route.name === 'string' ? route.name : '',
)
const keepAliveInclude = computed(() => tabsStore.cachedComponentNames)

function onTabClick(tab) {
  tabsStore.activateTab(tab.path, router)
}

function onTabClose(tab) {
  tabsStore.closeTab(tab.name, router)
}
</script>

<template>
  <div
    class="admin-layout"
    :class="{
      'admin-layout--sidebar-collapsed': sidebarCollapsed && !isNarrowScreen,
      'admin-layout--narrow': isNarrowScreen,
      'admin-layout--mobile-menu-open': isNarrowScreen && mobileMenuOpen,
    }"
  >
    <div class="admin-bg-mesh" aria-hidden="true" />
    <!-- 全宽通条顶栏：品牌/折叠在左，标签居中，铃铛/时钟/用户在右；侧栏仅保留菜单，顶部与之对齐 -->
    <header class="admin-top-tab-bar">
      <div class="admin-top-tab-bar__brand">
        <div v-if="!isNarrowScreen && !sidebarCollapsed" class="admin-top-tab-bar__brand-lockup">
          <div
            class="logo-box"
            :class="{
              'logo-box--image': !sidebarUsesDefaultLogo,
              'logo-box--fruit-fallback': sidebarUsesDefaultLogo,
            }"
            aria-hidden="true"
          >
            <img
              v-if="!sidebarUsesDefaultLogo"
              :src="sidebarStoreLogoUrl"
              alt=""
              class="logo-box__img"
            />
            <OkfoodNavFruitIcon v-else fruit="blueberry" title="品牌占位 · 蓝莓" />
          </div>
          <div v-show="!sidebarCollapsed && !isNarrowScreen" class="logo-text">
            <h1 :title="sidebarStoreName">{{ sidebarStoreName }}</h1>
            <span>{{ portalSubtitle }}</span>
          </div>
        </div>
        <button
          v-if="isNarrowScreen"
          type="button"
          class="mobile-module-trigger"
          :class="{ 'is-open': mobileMenuOpen }"
          :aria-expanded="mobileMenuOpen"
          aria-haspopup="dialog"
          @click="toggleMobileMenu"
        >
          <OkfoodNavFruitIcon :fruit="mobileModule.fruit" :title="mobileModule.label" />
          <span class="mobile-module-trigger__label">{{ mobileModule.label }}</span>
          <ChevronDown class="mobile-module-trigger__chev" :size="16" stroke-width="2.25" aria-hidden="true" />
        </button>
        <button
          v-else
          type="button"
          class="sidebar-collapse-toggle"
          :aria-label="sidebarCollapsed ? '展开侧栏菜单' : '收起侧栏菜单'"
          :aria-expanded="!sidebarCollapsed"
          @click="toggleSidebar"
        >
          <ChevronsLeft v-if="!sidebarCollapsed" :size="18" stroke-width="2" />
          <ChevronsRight v-else :size="18" stroke-width="2" />
        </button>
      </div>

      <nav v-if="openedTabs.length && !isNarrowScreen" class="admin-page-tabs" aria-label="已打开页面">
        <div class="admin-page-tabs__scroll custom-scrollbar admin-page-tabs__scroll--top-bar">
          <div
            v-for="tab in openedTabs"
            :key="tab.name"
            role="tab"
            tabindex="0"
            class="admin-page-tab"
            :class="{ 'admin-page-tab--active': activeTabName === tab.name }"
            :aria-selected="activeTabName === tab.name"
            @click="onTabClick(tab)"
            @keydown.enter="onTabClick(tab)"
          >
            <component
              :is="tabLeadingIcon(tab.name)"
              v-if="tabLeadingIcon(tab.name)"
              class="admin-page-tab__icon"
              :size="16"
              stroke-width="2.25"
            />
            <span class="admin-page-tab__label">{{ tab.title }}</span>
            <button
              v-if="openedTabs.length > 1"
              type="button"
              class="admin-page-tab__close"
              aria-label="关闭"
              @click.stop="onTabClose(tab)"
            >
              <X :size="14" stroke-width="2" />
            </button>
          </div>
        </div>
      </nav>
      <div v-else-if="!isNarrowScreen" class="admin-top-tab-bar__tabs-spacer" aria-hidden="true" />

      <div class="admin-top-tab-bar__trailing">
        <el-popover
          v-if="showSystemNotifications"
          v-model:visible="notificationPopoverVisible"
          placement="bottom-end"
          :width="400"
          trigger="click"
          popper-class="admin-system-notifications-popover"
        >
          <template #reference>
            <button
              type="button"
              class="admin-notifications-bell"
              :class="{ 'admin-notifications-bell--active': hasUnread }"
              aria-label="系统消息"
            >
              <Bell :size="20" stroke-width="2" />
              <span
                v-if="hasUnread"
                class="admin-notifications-badge"
                aria-hidden="true"
              >{{ notificationBadgeText }}</span>
            </button>
          </template>

          <div class="admin-system-notifications-panel">
            <div class="admin-system-notifications-panel__head">
              <strong>系统消息</strong>
              <span v-if="hasUnread" class="admin-system-notifications-panel__count">
                {{ unacknowledgedCount }} 条待确认
              </span>
            </div>

            <div v-if="notificationsLoading && unreadItems.length === 0" class="admin-system-notifications-empty">
              加载中…
            </div>
            <div v-else-if="unreadItems.length === 0" class="admin-system-notifications-empty">
              暂无待确认消息
            </div>
            <ul v-else class="admin-system-notifications-list">
              <li
                v-for="item in unreadItems"
                :key="item.id"
                class="admin-system-notifications-item"
              >
                <p
                  class="admin-system-notifications-item__title"
                  :class="{ 'admin-system-notifications-item__title--action': item.kind === KIND_PENDING_MEAL_UNITS }"
                  @click="item.kind === KIND_PENDING_MEAL_UNITS && openPendingMealUnitsDialog(item)"
                >{{ item.title }}</p>
                <div
                  class="admin-system-notifications-item__message"
                  :class="{ 'admin-system-notifications-item__message--action': item.kind === KIND_PENDING_MEAL_UNITS }"
                  @click="item.kind === KIND_PENDING_MEAL_UNITS && openPendingMealUnitsDialog(item)"
                >
                  <span
                    v-for="(line, lineIdx) in notificationMessageLines(item.message)"
                    :key="`${item.id}-line-${lineIdx}`"
                    class="admin-system-notifications-item__line"
                  >
                    <strong v-if="line.label">{{ line.label }}：</strong>{{ line.label ? line.text : (line.text || '\u00a0') }}
                  </span>
                </div>
                <ul
                  v-if="Array.isArray(item.failure_details) && item.failure_details.length"
                  class="admin-system-notifications-item__failures"
                >
                  <li
                    v-for="(line, idx) in item.failure_details"
                    :key="`${item.id}-fail-${idx}`"
                  >
                    {{ line }}
                  </li>
                </ul>
                <div class="admin-system-notifications-item__actions">
                  <el-button
                    v-if="(item.kind === 'sf_nightly_push' || item.kind === 'sf_push_batch') && !item.skip_reason"
                    size="small"
                    class="admin-notifications-action-btn admin-notifications-action-btn--secondary"
                    @click="goSfMonitor(item)"
                  >
                    {{ Number(item.failed) > 0 ? '查看失败明细' : '查看详情' }}
                  </el-button>
                  <el-button
                    v-if="item.kind === 'single_meal_order_paid'"
                    size="small"
                    class="admin-notifications-action-btn admin-notifications-action-btn--secondary"
                    @click="goOrdersManage(item)"
                  >
                    去订单管理
                  </el-button>
                  <el-button
                    v-if="item.kind === 'miniprogram_card_order_pending'"
                    size="small"
                    class="admin-notifications-action-btn admin-notifications-action-btn--secondary"
                    @click="goCardOrders(item)"
                  >
                    去开卡工单审批
                  </el-button>
                  <el-button
                    v-if="item.kind === 'packaging_low_stock'"
                    size="small"
                    class="admin-notifications-action-btn admin-notifications-action-btn--secondary"
                    @click="goPackagingStock()"
                  >
                    去库存结存
                  </el-button>
                  <el-button
                    v-if="item.kind === KIND_PENDING_MEAL_UNITS"
                    size="small"
                    class="admin-notifications-action-btn admin-notifications-action-btn--secondary"
                    @click="openPendingMealUnitsDialog(item)"
                  >
                    手动落库
                  </el-button>
                  <el-button
                    size="small"
                    class="admin-notifications-action-btn admin-notifications-action-btn--primary"
                    :loading="acknowledgingId === item.id"
                    @click="onAcknowledgeNotification(item)"
                  >
                    确认
                  </el-button>
                </div>
              </li>
            </ul>
          </div>
        </el-popover>

        <div class="admin-header-live-clock" aria-live="polite">
          <span class="admin-header-live-clock__hm">{{ liveClockHm }}</span>
          <span class="admin-header-live-clock__date">{{ liveClockDate }}</span>
        </div>

        <el-dropdown trigger="click" placement="bottom-end" popper-class="okfood-user-account-dropdown" @command="onUserMenuCommand">
          <button type="button" class="admin-user-menu-trigger" aria-haspopup="menu" aria-label="账户菜单">
            <span class="admin-user-avatar" aria-hidden="true">{{ adminNavbarAvatarChar }}</span>
            <span class="admin-user-name">{{ adminNavbarDisplayName }}</span>
            <ChevronDown class="admin-user-menu-chevron" :size="14" stroke-width="2.25" aria-hidden="true" />
          </button>
          <template #dropdown>
            <el-dropdown-menu>
              <!-- 主题色：同一面板内三级项（缩进），不再使用嵌套 ElDropdown 侧向浮层 -->
              <el-dropdown-item disabled class="okfood-user-menu-theme-group-label">
                主题色
              </el-dropdown-item>
              <el-dropdown-item
                v-for="opt in ADMIN_THEME_MENU_OPTIONS"
                :key="opt.value"
                :command="opt.value"
                class="okfood-user-menu-theme-sublink"
                :class="{ 'okfood-user-menu-theme-sublink--active': activeAdminTheme === opt.value }"
              >
                <span class="okfood-user-menu-theme-swatch" :style="{ background: opt.swatch }" aria-hidden="true" />
                {{ opt.label }}
              </el-dropdown-item>
              <el-dropdown-item command="logout" divided class="okfood-user-menu-footer-link">
                退出登录
              </el-dropdown-item>
            </el-dropdown-menu>
          </template>
        </el-dropdown>
      </div>
    </header>

    <button
      v-if="isNarrowScreen && mobileMenuOpen"
      type="button"
      class="mobile-nav-scrim"
      aria-label="关闭菜单"
      @click="closeMobileMenu"
    />

    <aside class="sidebar" :class="{ 'sidebar--collapsed': sidebarCollapsed && !isNarrowScreen }">
      <div v-if="isNarrowScreen" class="mobile-nav-sheet-head">
        <strong>去哪个模块</strong>
        <button type="button" @click="closeMobileMenu">关闭</button>
      </div>
      <el-menu
        ref="sidebarMenuRef"
        :key="adminKind"
        class="sidebar-menu"
        :default-active="activeMenuPath"
        :collapse="sidebarCollapsed && !isNarrowScreen"
        router
        :ellipsis="false"
        popper-class="okfood-sidebar-menu-popup"
        background-color="transparent"
        @select="onSidebarMenuSelect"
      >
        <el-menu-item v-if="showFullAdminMenus" index="/dashboard">
          <!-- 外层必须用 div：el-menu--collapse 会把 >span 设为 width:0 隐藏，连图标一起没了 -->
          <div class="menu-item-inner">
            <OkfoodNavFruitIcon fruit="blueberry" title="蓝莓 · 营业概览" />
            <span class="menu-item-label">营业概览</span>
          </div>
        </el-menu-item>
        <el-menu-item v-if="showFullAdminMenus" index="/users">
          <div class="menu-item-inner">
            <OkfoodNavFruitIcon fruit="pomegranate" title="石榴 · 会员档案" />
            <span class="menu-item-label">会员档案</span>
          </div>
        </el-menu-item>
        <el-menu-item v-if="showFullAdminMenus" index="/card-orders">
          <div class="menu-item-inner">
            <OkfoodNavFruitIcon fruit="cherry" title="樱桃 · 开卡工单" />
            <span class="menu-item-label">开卡工单</span>
          </div>
        </el-menu-item>
        <el-sub-menu v-if="showFullAdminMenus" index="sub-orders">
          <template #title>
            <div class="menu-item-inner">
              <OkfoodNavFruitIcon fruit="banana" title="香蕉 · 订单管理" />
              <span class="menu-item-label">订单管理</span>
            </div>
          </template>
          <el-menu-item index="/orders/single-meal">零售订单</el-menu-item>
          <el-menu-item index="/orders/mall">商城订单</el-menu-item>
          <el-menu-item index="/orders/pick-board">备货看板</el-menu-item>
          <el-menu-item index="/orders/card-pack">卡包订单</el-menu-item>
        </el-sub-menu>
        <el-sub-menu index="sub-delivery">
          <template #title>
            <div class="menu-item-inner">
              <OkfoodNavFruitIcon fruit="pitaya" title="火龙果 · 配送管理" />
              <span class="menu-item-label">配送管理</span>
            </div>
          </template>
          <el-menu-item v-if="showFullAdminMenus" index="/delivery">配送大表</el-menu-item>
          <el-menu-item index="/delivery-range-check">配送资质检验</el-menu-item>
          <el-menu-item index="/delivery-sf-orders">顺丰订单监控</el-menu-item>
          <el-menu-item index="/regions">配送区域管理</el-menu-item>
          <el-menu-item index="/couriers">配送员管理</el-menu-item>
        </el-sub-menu>

        <el-sub-menu v-if="showFullAdminMenus" index="sub-stats">
          <template #title>
            <div class="menu-item-inner">
              <OkfoodNavFruitIcon fruit="pear" title="梨 · 数据统计" />
              <span class="menu-item-label">数据统计</span>
            </div>
          </template>
          <el-menu-item index="/stats/members">会员统计</el-menu-item>
          <el-menu-item v-if="showOwnerAdminMenus" index="/stats/finance">财务统计</el-menu-item>
        </el-sub-menu>

        <el-sub-menu v-if="showFullAdminMenus" index="sub-menu-mgmt">
          <template #title>
            <div class="menu-item-inner">
              <OkfoodNavFruitIcon fruit="apple" title="苹果 · 菜单管理" />
              <span class="menu-item-label">菜单管理</span>
            </div>
          </template>
          <el-menu-item index="/menu">菜品管理</el-menu-item>
          <el-menu-item index="/menu/drinks">饮品管理</el-menu-item>
          <el-menu-item index="/menu/staples">主食管理</el-menu-item>
          <el-menu-item index="/weekly-menu">本周菜单</el-menu-item>
          <el-menu-item index="/menu/retail-catalog">普通商品管理</el-menu-item>
        </el-sub-menu>

        <el-sub-menu v-if="showFullAdminMenus" index="sub-packaging">
          <template #title>
            <div class="menu-item-inner">
              <OkfoodNavFruitIcon fruit="orange" title="橘子 · 库存管理" />
              <span class="menu-item-label">库存管理</span>
            </div>
          </template>
          <el-menu-item index="/packaging/skus">库存品类管理</el-menu-item>
          <el-menu-item index="/packaging/purchase-notes">采购资料</el-menu-item>
          <el-menu-item index="/packaging/dish-boxes">菜品用盒</el-menu-item>
          <el-menu-item index="/packaging/standard">每份标配</el-menu-item>
          <el-menu-item index="/packaging/stock">库存结存</el-menu-item>
          <el-menu-item index="/packaging/ledger">库存流水</el-menu-item>
          <el-menu-item index="/packaging/stocktake">库存校对</el-menu-item>
        </el-sub-menu>

        <el-sub-menu v-if="showFullAdminMenus" index="sub-marketing">
          <template #title>
            <div class="menu-item-inner">
              <OkfoodNavFruitIcon fruit="bayberry" title="杨梅 · 小程序营销" />
              <span class="menu-item-label">小程序营销</span>
            </div>
          </template>
          <el-menu-item index="/marketing/home-banners">首页 Banner</el-menu-item>
          <el-menu-item index="/marketing/entry-poster">进入弹窗海报</el-menu-item>
          <el-menu-item index="/marketing/menu-poster">菜单页弹窗海报</el-menu-item>
          <el-menu-item index="/marketing/coupon-templates">优惠券管理</el-menu-item>
          <el-menu-item index="/marketing/member-coupons">优惠券发放</el-menu-item>
          <el-menu-item index="/marketing/gift-coupons">礼品券管理</el-menu-item>
          <el-menu-item index="/marketing/douyin-products">抖音商品设置</el-menu-item>
          <el-menu-item index="/marketing/douyin-redemptions">核销记录查询</el-menu-item>
        </el-sub-menu>

        <el-sub-menu v-if="showOwnerAdminMenus || showSystemAdminMenus" index="sub-system">
          <template #title>
            <div class="menu-item-inner">
              <OkfoodNavFruitIcon fruit="mangosteen" title="山竹 · 系统管理" />
              <span class="menu-item-label">系统管理</span>
            </div>
          </template>
          <el-menu-item v-if="showSystemAdminMenus" index="/system/tenants">租户管理</el-menu-item>
          <el-menu-item v-if="showOwnerAdminMenus" index="/store-config">门店配置</el-menu-item>
          <el-menu-item v-if="showOwnerAdminMenus" index="/system/printers">打印机管理</el-menu-item>
          <el-menu-item v-if="showOwnerAdminMenus" index="/system/print-settings">打印设置</el-menu-item>
          <el-menu-item v-if="showOwnerAdminMenus" index="/system/membership-templates">会员卡管理</el-menu-item>
          <el-menu-item v-if="showOwnerAdminMenus" index="/system/dish-categories">菜品分类</el-menu-item>
        </el-sub-menu>
      </el-menu>
    </aside>

    <main class="main-body">
      <!-- Teleport：须始终在 DOM（v-show）；与顶栏分离后单独成行 -->
      <div
        v-show="isDeliveryPage"
        id="delivery-header-toolbar"
        class="admin-delivery-toolbar-host"
        :aria-hidden="!isDeliveryPage"
        aria-label="配送大表筛选与操作"
      />

      <div class="main-body__router-host">
        <el-alert
          v-if="showTenantRenewBanner"
          class="tenant-renew-banner"
          type="warning"
          :closable="false"
          show-icon
          :title="tenantRenewBannerText"
        />
        <router-view v-slot="{ Component, route: viewRoute }">
          <keep-alive :include="keepAliveInclude" :max="ADMIN_TABS_MAX_CACHE">
            <component :is="Component" :key="viewRoute.name" />
          </keep-alive>
        </router-view>
      </div>
    </main>

    <el-dialog
      v-model="pendingMealUnitsDialogVisible"
      title="明日份数落库失败"
      width="480px"
      append-to-body
      destroy-on-close
    >
      <div v-loading="pendingMealUnitsLoading">
        <el-alert
          type="warning"
          :closable="false"
          show-icon
          title="00:01 没有把预约份数写成当天生效份数。不处理的话，今日备餐仍按旧份数。"
        />
        <p v-if="isDeliveryOnly" class="pending-meal-units-dialog__hint">
          当前是配送账号，不能落库。请让店主或客服打开这条消息并执行。
        </p>
        <template v-else>
          <p class="pending-meal-units-dialog__counts">
            午餐待落库 {{ pendingMealUnitsStatus.lunch_pending }} 人，晚餐待落库 {{ pendingMealUnitsStatus.dinner_pending }} 人。
          </p>
          <el-alert
            v-if="pendingMealUnitsStatus.warning"
            type="error"
            :closable="false"
            show-icon
            :title="pendingMealUnitsStatus.warning"
          />
        </template>
      </div>
      <template #footer>
        <el-button @click="pendingMealUnitsDialogVisible = false">关闭</el-button>
        <el-button
          v-if="!isDeliveryOnly"
          type="primary"
          :loading="pendingMealUnitsApplying"
          :disabled="pendingMealUnitsLoading || (pendingMealUnitsStatus.lunch_pending + pendingMealUnitsStatus.dinner_pending) <= 0"
          @click="submitPendingMealUnitsApply"
        >
          立即落库
        </el-button>
      </template>
    </el-dialog>
  </div>
</template>

<style scoped>
.pending-meal-units-dialog__hint,
.pending-meal-units-dialog__counts {
  margin: 12px 0 0;
  font-size: 14px;
  line-height: 1.6;
  color: #334155;
}

.pending-meal-units-dialog__counts + .el-alert {
  margin-top: 12px;
}
</style>
