/** Lodop 按后端 layout 打印（HTML 模式：微软雅黑 + 合理边距） */

import { loadLodop, mmToLodopUnit, listLocalPrinters } from './lodopLoader.js'

/** Lodop HTML 渲染字号系数（略小于 pt，避免撑版） */
const LODOP_HTML_FONT_FACTOR = 0.82

const PRINT_FONT = "'Microsoft YaHei','微软雅黑',Arial,'PingFang SC',sans-serif"

/** 顺丰标准面单纸尺寸（须与实物、后端 layout 一致，避免驱动按更大页高走纸） */
const SF_WAYBILL_PAPER_WIDTH_MM = 76
const SF_WAYBILL_PAPER_HEIGHT_MM = 130
/** 顺丰面单底部条码区预留高度（mm，含条码+单号文字） */
const SF_WAYBILL_BARCODE_RESERVE_MM = 18
function escapeHtml(text) {
  return String(text || '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
}

function contentBottomMm(blocks) {
  let maxBottom = 0
  for (const b of blocks || []) {
    const y = Number(b.y_mm) || 0
    const h = Number(b.height_mm) || 5
    maxBottom = Math.max(maxBottom, y + h)
  }
  return maxBottom
}

function fitScale(blocks, paperH, marginBottom = 10) {
  const h = Number(paperH) || 150
  const bottom = contentBottomMm(blocks)
  const available = Math.max(50, h - marginBottom)
  if (bottom <= 0) return 1
  if (bottom <= available) return 1
  return Math.min(1, (available / bottom) * 0.92)
}

function ptToPx(pt) {
  return Math.max(9, Math.round(Number(pt) * (96 / 72) * LODOP_HTML_FONT_FACTOR))
}

function isDividerText(text) {
  const t = String(text || '').trim()
  return /^[-─—=.\s]+$/.test(t) && t.length >= 8
}

/** Lodop 坐标/尺寸：整数缺省为 px，必须显式带 mm 单位（与 SET_PRINT_PAGESIZE 的 0.1mm 整数不同）。 */
function mmStr(v) {
  const n = Number(v)
  if (!Number.isFinite(n)) return '0mm'
  const rounded = Math.round(n * 10) / 10
  return `${rounded}mm`
}

function effectiveHeight(layout, fallback) {
  // 袋贴锁定 75×50，必须用 layout 纸高，不能回退到打印机里的面单高度
  if (layout?.layout_style === 'enjoy_meal') {
    return Number(layout.paper_height_mm) || 50
  }
  // 顺丰面单：锁定标准纸高 130mm，勿回退到打印机档案误配的更大高度
  if (layout?.layout_style === 'sf_waybill') {
    return Number(layout.paper_height_mm) || SF_WAYBILL_PAPER_HEIGHT_MM
  }
  const content = Number(layout.content_height_mm)
  if (Number.isFinite(content) && content > 0) return content
  return Number(layout.paper_height_mm) || fallback
}

/** SET_PRINT_PAGESIZE 在 intOrient=1 时 PageWidth/PageHeight 单位为 0.1mm */
function pagesizeUnit(mm) {
  return mmToLodopUnit(mm)
}

/** 顺丰面单：单表格流式排版；条码 LinkedItem 紧跟表格底部 */
function sfWaybillToTableHtml(layout) {
  const w = Number(layout.paper_width_mm) || 76
  const pad = Math.max(2, Number(layout.margin_left_mm) || 2)
  const store = escapeHtml(layout.header_text || 'OK饭')
  const mode = escapeHtml(layout.header_right_text || '配送')
  const body = layout.table_html || ''

  return (
    `<table style="width:${w}mm;border-collapse:collapse;border:none;">` +
    `<tr><td style="padding:${pad}mm ${pad}mm 2mm ${pad}mm;vertical-align:top;` +
    `font-family:${PRINT_FONT};color:#000;font-size:10px;line-height:1.35;">` +
    `<div style="position:relative;width:100%;margin:0 0 1.5mm 0;` +
    `font-size:11px;font-weight:700;line-height:1.3;">` +
    `<span style="display:block;width:100%;text-align:center;">${store}</span>` +
    `<span style="position:absolute;right:0;top:0;white-space:nowrap;">${mode}</span></div>` +
    body +
    `</td></tr></table>`
  )
}

function layoutToHtml(layout, paperW, paperH) {
  const w = Number(paperW) || 100
  const h = Number(paperH) || 150
  const compact = layout.layout_style === 'enjoy_meal'
  const fallbackMargin = compact ? 1.5 : Math.max(6, Number(layout.margin_left_mm) || 6)
  const blocks = layout.blocks || []
  const scale = compact ? 1 : fitScale(blocks, h)

  const htmlBlocks = blocks
    .map((b) => {
      const fs = Math.round(ptToPx(b.font_size_pt) * scale)
      const weight = b.bold ? (compact ? '800' : '600') : 'normal'
      const align = b.align || 'left'
      const y = (Number(b.y_mm) || 0) * scale
      const bh = (Number(b.height_mm) || 5) * scale
      const x = Number(b.x_mm) >= 0 ? Number(b.x_mm) : fallbackMargin
      const bw = Number(b.width_mm) > 0 ? Number(b.width_mm) : w - x - fallbackMargin
      const isRemark = String(b.text || '').startsWith('【备注】')
      const isDivider = isDividerText(b.text)
      const isTipsLine = String(b.text || '').trim() === 'tips:' || /^tips:/.test(String(b.text || ''))
      const isLeftBody = align === 'left' && !isRemark
      let extra = compact
        ? `padding:0;margin:0;height:${bh}mm;overflow:hidden;line-height:1.15;white-space:nowrap;`
        : `padding:0.4mm 1.5mm 0.4mm 2mm;height:${bh}mm;overflow:hidden;`
      if (compact) {
        extra += 'word-break:keep-all;'
      } else if (isRemark) {
        extra += 'white-space:normal;word-break:break-all;line-height:1.25;background:#fef3c7;border:0.25mm solid #92400e;border-radius:0.5mm;'
      } else if (isDivider) {
        extra += 'color:#555;letter-spacing:0.2mm;line-height:1;white-space:nowrap;'
      } else if (isTipsLine) {
        extra += 'white-space:pre-line;line-height:1.2;'
      } else if (isLeftBody) {
        extra += 'white-space:normal;word-break:break-all;line-height:1.25;'
      } else {
        extra += 'white-space:nowrap;line-height:1.2;'
      }
      return `<div style="position:absolute;left:${x}mm;top:${y}mm;width:${bw}mm;font-size:${fs}px;font-weight:${weight};font-family:${PRINT_FONT};text-align:${align};${extra}">${escapeHtml(b.text)}</div>`
    })
    .join('')

  return `<table style="width:${w}mm;height:${h}mm;border-collapse:collapse;border:none;margin:0;padding:0;"><tr><td style="padding:0;margin:0;border:none;height:${h}mm;overflow:hidden;vertical-align:top;"><div style="position:relative;width:${w}mm;height:${h}mm;overflow:hidden;color:#000;">${htmlBlocks}</div></td></tr></table>`
}

/** 将本页前 N 个打印项标为普通项（ItemType=0）。切勿设为 1/2（页眉页脚），否则易自动生成第二页空白纸。
 *  Lodop SET_PRINT_STYLEA(0,...) = 最近添加的项，依此类推，必须 0-based 否则会漏掉最后一个条码项。 */
function markRecentItemsNormal(lodop, itemCount) {
  const n = Math.max(1, Math.floor(Number(itemCount) || 1))
  for (let i = 0; i < n; i += 1) {
    lodop.SET_PRINT_STYLEA(i, 'ItemType', 0)
  }
}

/** 标签纸固定页高，禁止溢出自动扩页（否则易与 NEWPAGEA/多标签任务叠加导致重复出纸）。 */
function applyPrintOverflowMode(lodop) {
  lodop.SET_PRINT_MODE('FULL_HEIGHT_FOR_OVERFLOW', 0)
  lodop.SET_PRINT_MODE('FULL_WIDTH_FOR_OVERFLOW', 0)
  lodop.SET_PRINT_MODE('AUTO_CREATE_CUSTOM_PAGE', 0)
}

/** 顺丰面单：强制单页输出，避免表格/条码被拆成两页（典型表现：隔一张空白） */
function applySfWaybillSinglePage(lodop) {
  applyPrintOverflowMode(lodop)
  try {
    lodop.SET_PRINT_MODE('PRINT_START_PAGE', 1)
    lodop.SET_PRINT_MODE('PRINT_END_PAGE', 1)
    lodop.SET_PRINT_COPIES(1, 1)
  } catch {
    /* 旧版 Lodop 可能不支持部分模式 */
  }
}

/** 顺丰面单 HTML：固定整页高度并裁剪正文，禁止 ADD_PRINT_TABLE 自动续页 */
function sfWaybillToPageHtml(layout, paperW, paperH, reserveBarcodeMm) {
  const w = Number(paperW) || SF_WAYBILL_PAPER_WIDTH_MM
  const h = Number(paperH) || SF_WAYBILL_PAPER_HEIGHT_MM
  const reserve = Math.max(0, Number(reserveBarcodeMm) || 0)
  const bodyMax = reserve > 0 ? Math.max(60, h - reserve) : h
  const inner = sfWaybillToTableHtml(layout)
  return (
    `<div style="width:${w}mm;height:${h}mm;overflow:hidden;position:relative;box-sizing:border-box;margin:0;padding:0;">` +
    `<div style="max-height:${bodyMax}mm;overflow:hidden;">${inner}</div></div>`
  )
}

/** @returns {number} 本次新增的条码打印项数量 */
function addSfWaybillBarcodes(lodop, layout, paperH, pad, barWidth) {
  let added = 0
  const barcodes = layout.barcodes || []
  const paperHmm = Math.min(Number(paperH) || SF_WAYBILL_PAPER_HEIGHT_MM, SF_WAYBILL_PAPER_HEIGHT_MM)
  for (const bc of barcodes) {
    const code = String(bc.code || '').trim()
    if (!code) continue
    const heightMm = Number(bc.height_mm) || 14
    const topMm = Math.max(0, paperHmm - heightMm - 2)
    lodop.ADD_PRINT_BARCODE(
      mmStr(topMm),
      mmStr(pad),
      mmStr(barWidth),
      mmStr(heightMm),
      '128Auto',
      code,
    )
    added += 1
    lodop.SET_PRINT_STYLEA(0, 'ShowBarText', bc.show_text === false ? 0 : 1)
    if (bc.show_text !== false) {
      lodop.SET_PRINT_STYLEA(0, 'FontSize', 8)
      lodop.SET_PRINT_STYLEA(0, 'AlignJustify', 2)
    }
  }
  return added
}

/** 按 layout.barcodes 的绝对坐标叠加条码/二维码 */
function addPositionedBarcodes(lodop, layout) {
  let added = 0
  for (const bc of layout.barcodes || []) {
    const code = String(bc.code || '').trim()
    if (!code) continue
    const type = String(bc.code_type || '128Auto')
    lodop.ADD_PRINT_BARCODE(
      mmStr(Number(bc.y_mm) || 0),
      mmStr(Number(bc.x_mm) || 0),
      mmStr(Number(bc.width_mm) || 20),
      mmStr(Number(bc.height_mm) || 20),
      type,
      code,
    )
    added += 1
    lodop.SET_PRINT_STYLEA(0, 'ShowBarText', bc.show_text === false || type === 'QRCode' ? 0 : 1)
  }
  return added
}

/** @returns {number} 本次新增的打印项数量 */
function addLayoutContent(lodop, layout, paperW, paperH) {
  if (layout.layout_style === 'sf_waybill') {
    const pad = Math.max(2, Number(layout.margin_left_mm) || 2)
    const barWidth = paperW - pad * 2
    const hasBarcode = (layout.barcodes || []).some((b) => String(b.code || '').trim())
    const reserve = hasBarcode ? SF_WAYBILL_BARCODE_RESERVE_MM : 0
    const html = sfWaybillToPageHtml(layout, paperW, paperH, reserve)
    // 不用 ADD_PRINT_TABLE：内容略长时会自动分页，第二页常为空白（隔一张打一张）
    lodop.ADD_PRINT_HTM('0mm', '0mm', mmStr(paperW), mmStr(paperH), html)
    let added = 1
    if (hasBarcode) {
      added += addSfWaybillBarcodes(lodop, layout, paperH, pad, barWidth)
    }
    return added
  }
  const html = layoutToHtml(layout, paperW, paperH)
  lodop.ADD_PRINT_HTM('0mm', '0mm', mmStr(paperW), mmStr(paperH), html)
  return 1
}

function applyPrinterIndex(lodop, printerMeta) {
  if (printerMeta?.index == null || printerMeta.index < 0) return
  lodop.SET_PRINTER_INDEX(printerMeta.index)
}

/** 单张 layout 对应的 Lodop 页宽/页高（mm） */
function layoutPageSizeMm(layout, defaultW, defaultH) {
  let lw = Number(layout?.paper_width_mm || defaultW)
  let lh = effectiveHeight(layout, defaultH)
  if (layout?.layout_style === 'sf_waybill') {
    lw = Number(layout.paper_width_mm) || SF_WAYBILL_PAPER_WIDTH_MM
    lh = Number(layout.paper_height_mm) || SF_WAYBILL_PAPER_HEIGHT_MM
  }
  return { lw, lh }
}

function renderOneLayout(lodop, layout, defaultW, defaultH) {
  const { lw, lh } = layoutPageSizeMm(layout, defaultW, defaultH)
  const pw = pagesizeUnit(lw)
  const ph = pagesizeUnit(lh)
  lodop.SET_PRINT_PAGESIZE(1, pw, ph, '')
  if (layout?.layout_style === 'sf_waybill') {
    applySfWaybillSinglePage(lodop)
  } else {
    applyPrintOverflowMode(lodop)
  }
  const itemCount = addLayoutContent(lodop, layout, lw, lh)
  markRecentItemsNormal(lodop, itemCount)
  return { lw, lh }
}

/** 等 C-Lodop 回执的上限。回执正常是几十毫秒；超时就停，避免按钮一直转圈。 */
const LODOP_PRINT_QUEUE_TIMEOUT_MS = 8000

/**
 * 打印当前这张并等到它已进入打印队列。
 *
 * C-Lodop 的 PRINT() 立刻返回，是否入队只在 On_Return 里给出（Value 为 true 或任务号表示已入队，不表示纸已出完）。
 * 未收到回执就 PRINT_INIT 下一张时，队列里还没收下的那一张会被冲掉。配送大表「打印全部」因此会少一张，且少的是哪一位不固定。
 * 每一张都要等，包括最后一张：本函数返回后，下一片区会马上开始新任务。
 *
 * @param {object} lodop
 * @returns {Promise<unknown>}
 */
function waitForLodopPrintQueued(lodop) {
  return new Promise((resolve, reject) => {
    let settled = false
    /** @type {string} PRINT() 的同步返回若是任务号，则只认这一号的回执，避免吃到上一张的迟到回调 */
    let expectedTaskId = ''
    const finish = (error, value) => {
      if (settled) return
      settled = true
      window.clearTimeout(timer)
      if (lodop.On_Return === onReturn) lodop.On_Return = null
      if (error) reject(error)
      else resolve(value)
    }
    const timer = window.setTimeout(() => {
      finish(new Error('打印任务入队超时，请确认 C-Lodop 已启动后重试'))
    }, LODOP_PRINT_QUEUE_TIMEOUT_MS)
    const onReturn = (taskId, value) => {
      if (expectedTaskId && taskId != null && String(taskId) !== expectedTaskId) return
      // 明确拒绝才中断；任务号、true 都算已入队
      if (value === false || value === 0 || value === '0' || value === 'false') {
        finish(new Error('打印机未接受该标签，已停止后续出纸'))
        return
      }
      finish(null, value)
    }
    // 先挂回调再 PRINT，否则回执可能在赋值前到达
    lodop.On_Return = onReturn
    let syncResult
    try {
      syncResult = lodop.PRINT()
    } catch (error) {
      finish(error instanceof Error ? error : new Error('打印失败'))
      return
    }
    if (syncResult != null && syncResult !== true && syncResult !== false && syncResult !== 0 && syncResult !== '0') {
      expectedTaskId = String(syncResult)
    }
    // 旧版 Lodop（无 CVERSION）同步返回结果，不会走 On_Return
    if (!lodop.CVERSION) {
      if (syncResult === false || syncResult === 0 || syncResult === '0') {
        finish(new Error('打印机未接受该标签，已停止后续出纸'))
        return
      }
      finish(null, syncResult)
    }
  })
}

/**
 * @param {object} localPayload
 * @param {{ preview?: boolean, fallbackDefaultPrinter?: boolean }} [options]
 */
export async function printLocalPayload(localPayload, options = {}) {
  const preview = options.preview === true
  const lodop = await loadLodop()
  const hint = (localPayload.local_printer_name_hint || '').trim()
  const layouts = localPayload.layouts || []

  if (!layouts.length) {
    throw new Error('打印数据为空，请检查模板配置')
  }
  // 优先用 layout 上的纸宽/纸高，避免打印机档案仍存 100×150 时 INIT 页尺寸偏大
  const defaultW =
    Number(layouts[0]?.paper_width_mm) || Number(localPayload.paper_width_mm) || 100
  const defaultH =
    Number(layouts[0]?.paper_height_mm) || Number(localPayload.paper_height_mm) || 150

  let printerMeta = { matched: !hint, fallback: false, name: '', index: null }

  // 预览：合并为一个多页任务便于翻页检查
  if (preview) {
    const first = layouts[0]
    const initW = Number(first.paper_width_mm || defaultW)
    const initH = effectiveHeight(first, defaultH)
    lodop.PRINT_INITA(0, 0, mmStr(initW), mmStr(initH), 'OK饭标签')
    printerMeta = await applyPrinterHint(lodop, hint, {
      fallbackDefaultPrinter: options.fallbackDefaultPrinter === true,
    })
    for (let i = 0; i < layouts.length; i += 1) {
      if (i > 0) lodop.NEWPAGEA()
      renderOneLayout(lodop, layouts[i], defaultW, defaultH)
    }
    lodop.PREVIEW()
    return printerMeta
  }

  // 出纸：每张标签独立 PRINT_INIT + PRINT，避免多页任务中打印项互相叠加/重复。
  // 每张（含最后一张）都要等 C-Lodop 确认已入队，再开始下一张。
  for (let i = 0; i < layouts.length; i += 1) {
    const layout = layouts[i]
    const jobTitle =
      layouts.length > 1 ? `OK饭标签 ${i + 1}/${layouts.length}` : 'OK饭标签'
    const { lw, lh } = layoutPageSizeMm(layout, defaultW, defaultH)
    const pw = pagesizeUnit(lw)
    const ph = pagesizeUnit(lh)
    const initW = layout?.layout_style === 'sf_waybill' ? pw : mmStr(lw)
    const initH = layout?.layout_style === 'sf_waybill' ? ph : mmStr(lh)
    // 顺丰面单 INIT 与 SET_PRINT_PAGESIZE 同为 0.1mm 整数，避免 INIT 与页尺寸不一致多走纸
    lodop.PRINT_INITA(0, 0, initW, initH, jobTitle)
    if (i === 0) {
      printerMeta = await applyPrinterHint(lodop, hint, {
        fallbackDefaultPrinter: options.fallbackDefaultPrinter === true,
      })
    } else {
      applyPrinterIndex(lodop, printerMeta)
    }
    renderOneLayout(lodop, layout, defaultW, defaultH)
    await waitForLodopPrintQueued(lodop)
  }
  return printerMeta
}

async function applyPrinterHint(lodop, hint, options = {}) {
  if (!hint) return { matched: false, fallback: false, name: '', index: null }
  const count = Number(lodop.GET_PRINTER_COUNT?.()) || 0
  for (let i = 0; i < count; i += 1) {
    const name = String(lodop.GET_PRINTER_NAME(i) || '')
    if (name === hint || name.includes(hint) || hint.includes(name)) {
      lodop.SET_PRINTER_INDEX(i)
      return { matched: true, fallback: false, name, index: i }
    }
  }
  if (options.fallbackDefaultPrinter) {
    const physical = pickPhysicalPrinter(lodop)
    if (physical) {
      lodop.SET_PRINTER_INDEX(physical.index)
      return { matched: false, fallback: true, name: physical.name, hint, index: physical.index }
    }
  }
  const names = await listLocalPrinters()
  const sample = names.slice(0, 8).join('、') || '（无）'
  throw new Error(
    `未找到打印机「${hint}」。本机可用：${sample}${names.length > 8 ? '…' : ''}。请在「打印机管理」中将「本机 Windows 打印机名称」改为上述名称之一（与设备和打印机中完全一致）。`,
  )
}

function isVirtualPrinter(name) {
  const n = String(name || '').toLowerCase()
  return /pdf|xps|fax|onenote|microsoft print|send to|传真/.test(n)
}

function pickPhysicalPrinter(lodop) {
  const count = Number(lodop.GET_PRINTER_COUNT?.()) || 0
  for (let i = 0; i < count; i += 1) {
    const name = String(lodop.GET_PRINTER_NAME(i) || '')
    if (name && !isVirtualPrinter(name)) return { index: i, name }
  }
  return null
}
