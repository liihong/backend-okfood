import { createRouter, createWebHistory } from 'vue-router'
import {
  hydrateTokenFromStorage,
  adminAccessToken,
  adminKind,
  registerAdminRouter,
} from '../admin/core.js'

const LoginView = () => import('../views/LoginView.vue')
const PublicDishCatalogView = () => import('../views/PublicDishCatalogView.vue')
const AdminLayout = () => import('../layouts/AdminLayout.vue')
const DashboardView = () => import('../views/DashboardView.vue')
const MembersView = () => import('../views/MembersView.vue')
const DeliveryView = () => import('../views/DeliveryView.vue')
const RegionsView = () => import('../views/RegionsView.vue')
const CouriersView = () => import('../views/CouriersView.vue')
const FinanceView = () => import('../views/FinanceView.vue')
const MemberStatsView = () => import('../views/MemberStatsView.vue')
const MenuView = () => import('../views/MenuView.vue')
const DrinksView = () => import('../views/DrinksView.vue')
const StaplesView = () => import('../views/StaplesView.vue')
const WeeklyMenuView = () => import('../views/WeeklyMenuView.vue')
const CardOrdersView = () => import('../views/CardOrdersView.vue')
const SingleMealOrdersView = () => import('../views/orders/single-meal/SingleMealOrdersView.vue')
const MallOrdersView = () => import('../views/orders/mall/MallOrdersView.vue')
const PickBoardView = () => import('../views/orders/pick-board/PickBoardView.vue')
const CardPackOrdersView = () => import('../views/orders/card-pack/CardPackOrdersView.vue')
const StoreConfigView = () => import('../views/StoreConfigView.vue')
const PrinterManageView = () => import('../views/print/PrinterManageView.vue')
const PrintSettingsView = () => import('../views/print/PrintSettingsView.vue')
const SfOrdersMonitorView = () => import('../views/SfOrdersMonitorView.vue')
const DeliveryGeoMapView = () => import('../views/DeliveryGeoMapView.vue')
const TenantsView = () => import('../views/TenantsView.vue')
const TenantMiniBrandPage = () => import('../views/tenants/mini-program/TenantBrandPage.vue')
const TenantMiniAuthorizerPage = () => import('../views/tenants/mini-program/TenantAuthorizerPage.vue')
const TenantMiniPublishPage = () => import('../views/tenants/mini-program/TenantPublishPage.vue')
const MembershipTemplatesView = () => import('../views/MembershipTemplatesView.vue')
const RetailCatalogView = () => import('../views/RetailCatalogView.vue')
const DishCategoriesView = () => import('../views/DishCategoriesView.vue')
const DeliveryRangeCheckView = () => import('../views/DeliveryRangeCheckView.vue')
const CouponTemplatesView = () => import('../views/marketing/CouponTemplatesView.vue')
const HomeBannersView = () => import('../views/marketing/HomeBannersView.vue')
const EntryPosterView = () => import('../views/marketing/EntryPosterView.vue')
const MenuPagePosterView = () => import('../views/marketing/MenuPagePosterView.vue')
const MemberCouponGrantsView = () => import('../views/marketing/MemberCouponGrantsView.vue')
const GiftCouponsView = () => import('../views/marketing/GiftCouponsView.vue')
const DouyinProductMappingsView = () => import('../views/marketing/douyin/DouyinProductMappingsView.vue')
const DouyinRedemptionsView = () => import('../views/marketing/douyin/DouyinRedemptionsView.vue')
const PackagingSkuView = () => import('../views/packaging/PackagingSkuView.vue')
const PurchaseNotesView = () => import('../views/packaging/PurchaseNotesView.vue')
const PackagingDishRecipeView = () => import('../views/packaging/PackagingDishRecipeView.vue')
const PackagingStandardView = () => import('../views/packaging/PackagingStandardView.vue')
const PackagingStockView = () => import('../views/packaging/PackagingStockView.vue')
const PackagingLedgerView = () => import('../views/packaging/PackagingLedgerView.vue')
const PackagingStocktakeView = () => import('../views/packaging/PackagingStocktakeView.vue')

