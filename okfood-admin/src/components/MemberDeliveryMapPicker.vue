<script setup>
/**
 * 会员配送选点：高德搜索 / 点击地图 / 拖标记，并回写地图定位文案（GCJ-02）。
 */
import { ref, watch, onMounted, onUnmounted, nextTick } from 'vue'
import { loadAmapOnce } from '../utils/amapLoader.js'
import { apiJson } from '../admin/core.js'

/** 门店未配置坐标时的兜底中心（新乡） */
const XINXIANG_CENTER = [113.9268, 35.303]
const FALLBACK_MAP_ZOOM = 12
const STORE_MAP_ZOOM = 14
const FALLBACK_SEARCH_CITY = '新乡市'

function memberPickPinIconDataUrl() {
  const svg =
    '<svg xmlns="http://www.w3.org/2000/svg" width="38" height="46" viewBox="0 0 38 46">' +
    '<path fill="#0e5a44" stroke="#ffffff" stroke-width="2.2" stroke-linejoin="round" ' +
    'd="M19 3C11.8 3 6 8.5 6 15.2c0 7.2 11.2 23.5 13 25.8 1.8-2.3 13-18.6 13-25.8C32 8.5 26.2 3 19 3z"/>' +
    '<text x="19" y="19" text-anchor="middle" fill="#ffffff" font-size="11" font-weight="700" ' +
    "font-family=\"system-ui,-apple-system,'PingFang SC','Microsoft YaHei',sans-serif\">配</text></svg>"
  return `data:image/svg+xml;charset=UTF-8,${encodeURIComponent(svg)}`
}

function markerOptions(AMap, lng, lat) {
  const W = 38
  const H = 46
  return {
    position: [lng, lat],
    draggable: true,
    cursor: 'move',
    title: '配送位置（可拖动）',
    icon: new AMap.Icon({
      size: new AMap.Size(W, H),
      image: memberPickPinIconDataUrl(),
      imageSize: new AMap.Size(W, H),
    }),
    anchor: 'bottom-center',
  }
}

const props = defineProps({
  lngStr: { type: String, default: '' },
  latStr: { type: String, default: '' },
  mapLocationText: { type: String, default: '' },
  /** 页内多处地图时设为唯一 id，避免搜索框冲突 */
  searchInputId: { type: String, default: 'card-order-delivery-amap-search' },
})

const emit = defineEmits(['update:lngStr', 'update:latStr', 'update:mapLocationText', 'warn'])

const amapKey = String(import.meta.env.VITE_AMAP_KEY || '').trim()
const amapSecurity = String(import.meta.env.VITE_AMAP_SECURITY_CODE || '').trim()

const mapEl = ref(null)
const searchKeyword = ref('')

let map = null
let marker = null
let placeSearch = null
let autoComplete = null
let geocoder = null
/** @type {ResizeObserver | null} */
let resizeObs = null
/** @type {IntersectionObserver | null} */
let visibleObs = null
/** 门店 GCJ-02 锚点（来自门店配置） */
let storeAnchor = null
/** 高德 POI/联想搜索限定城市（由门店坐标逆地理得出） */
let mapSearchCity = FALLBACK_SEARCH_CITY

async function loadStoreAnchorFromConfig() {
  storeAnchor = null
  try {
    const cfg = await apiJson('/api/admin/store-config', {}, { auth: true })
    const lng = cfg?.store_lng != null ? Number(cfg.store_lng) : NaN
    const lat = cfg?.store_lat != null ? Number(cfg.store_lat) : NaN
    if (Number.isFinite(lng) && Number.isFinite(lat)) {
      storeAnchor = { lng, lat }
    }
  } catch {
    storeAnchor = null
  }
}

function cityNameFromRegeocode(regeocode) {
  if (!regeocode || typeof regeocode !== 'object') return ''
  const ac = regeocode.addressComponent || {}
  const pick = (v) => {
    if (typeof v === 'string' && v.trim()) return v.trim()
    if (Array.isArray(v) && v.length && String(v[0]).trim()) return String(v[0]).trim()
    return ''
  }
  return pick(ac.city) || pick(ac.province) || ''
}

function geocodeCityName(lng, lat) {
  return new Promise((resolve) => {
    if (!geocoder || !Number.isFinite(lng) || !Number.isFinite(lat)) {
      resolve('')
      return
    }
    geocoder.getAddress([lng, lat], (status, result) => {
      if (status !== 'complete' || !result?.regeocode) {
        resolve('')
        return
      }
      resolve(cityNameFromRegeocode(result.regeocode))
    })
  })
}