const router = createRouter({
  history: createWebHistory(import.meta.env.BASE_URL),
  routes: [
    {
      path: '/login',
      name: 'login',
      component: LoginView,
      meta: { guest: true },
    },
    {
      // 对外公开菜品库展示（无需登录）；?store_id=1
      path: '/dish-catalog',
      name: 'public-dish-catalog',
      component: PublicDishCatalogView,
      meta: { public: true },
    },
    {
      path: '/',
      component: AdminLayout,
      meta: { requiresAuth: true },
      children: [
        {
          path: '',
          redirect: () => {
            hydrateTokenFromStorage()
            if (adminKind.value === 'delivery') return { name: 'regions' }
            if (adminKind.value === 'system') return { name: 'system-tenants' }
            return { name: 'dashboard' }
          },
        },
        {
          path: 'dashboard',
          name: 'dashboard',
          component: DashboardView,
          meta: {
            title: '今日营业概览',
            pageSubtitle: '总览今日与明日备餐、请假与当日已过期份数，以及片区会员覆盖分布',
            hidePageTitle: true,
            fullAdminOnly: true,
          },
        },
        {
          path: 'users',
          name: 'users',
          component: MembersView,
          meta: {
            title: '会员档案库',
            pageSubtitle: '检索、导出与维护会员资料、套餐周期、配送地址及业务状态',
            fullAdminOnly: true,
          },
        },
        {
          path: 'card-orders',
          name: 'card-orders',
          component: CardOrdersView,
          meta: {
            title: '开卡工单',
            pageSubtitle: '新建与跟踪线下/微信开卡，管理缴费、入账同步与起送日期',
            fullAdminOnly: true,
          },
        },
        {
          path: 'orders',
          redirect: (to) => {
            const tab = String(to.query.tab || '').trim()
            const dateQuery = to.query.delivery_date ? { delivery_date: to.query.delivery_date } : {}
            if (tab === 'retail') return { name: 'orders-mall', query: dateQuery }
            if (tab === 'mall' || tab === 'card_pack') return { name: 'orders-card-pack', query: dateQuery }
            return { name: 'orders-single-meal', query: dateQuery }
          },
        },
        {
          path: 'orders/single-meal',
          name: 'orders-single-meal',
          component: SingleMealOrdersView,
          meta: {
            title: '零售订单',
            pageSubtitle: '按供餐日查看单次零售订单，支持推单、派单与履约同步',
            fullAdminOnly: true,
          },
        },
        {
          path: 'orders/mall',
          name: 'orders-mall',
          component: MallOrdersView,
          meta: {
            title: '商城订单',
            pageSubtitle: '按下单日查看普通商品订单，支持配送与退款',
            fullAdminOnly: true,
          },
        },
        {
          path: 'orders/pick-board',
          name: 'orders-pick-board',
          component: PickBoardView,
          meta: {
            title: '备货看板',
            pageSubtitle: '按商品分类查看已接单、待发货的口味盒数',
            fullAdminOnly: true,
          },
        },
        {
          path: 'orders/card-pack',
          name: 'orders-card-pack',
          component: CardPackOrdersView,
          meta: {
            title: '卡包订单',
            pageSubtitle: '按下单日查看小程序在线购卡记录，支持退款',
            fullAdminOnly: true,
          },
        },
        {
          path: 'delivery',
          name: 'delivery',
          component: DeliveryView,
          meta: {
            title: '智能配送大表',
            pageSubtitle: '精细化管理每日配餐、自提、请假及顺丰履约调度',
            fullAdminOnly: true,
          },
        },
        { path: 'regions', name: 'regions', component: RegionsView, meta: { title: '配送区域管理' } },
        {
          path: 'delivery-range-check',
          name: 'delivery-range-check',
          component: DeliveryRangeCheckView,
          meta: {
            title: '配送资质检验',
            pageSubtitle: '依据配送区域多边形判断是否在服务范围内（不含第三方承运口径）',
          },
        },
        { path: 'couriers', name: 'couriers', component: CouriersView, meta: { title: '配送员管理' } },
        {
          path: 'delivery-sf-orders',
          name: 'delivery-sf-orders',
          component: SfOrdersMonitorView,
          meta: { title: '顺丰订单监控' },
        },
        {
          path: 'delivery-geo-map',
          name: 'delivery-geo-map',
          component: DeliveryGeoMapView,
          meta: {
            title: '实时地理分布',
            pageSubtitle: '会员分布与送达状态地图（预留页面，侧栏暂不展示入口）',
            fullAdminOnly: true,
            hidePageTitle: true,
          },
        },
        {
          path: 'stats/members',
          name: 'stats-members',
          component: MemberStatsView,
          meta: {
            title: '会员统计',
            pageSubtitle: '周/月/次卡档案库总览、套餐结构、续卡率与运营状态分布',
            fullAdminOnly: true,
            hidePageTitle: true,
          },
        },
        {
          path: 'stats/finance',
          name: 'stats-finance',
          component: FinanceView,
          meta: { title: '财务统计', ownerAdminOnly: true, hidePageTitle: true },
        },
        {
          path: 'finance',
          redirect: { name: 'stats-finance' },
        },
        {
          path: 'menu',
          name: 'menu',
          component: MenuView,
          meta: { title: '菜品管理', fullAdminOnly: true },
        },
        {
          path: 'menu/drinks',
          name: 'menu-drinks',
          component: DrinksView,
          meta: { title: '饮品管理', fullAdminOnly: true },
        },
        {
          path: 'menu/staples',
          name: 'menu-staples',
          component: StaplesView,
          meta: { title: '主食管理', fullAdminOnly: true },
        },
        {
          path: 'weekly-menu',
          name: 'weekly-menu',
          component: WeeklyMenuView,
          meta: { title: '本周菜单', fullAdminOnly: true, hidePageTitle: true },
        },
        {
          path: 'packaging/skus',
          name: 'packaging-skus',
          component: PackagingSkuView,
          meta: { title: '库存品类管理', fullAdminOnly: true },
        },
        {
          path: 'packaging/purchase-notes',
          name: 'packaging-purchase-notes',
          component: PurchaseNotesView,
          meta: { title: '采购资料', fullAdminOnly: true },
        },
        {
          path: 'packaging/dish-boxes',
          name: 'packaging-dish-boxes',
          component: PackagingDishRecipeView,
          meta: { title: '菜品用盒', fullAdminOnly: true },
        },
        {
          path: 'packaging/standard',
          name: 'packaging-standard',
          component: PackagingStandardView,
          meta: { title: '每份标配', fullAdminOnly: true },
        },
        {
          path: 'packaging/stock',
          name: 'packaging-stock',
          component: PackagingStockView,
          meta: { title: '库存结存', fullAdminOnly: true },
        },
        {
          path: 'packaging/ledger',
          name: 'packaging-ledger',
          component: PackagingLedgerView,
          meta: { title: '库存流水', fullAdminOnly: true },
        },
        {
          path: 'packaging/stocktake',
          name: 'packaging-stocktake',
          component: PackagingStocktakeView,
          meta: { title: '库存校对', fullAdminOnly: true },
        },
        {
          path: 'menu/retail-catalog',
          name: 'menu-retail-catalog',
          component: RetailCatalogView,
          meta: { title: '普通商品管理', fullAdminOnly: true, hidePageTitle: true },
        },
        {
          path: 'menu/retail-catalog/spu/new',
          redirect: { name: 'menu-retail-catalog' },
        },
        {
          path: 'menu/retail-catalog/spu/:spuId/edit',
          redirect: { name: 'menu-retail-catalog' },
        },
        {
          path: 'marketing/home-banners',
          name: 'marketing-home-banners',
          component: HomeBannersView,
          meta: {
            title: '首页 Banner',
            pageSubtitle: '配置小程序首页轮播广告与跳转',
            supportMarketing: true,
          },
        },
        {
          path: 'marketing/entry-poster',
          name: 'marketing-entry-poster',
          component: EntryPosterView,
          meta: {
            title: '进入弹窗海报',
            pageSubtitle: '配置用户进入小程序时的提示海报',
            supportMarketing: true,
          },
        },
        {
          path: 'marketing/menu-poster',
          name: 'marketing-menu-poster',
          component: MenuPagePosterView,
          meta: {
            title: '菜单页弹窗海报',
            pageSubtitle: '配置用户进入点单菜单页时的宣传海报',
            supportMarketing: true,
          },
        },
        {
          path: 'marketing/coupon-templates',
          name: 'marketing-coupon-templates',
          component: CouponTemplatesView,
          meta: {
            title: '优惠券管理',
            pageSubtitle: '配置小程序代金券券种与适用范围',
            supportMarketing: true,
          },
        },
        {
          path: 'marketing/member-coupons',
          name: 'marketing-member-coupons',
          component: MemberCouponGrantsView,
          meta: {
            title: '优惠券发放',
            pageSubtitle: '向会员发放优惠券并管理记录',
            supportMarketing: true,
          },
        },
        {
          path: 'marketing/gift-coupons',
          name: 'marketing-gift-coupons',
          component: GiftCouponsView,
          meta: {
            title: '礼品券管理',
            pageSubtitle: '按开卡入账日圈月卡/季卡发放跟餐礼品券',
            supportMarketing: true,
          },
        },
        {
          path: 'marketing/douyin-products',
          name: 'marketing-douyin-products',
          component: DouyinProductMappingsView,
          meta: {
            title: '抖音商品设置',
            pageSubtitle: '配置抖音团购商品与本地权益映射',
            supportMarketing: true,
          },
        },
        {
          path: 'marketing/douyin-redemptions',
          name: 'marketing-douyin-redemptions',
          component: DouyinRedemptionsView,
          meta: {
            title: '核销记录查询',
            pageSubtitle: '抖音券验券兑换流水',
            supportMarketing: true,
          },
        },
        {
          path: 'store-config',
          name: 'store-config',
          component: StoreConfigView,
          meta: { title: '门店配置', ownerAdminOnly: true },
        },
        {
          path: 'system/printers',
          name: 'system-printers',
          component: PrinterManageView,
          meta: { title: '打印机管理', ownerAdminOnly: true },
        },
        {
          path: 'system/print-settings',
          name: 'system-print-settings',
          component: PrintSettingsView,
          meta: { title: '打印设置', ownerAdminOnly: true },
        },
        {
          path: 'system/tenants',
          name: 'system-tenants',
          component: TenantsView,
          meta: { title: '租户管理', systemAdminOnly: true },
        },
        {
          path: 'system/tenants/:tenantId/mini-program/brand',
          name: 'tenant-mini-brand',
          component: TenantMiniBrandPage,
          meta: { title: '小程序 · 品牌', systemAdminOnly: true, hidePageTitle: true },
        },
        {
          path: 'system/tenants/:tenantId/mini-program/authorizer',
          name: 'tenant-mini-authorizer',
          component: TenantMiniAuthorizerPage,
          meta: { title: '小程序 · 授权', systemAdminOnly: true, hidePageTitle: true },
        },
        {
          path: 'system/tenants/:tenantId/mini-program/publish',
          name: 'tenant-mini-publish',
          component: TenantMiniPublishPage,
          meta: { title: '小程序 · 发布', systemAdminOnly: true, hidePageTitle: true },
        },
        {
          path: 'system/membership-templates',
          name: 'system-membership-templates',
          component: MembershipTemplatesView,
          meta: { title: '会员卡管理', ownerAdminOnly: true, hidePageTitle: true },
        },
        {
          path: 'system/dish-categories',
          name: 'system-dish-categories',
          component: DishCategoriesView,
          meta: { title: '菜品分类', ownerAdminOnly: true, hidePageTitle: true },
        },
      ],
    },
  ],
})