function defaultMapCenter(hasPoint, lng, lat) {
  if (hasPoint) return [lng, lat]
  if (storeAnchor) return [storeAnchor.lng, storeAnchor.lat]
  return [...XINXIANG_CENTER]
}

function defaultMapZoom(hasPoint) {
  if (hasPoint) return 16
  return storeAnchor ? STORE_MAP_ZOOM : FALLBACK_MAP_ZOOM
}

/** 弹窗动画 / display:none 切换后容器才有尺寸，需多次 resize 才能出图 */
function scheduleMapResize() {
  if (!map) return
  const run = () => {
    try {
      map.resize?.()
    } catch {
      /* ignore */
    }
  }
  requestAnimationFrame(() => {
    run()
    requestAnimationFrame(run)
  })
  for (const ms of [80, 200, 400, 700]) {
    setTimeout(run, ms)
  }
}

function parseCoord(s) {
  const n = Number(String(s ?? '').trim())
  return Number.isFinite(n) ? n : NaN
}

function formatCoord(n) {
  return String(Math.round(Number(n) * 1e6) / 1e6)
}

/** 只作为「地点信息」后缀提交：小区/POI 名称。省市区由服务端逆地理合并，勿含道路路口长描述。 */
function poiToLocationSuffix(poi) {
  if (!poi) return ''
  return String(poi.name || '').trim().slice(0, 500)
}

function regeocodeToLocationSuffix(regeocode) {
  if (!regeocode || typeof regeocode !== 'object') return ''
  const ac = regeocode.addressComponent || {}
  const pickNeighborhood = () => {
    const n = ac.neighborhood
    if (typeof n === 'string' && n.trim()) return n.trim()
    if (n && typeof n === 'object' && n.name) return String(n.name).trim()
    return ''
  }
  const pickBuilding = () => {
    const b = ac.building
    if (typeof b === 'string' && b.trim()) return b.trim()
    if (b && typeof b === 'object' && b.name) return String(b.name).trim()
    return ''
  }
  let place = pickNeighborhood() || pickBuilding()
  if (!place && Array.isArray(regeocode.pois) && regeocode.pois.length) {
    place = String(regeocode.pois[0].name || '').trim()
  }
  if (!place && Array.isArray(regeocode.aois) && regeocode.aois.length) {
    place = String(regeocode.aois[0].name || '').trim()
  }
  if (!place && ac.township) {
    place = String(ac.township).trim()
  }
  return place.slice(0, 500)
}

function applyPick(lng, lat, mapText) {
  if (!Number.isFinite(lng) || !Number.isFinite(lat)) return
  emit('update:lngStr', formatCoord(lng))
  emit('update:latStr', formatCoord(lat))
  if (mapText != null && String(mapText).trim()) {
    emit('update:mapLocationText', String(mapText).trim().slice(0, 500))
  }
}

function reverseGeocodeToText(lng, lat) {
  if (!geocoder || !Number.isFinite(lng) || !Number.isFinite(lat)) return
  geocoder.getAddress([lng, lat], (status, result) => {
    if (status !== 'complete' || !result?.regeocode) return
    const t = regeocodeToLocationSuffix(result.regeocode)
    if (t) emit('update:mapLocationText', t)
  })
}

function bindMarkerDragEnd(m) {
  m.on('dragend', () => {
    const p = m.getPosition()
    const lng = p.getLng()
    const lat = p.getLat()
    emit('update:lngStr', formatCoord(lng))
    emit('update:latStr', formatCoord(lat))
    reverseGeocodeToText(lng, lat)
  })
}

/** 高德 AutoComplete 必须绑原生 input；弹窗内偶发晚于地图挂载 */
async function resolveNativeSearchInput(maxTries = 8) {
  for (let i = 0; i < maxTries; i += 1) {
    await nextTick()
    const el = document.getElementById(props.searchInputId)
    if (el) {
      if (el.tagName === 'INPUT' || el.tagName === 'TEXTAREA') return el
      const inner = el.querySelector('input, textarea')
      if (inner) return inner
    }
    if (i < maxTries - 1) {
      await new Promise((r) => setTimeout(r, 40))
    }
  }
  return null
}

function nativeSearchInput() {
  const el = document.getElementById(props.searchInputId)
  if (!el) return null
  if (el.tagName === 'INPUT' || el.tagName === 'TEXTAREA') return el
  return el.querySelector('input, textarea')
}

function coordsOf(loc) {
  if (!loc) return null
  const lng = typeof loc.getLng === 'function' ? Number(loc.getLng()) : Number(loc.lng)
  const lat = typeof loc.getLat === 'function' ? Number(loc.getLat()) : Number(loc.lat)
  if (!Number.isFinite(lng) || !Number.isFinite(lat)) return null
  return { lng, lat }
}

function syncMarkerFromProps() {
  if (!map) return
  const AMap = window.AMap
  if (!AMap) return
  const lng = parseCoord(props.lngStr)
  const lat = parseCoord(props.latStr)
  if (!Number.isFinite(lng) || !Number.isFinite(lat)) {
    if (marker) {
      try {
        map.remove(marker)
      } catch {
        /* ignore */
      }
      marker = null
    }
    return
  }
  if (!marker) {
    marker = new AMap.Marker(markerOptions(AMap, lng, lat))
    bindMarkerDragEnd(marker)
    map.add(marker)
  } else {
    marker.setPosition([lng, lat])
  }
}

async function initMap() {
  if (!amapKey || !mapEl.value) return
  resizeObs?.disconnect()
  resizeObs = null

  await loadStoreAnchorFromConfig()

  const AMap = await loadAmapOnce(amapKey, amapSecurity, [])
  await new Promise((resolve) => {
    AMap.plugin(['AMap.PlaceSearch', 'AMap.AutoComplete', 'AMap.Geocoder'], () => resolve())
  })

  geocoder = new AMap.Geocoder({ city: '全国', radius: 300, extensions: 'all' })

  mapSearchCity = FALLBACK_SEARCH_CITY
  if (storeAnchor) {
    const cityFromStore = await geocodeCityName(storeAnchor.lng, storeAnchor.lat)
    if (cityFromStore) mapSearchCity = cityFromStore
  }

  if (map) {
    try {
      map.destroy()
    } catch {
      /* ignore */
    }
    map = null
    marker = null
  }
  autoComplete = null

  const lng = parseCoord(props.lngStr)
  const lat = parseCoord(props.latStr)
  const hasPoint = Number.isFinite(lng) && Number.isFinite(lat)
  const center = defaultMapCenter(hasPoint, lng, lat)

  map = new AMap.Map(mapEl.value, {
    zoom: defaultMapZoom(hasPoint),
    center,
    viewMode: '2D',
    mapStyle: 'amap://styles/normal',
  })

  map.on('click', (e) => {
    const { lng, lat } = e.lnglat
    applyPick(lng, lat, null)
    reverseGeocodeToText(lng, lat)
    if (!marker) {
      marker = new AMap.Marker(markerOptions(AMap, lng, lat))
      bindMarkerDragEnd(marker)
      map.add(marker)
    } else {
      marker.setPosition([lng, lat])
    }
  })

  if (hasPoint) {
    marker = new AMap.Marker(markerOptions(AMap, lng, lat))
    bindMarkerDragEnd(marker)
    map.add(marker)
  }

  const searchCity = mapSearchCity || FALLBACK_SEARCH_CITY
  placeSearch = new AMap.PlaceSearch({
    city: searchCity,
    citylimit: true,
    pageSize: 10,
    pageIndex: 1,
    extensions: 'all',
  })

  const inputEl = await resolveNativeSearchInput()
  if (inputEl) {
    autoComplete = new AMap.AutoComplete({
      input: inputEl,
      city: searchCity,
      citylimit: true,
      datatype: 'all',
    })
    autoComplete.on('select', (e) => {
      const poi = e?.poi
      if (!poi) return
      const txt = poiToLocationSuffix(poi)
      const showInInput = String(poi.name || txt || '').trim()
      if (showInInput) {
        searchKeyword.value = showInInput
        const el = nativeSearchInput()
        if (el) el.value = showInInput
      }
      let plng
      let plat
      if (poi.location) {
        const loc = poi.location
        plng = typeof loc.getLng === 'function' ? loc.getLng() : loc.lng
        plat = typeof loc.getLat === 'function' ? loc.getLat() : loc.lat
      }
      if (Number.isFinite(plng) && Number.isFinite(plat)) {
        finishSearchPick(plng, plat, txt)
        return
      }
      const pid = poi.id
      if (pid && placeSearch && typeof placeSearch.getDetails === 'function') {
        placeSearch.getDetails(pid, (status, result) => {
          const pois = result?.poiList?.pois
          if (status === 'complete' && Array.isArray(pois) && pois.length) {
            const p1 = pois[0]
            const loc = p1?.location
            if (loc) {
              const x = typeof loc.getLng === 'function' ? loc.getLng() : loc.lng
              const y = typeof loc.getLat === 'function' ? loc.getLat() : loc.lat
              const label = poiToLocationSuffix(p1) || txt
              const inputLabel = String(p1.name || label || '').trim()
              if (inputLabel) {
                searchKeyword.value = inputLabel
                const el = nativeSearchInput()
                if (el) el.value = inputLabel
              }
              finishSearchPick(x, y, label)
              return
            }
          }
          emit('warn', '该联想结果无坐标，请改关键词后点「搜索」或直接在地图上点击')
        })
        return
      }
      emit('warn', '该联想结果无坐标，请改关键词后点「搜索」或直接在地图上点击')
    })
  }

  if (typeof ResizeObserver !== 'undefined' && mapEl.value) {
    resizeObs = new ResizeObserver(() => scheduleMapResize())
    resizeObs.observe(mapEl.value)
  }

  scheduleMapResize()

  visibleObs?.disconnect()
  visibleObs = null
  if (typeof IntersectionObserver !== 'undefined' && mapEl.value) {
    visibleObs = new IntersectionObserver(
      (entries) => {
        for (const e of entries) {
          if (e.isIntersecting && e.intersectionRatio > 0) {
            scheduleMapResize()
          }
        }
      },
      { threshold: [0, 0.08, 0.25, 0.5] },
    )
    visibleObs.observe(mapEl.value)
  }
}