registerAdminRouter(router)

router.beforeEach((to) => {
  hydrateTokenFromStorage()
  const hasToken = Boolean(String(adminAccessToken.value || '').trim())
  // 公开展示页：不要求登录，也不因已登录而踢回工作台
  if (to.matched.some((record) => record.meta.public)) {
    return true
  }
  if (to.meta.requiresAuth && !hasToken) {
    return { name: 'login', query: { redirect: to.fullPath } }
  }
  if (to.name === 'login' && hasToken) {
    if (adminKind.value === 'delivery') return { name: 'regions' }
    if (adminKind.value === 'system') return { name: 'system-tenants' }
    return { name: 'dashboard' }
  }
  const isSystemAdminRoute = to.matched.some((record) => record.meta.systemAdminOnly)
  if (hasToken && isSystemAdminRoute && adminKind.value !== 'system') {
    return { name: 'dashboard', replace: true }
  }
  if (hasToken && adminKind.value === 'system' && !isSystemAdminRoute) {
    return { name: 'system-tenants', replace: true }
  }
  const isOwnerAdminRoute = to.matched.some((record) => record.meta.ownerAdminOnly)
  if (hasToken && isOwnerAdminRoute) {
    if (adminKind.value === 'delivery') {
      return { name: 'regions', replace: true }
    }
    if (adminKind.value === 'support') {
      return { name: 'dashboard', replace: true }
    }
  }
  /** 营业工作台（含小程序营销）：店主与客服可进，仅配送专员拦截 */
  const isStaffWorkbenchRoute = to.matched.some(
    (record) => record.meta.fullAdminOnly || record.meta.supportMarketing,
  )
  if (hasToken && isStaffWorkbenchRoute && adminKind.value === 'delivery') {
    return { name: 'regions', replace: true }
  }
  return true
})

export default router