defineExpose({ scheduleMapResize })

function finishSearchPick(lng, lat, mapText) {
  if (!Number.isFinite(lng) || !Number.isFinite(lat) || !map) return
  if (mapText != null && String(mapText).trim()) {
    const disp = String(mapText).trim()
    searchKeyword.value = disp
    const el = nativeSearchInput()
    if (el) el.value = disp
  }
  applyPick(lng, lat, mapText || null)
  const AMap = window.AMap
  if (!marker) {
    marker = new AMap.Marker(markerOptions(AMap, lng, lat))
    bindMarkerDragEnd(marker)
    map.add(marker)
  } else {
    marker.setPosition([lng, lat])
  }
  map.setCenter([lng, lat])
  map.setZoom(16)
}

function rememberSearchLabel(label) {
  const inputLabel = String(label || '').trim()
  if (!inputLabel) return ''
  searchKeyword.value = inputLabel
  const el = nativeSearchInput()
  if (el) el.value = inputLabel
  return inputLabel
}

function warnSearchMiss() {
  emit('warn', '未搜索到地点，请换关键词或直接在地图上点击')
}

/** 关键字搜不到时，用输入提示做模糊匹配 */
function searchByTips(kw) {
  if (!autoComplete || typeof autoComplete.search !== 'function') {
    searchByGeocode(kw)
    return
  }
  autoComplete.search(kw, (status, result) => {
    const tips = status === 'complete' && Array.isArray(result?.tips) ? result.tips : []
    const tip = tips.find((row) => row && (row.location || row.id))
    if (!tip) {
      searchByGeocode(kw)
      return
    }
    const pos = coordsOf(tip.location)
    if (pos) {
      const label = rememberSearchLabel(tip.name || tip.address || kw)
      finishSearchPick(pos.lng, pos.lat, label || kw)
      return
    }
    if (tip.id && placeSearch && typeof placeSearch.getDetails === 'function') {
      placeSearch.getDetails(tip.id, (detailStatus, detail) => {
        const poi = detailStatus === 'complete' ? detail?.poiList?.pois?.[0] : null
        const detailPos = coordsOf(poi?.location)
        if (detailPos) {
          const label = rememberSearchLabel(poi?.name || tip.name || kw)
          finishSearchPick(detailPos.lng, detailPos.lat, label || kw)
          return
        }
        searchByGeocode(kw)
      })
      return
    }
    searchByGeocode(kw)
  })
}

/** 地名地理编码：支持「新一街」「小学」这类不完整关键词 */
function searchByGeocode(kw) {
  if (!geocoder || typeof geocoder.getLocation !== 'function') {
    warnSearchMiss()
    return
  }
  const cityLabel = (mapSearchCity || FALLBACK_SEARCH_CITY).trim()
  const cityStem = cityLabel.replace(/市$/, '')
  const query =
    cityStem && !kw.includes(cityStem) ? `${cityLabel}${kw}` : kw
  const accept = (status, result, allowRetry) => {
    const geo = status === 'complete' ? result?.geocodes?.[0] : null
    const pos = coordsOf(geo?.location)
    if (pos) {
      const label = rememberSearchLabel(geo.formattedAddress || kw)
      finishSearchPick(pos.lng, pos.lat, label || kw)
      return
    }
    if (allowRetry && query !== kw) {
      geocoder.getLocation(kw, (status2, result2) => accept(status2, result2, false))
      return
    }
    warnSearchMiss()
  }
  geocoder.getLocation(query, (status, result) => accept(status, result, true))
}

function runKeywordSearch() {
  const el = nativeSearchInput()
  const fromDom = el ? String(el.value || '').trim() : ''
  const kw = fromDom || String(searchKeyword.value || '').trim()
  if (!kw) return
  if (!placeSearch) {
    searchByTips(kw)
    return
  }
  placeSearch.search(kw, (status, result) => {
    const poi = status === 'complete' ? result?.poiList?.pois?.[0] : null
    const pos = coordsOf(poi?.location)
    if (pos) {
      const label = rememberSearchLabel(poi.name || poiToLocationSuffix(poi) || kw)
      finishSearchPick(pos.lng, pos.lat, label || kw)
      return
    }
    searchByTips(kw)
  })
}


watch(
  () => [props.lngStr, props.latStr],
  () => {
    syncMarkerFromProps()
  },
)

onMounted(() => {
  void nextTick().then(() => initMap())
})

onUnmounted(() => {
  visibleObs?.disconnect()
  visibleObs = null
  resizeObs?.disconnect()
  resizeObs = null
  if (autoComplete) {
    try {
      autoComplete.off?.('select')
    } catch {
      /* ignore */
    }
    autoComplete = null
  }
  placeSearch = null
  geocoder = null
  marker = null
  if (map) {
    try {
      map.destroy()
    } catch {
      /* ignore */
    }
    map = null
  }
})
</script>

<template>
  <div class="mdmp">
    <p v-if="!amapKey" class="mdmp-warn">
      未配置 <code>VITE_AMAP_KEY</code>，无法使用地图选点；请在环境变量中配置 Key 与安全码后再录入配送位置（坐标由选点自动提交保存）。
    </p>
    <template v-else>
      <div class="mdmp-search">
        <!-- 原生 input：高德 AutoComplete 联想列表须直接绑输入框，避免 el-input 包装导致下拉不出现 -->
        <input
          :id="searchInputId"
          v-model="searchKeyword"
          type="search"
          class="mdmp-search-input"
          placeholder="搜索配送地点（输入后出现联想列表）"
          autocomplete="off"
          @keydown.enter.prevent="runKeywordSearch"
        />
        <button type="button" class="mdmp-search-btn" @click="runKeywordSearch">搜索</button>
      </div> 
      <!-- 
      <p class="mdmp-hint">
        选用联想或「搜索」后，搜索框会显示所选 POI 名称；仅供确认，最终以地点信息（小区名）与保存时省市区合并为准。也可<strong>点击地图</strong>、<strong>拖动标记</strong>微调。坐标系 GCJ-02（高德）。 
      </p>
      -->
      <div ref="mapEl" class="mdmp-map" />
    </template>
  </div>
</template>

<style scoped>
.mdmp {
  margin-bottom: 0.75rem;
}
.mdmp-warn {
  margin: 0 0 0.75rem;
  padding: 0.75rem 1rem;
  font-size: 13px;
  color: #64748b;
  background: #f8fafc;
  border: 1px dashed #cbd5e1;
  border-radius: 8px;
  line-height: 1.5;
}
.mdmp-warn code {
  font-size: 12px;
}
.mdmp-search {
  display: flex;
  gap: 0.5rem;
  margin-bottom: 0.5rem;
  flex-wrap: wrap;
  align-items: center;
}
.mdmp-search-input {
  flex: 1;
  min-width: 200px;
  box-sizing: border-box;
  padding: 0.55rem 0.65rem;
  font-size: 14px;
  border: 1px solid #cbd5e1;
  border-radius: 8px;
  font-family: inherit;
}
.mdmp-search-btn {
  padding: 0.55rem 1rem;
  font-size: 13px;
  font-weight: 600;
  color: #fff;
  background: #0e5a44;
  border: none;
  border-radius: 8px;
  cursor: pointer;
  font-family: inherit;
  flex-shrink: 0;
}
.mdmp-search-btn:hover {
  background: #0c4d3a;
}
.mdmp-hint {
  margin: 0 0 0.5rem;
  font-size: 12px;
  color: #64748b;
  line-height: 1.45;
}
.mdmp-map {
  width: 100%;
  height: min(280px, 42vh);
  min-height: 200px;
  border-radius: 12px;
  border: 1px solid #e2e8f0;
  overflow: hidden;
}
</style>
