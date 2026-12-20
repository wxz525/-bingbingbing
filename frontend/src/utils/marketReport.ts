/** 行情研究报告导出：把页面上的指标与 SVG 图表整理成 PDF 或 DOCX。 */

import type { Paragraph as DocxParagraph, Table as DocxTable } from 'docx'

export interface ReportMetric {
  label: string
  value: string
  hint?: string
}

export interface ReportImage {
  dataUrl: string
  width: number
  height: number
}

export interface MarketReportPayload {
  /** 报告主标题，如「中证500（000905.SH）」 */
  title: string
  /** 副标题，如「中国权益 · 收盘价 · 近1年」 */
  subtitle: string
  /** 图表小标题中的区间说明 */
  period: string
  metrics: ReportMetric[]
  chart: ReportImage | null
  quadrant: ReportImage | null
  note: string
  generatedAt: string
}

const SVG_STYLE_PROPS = [
  'fill',
  'fill-opacity',
  'fill-rule',
  'stroke',
  'stroke-width',
  'stroke-opacity',
  'stroke-dasharray',
  'stroke-dashoffset',
  'stroke-linecap',
  'stroke-linejoin',
  'opacity',
  'visibility',
  'display',
  'font-family',
  'font-size',
  'font-weight',
  'font-style',
  'text-anchor',
  'dominant-baseline',
  'letter-spacing',
  'stop-color',
  'stop-opacity',
]

/** 图表样式全部来自样式表与 CSS 变量，序列化前必须把计算样式写进克隆节点。 */
function inlineSvgStyles(source: Element, target: Element): void {
  const computed = window.getComputedStyle(source)
  const style = (target as SVGElement).style
  for (const prop of SVG_STYLE_PROPS) {
    const value = computed.getPropertyValue(prop)
    if (value) {
      style.setProperty(prop, value)
    }
  }
  const sourceChildren = source.children
  const targetChildren = target.children
  const count = Math.min(sourceChildren.length, targetChildren.length)
  for (let index = 0; index < count; index += 1) {
    inlineSvgStyles(sourceChildren[index], targetChildren[index])
  }
}

function loadImage(url: string): Promise<HTMLImageElement> {
  return new Promise((resolve, reject) => {
    const image = new Image()
    image.onload = () => resolve(image)
    image.onerror = () => reject(new Error('图表渲染失败'))
    image.src = url
  })
}

/** 把页面里的 SVG 图表栅格化为 PNG，背景取图表容器的底色，保留深色主题观感。 */
export async function captureSvgImage(
  svg: SVGSVGElement | null | undefined,
  background: string,
): Promise<ReportImage | null> {
  if (!svg) {
    return null
  }
  const box = svg.viewBox?.baseVal
  const width = box && box.width ? box.width : svg.clientWidth || 960
  const height = box && box.height ? box.height : svg.clientHeight || 340
  const clone = svg.cloneNode(true) as SVGSVGElement
  inlineSvgStyles(svg, clone)
  clone.setAttribute('xmlns', 'http://www.w3.org/2000/svg')
  clone.setAttribute('width', `${width}`)
  clone.setAttribute('height', `${height}`)

  const markup = new XMLSerializer().serializeToString(clone)
  const image = await loadImage(`data:image/svg+xml;charset=utf-8,${encodeURIComponent(markup)}`)
  const scale = 2
  const canvas = document.createElement('canvas')
  canvas.width = Math.round(width * scale)
  canvas.height = Math.round(height * scale)
  const context = canvas.getContext('2d')
  if (!context) {
    return null
  }
  context.fillStyle = background
  context.fillRect(0, 0, canvas.width, canvas.height)
  context.drawImage(image, 0, 0, canvas.width, canvas.height)
  return { dataUrl: canvas.toDataURL('image/png'), width, height }
}

export function downloadBlob(blob: Blob, filename: string): void {
  const url = URL.createObjectURL(blob)
  const link = document.createElement('a')
  link.href = url
  link.download = filename
  link.click()
  window.setTimeout(() => URL.revokeObjectURL(url), 4000)
}

function escapeHtml(value: string): string {
  return value.replace(/[&<>"]/g, (char) => {
    switch (char) {
      case '&':
        return '&amp;'
      case '<':
        return '&lt;'
      case '>':
        return '&gt;'
      default:
        return '&quot;'
    }
  })
}

const FONT_STACK =
  '-apple-system, "PingFang SC", "Microsoft YaHei", "Noto Sans SC", "Source Han Sans SC", sans-serif'

function metricCell(metric: ReportMetric): string {
  return `<td style="width:33.33%;vertical-align:top;padding:10px 16px 10px 0;border-bottom:1px solid #ececec">
    <div style="font-size:11px;color:#888888">${escapeHtml(metric.label)}</div>
    <div style="margin-top:3px;font-size:16px;font-weight:600;color:#1a1a1a">${escapeHtml(metric.value)}</div>
    ${metric.hint ? `<div style="margin-top:2px;font-size:11px;color:#9a9a9a">${escapeHtml(metric.hint)}</div>` : ''}
  </td>`
}

/** 用表格排版而不是 grid，保证 html2canvas 栅格化时位置稳定。 */
function metricsTable(metrics: ReportMetric[]): string {
  const rows: string[] = []
  for (let index = 0; index < metrics.length; index += 3) {
    const cells = metrics.slice(index, index + 3)
    const filler = '<td style="width:33.33%"></td>'.repeat(3 - cells.length)
    rows.push(`<tr>${cells.map(metricCell).join('')}${filler}</tr>`)
  }
  return `<table style="width:100%;border-collapse:collapse;table-layout:fixed">${rows.join('')}</table>`
}

function imageBlock(title: string, image: ReportImage): string {
  return `<div data-report-block style="margin-top:28px">
    <div style="font-size:14px;font-weight:600;color:#1a1a1a;margin-bottom:8px">${escapeHtml(title)}</div>
    <img src="${image.dataUrl}" alt="" style="display:block;width:100%;border-radius:6px" />
  </div>`
}

/** 报告 DOM 用内联样式构建，避免受当前主题与页面样式影响。 */
function buildReportElement(payload: MarketReportPayload): HTMLElement {
  const wrapper = document.createElement('div')
  wrapper.setAttribute(
    'style',
    `position:fixed;left:-10000px;top:0;width:780px;padding:40px 44px;box-sizing:border-box;background:#ffffff;color:#1a1a1a;font-family:${FONT_STACK};line-height:1.5`,
  )
  wrapper.innerHTML = `
    <div data-report-block>
      <div style="display:flex;justify-content:space-between;align-items:flex-start;gap:24px;border-bottom:2px solid #1a1a1a;padding-bottom:14px">
        <div>
          <div style="font-size:24px;font-weight:700;letter-spacing:.01em">${escapeHtml(payload.title)}</div>
          <div style="margin-top:6px;font-size:13px;color:#666666">${escapeHtml(payload.subtitle)}</div>
        </div>
        <div style="text-align:right;font-size:12px;color:#888888">
          <div style="font-weight:600">万惠 WANHUI</div>
          <div style="margin-top:2px">行情研究报告</div>
        </div>
      </div>
    </div>

    <div data-report-block style="margin-top:22px">
      <div style="font-size:12px;color:#888888;letter-spacing:.08em">关键指标</div>
      <div style="margin-top:8px">${metricsTable(payload.metrics)}</div>
    </div>

    ${payload.chart ? imageBlock(`价格走势（${payload.period}）`, payload.chart) : ''}
    ${payload.quadrant ? imageBlock('历史状态象限', payload.quadrant) : ''}

    <div data-report-block style="margin-top:26px;padding-top:12px;border-top:1px solid #ececec;font-size:11px;color:#9a9a9a;line-height:1.8">
      <div>${escapeHtml(payload.note)}</div>
      <div>报告生成时间：${escapeHtml(payload.generatedAt)} · 数据来源：万惠 WANHUI 行情库</div>
    </div>
  `
  return wrapper
}

async function waitForImages(root: HTMLElement): Promise<void> {
  const images = Array.from(root.querySelectorAll('img'))
  await Promise.all(
    images.map(
      (image) =>
        new Promise<void>((resolve) => {
          if (image.complete) {
            resolve()
            return
          }
          image.onload = () => resolve()
          image.onerror = () => resolve()
        }),
    ),
  )
}

/** 按 A4 分页切图；能整块放进下一页的图表/指标区不会被拦腰截断。 */
function paginate(
  canvas: HTMLCanvasElement,
  imgWidth: number,
  pageHeight: number,
  blockBottoms: number[],
): { dataUrl: string; height: number }[] {
  const ratio = imgWidth / canvas.width
  const sliceHeight = (pageHeight - 64) / ratio
  const pages: { dataUrl: string; height: number }[] = []
  let offset = 0

  while (offset < canvas.height) {
    let end = Math.min(offset + sliceHeight, canvas.height)
    if (end < canvas.height) {
      const boundary = blockBottoms
        .filter((bottom) => bottom > offset + sliceHeight * 0.5 && bottom <= end)
        .pop()
      if (boundary) {
        end = boundary
      }
    }
    const height = Math.round(end - offset)
    const slice = document.createElement('canvas')
    slice.width = canvas.width
    slice.height = height
    const context = slice.getContext('2d')
    if (!context) {
      break
    }
    context.fillStyle = '#ffffff'
    context.fillRect(0, 0, slice.width, slice.height)
    context.drawImage(canvas, 0, offset, canvas.width, height, 0, 0, canvas.width, height)
    pages.push({ dataUrl: slice.toDataURL('image/jpeg', 0.94), height })
    offset = end
  }
  return pages
}

export async function exportMarketReportPdf(
  payload: MarketReportPayload,
  filename: string,
): Promise<void> {
  const [{ default: html2canvas }, { jsPDF }] = await Promise.all([
    import('html2canvas'),
    import('jspdf'),
  ])
  const wrapper = buildReportElement(payload)
  document.body.appendChild(wrapper)
  try {
    await waitForImages(wrapper)
    const canvas = await html2canvas(wrapper, {
      scale: 2,
      backgroundColor: '#ffffff',
      logging: false,
      width: wrapper.offsetWidth,
      height: wrapper.offsetHeight,
    })
    const originTop = wrapper.getBoundingClientRect().top
    const blocks = Array.from(wrapper.querySelectorAll('[data-report-block]')).map((node) =>
      Math.round((node.getBoundingClientRect().bottom - originTop) * 2),
    )

    const pdf = new jsPDF({ unit: 'pt', format: 'a4', orientation: 'portrait' })
    const pageWidth = pdf.internal.pageSize.getWidth()
    const pageHeight = pdf.internal.pageSize.getHeight()
    const imgWidth = pageWidth - 64
    const pages = paginate(canvas, imgWidth, pageHeight, blocks)
    const ratio = imgWidth / canvas.width

    pages.forEach((page, index) => {
      if (index > 0) {
        pdf.addPage()
      }
      pdf.addImage(page.dataUrl, 'JPEG', 32, 32, imgWidth, page.height * ratio)
    })
    pdf.save(filename)
  } finally {
    wrapper.remove()
  }
}

function base64ToBytes(dataUrl: string): Uint8Array {
  const binary = window.atob(dataUrl.split(',')[1] ?? '')
  const bytes = new Uint8Array(binary.length)
  for (let index = 0; index < binary.length; index += 1) {
    bytes[index] = binary.charCodeAt(index)
  }
  return bytes
}

export async function exportMarketReportDocx(
  payload: MarketReportPayload,
  filename: string,
): Promise<void> {
  const { BorderStyle, Document, ImageRun, Packer, Paragraph, Table, TableCell, TableRow, TextRun, WidthType } =
    await import('docx')

  const rows = payload.metrics.map(
    (metric) =>
      new TableRow({
        children: [
          new TableCell({
            width: { size: 26, type: WidthType.PERCENTAGE },
            children: [
              new Paragraph({
                children: [new TextRun({ text: metric.label, size: 19, color: '666666' })],
              }),
            ],
          }),
          new TableCell({
            children: [
              new Paragraph({
                children: [new TextRun({ text: metric.value, size: 21, bold: true })],
              }),
              ...(metric.hint
                ? [
                    new Paragraph({
                      children: [new TextRun({ text: metric.hint, size: 17, color: '999999' })],
                    }),
                  ]
                : []),
            ],
          }),
        ],
      }),
  )

  const children: (DocxTable | DocxParagraph)[] = [
    new Paragraph({
      children: [new TextRun({ text: payload.title, size: 40, bold: true })],
    }),
    new Paragraph({
      spacing: { after: 200 },
      children: [new TextRun({ text: payload.subtitle, size: 20, color: '666666' })],
    }),
    new Paragraph({
      spacing: { before: 100, after: 120 },
      children: [new TextRun({ text: '关键指标', size: 24, bold: true })],
    }),
    new Table({
      width: { size: 100, type: WidthType.PERCENTAGE },
      borders: {
        top: { style: BorderStyle.SINGLE, size: 2, color: 'E6E6E6' },
        bottom: { style: BorderStyle.SINGLE, size: 2, color: 'E6E6E6' },
        left: { style: BorderStyle.SINGLE, size: 2, color: 'E6E6E6' },
        right: { style: BorderStyle.SINGLE, size: 2, color: 'E6E6E6' },
        insideHorizontal: { style: BorderStyle.SINGLE, size: 2, color: 'EFEFEF' },
        insideVertical: { style: BorderStyle.SINGLE, size: 2, color: 'EFEFEF' },
      },
      rows,
    }),
  ]

  const addImage = (image: ReportImage, title: string): void => {
    const width = 480
    children.push(
      new Paragraph({
        spacing: { before: 260, after: 80 },
        children: [new TextRun({ text: title, size: 24, bold: true })],
      }),
      new Paragraph({
        children: [
          new ImageRun({
            type: 'png',
            data: base64ToBytes(image.dataUrl),
            transformation: { width, height: Math.round((width * image.height) / image.width) },
          }),
        ],
      }),
    )
  }

  if (payload.chart) {
    addImage(payload.chart, `价格走势（${payload.period}）`)
  }
  if (payload.quadrant) {
    addImage(payload.quadrant, '历史状态象限')
  }

  children.push(
    new Paragraph({
      spacing: { before: 300 },
      children: [new TextRun({ text: payload.note, size: 17, color: '999999' })],
    }),
    new Paragraph({
      children: [
        new TextRun({
          text: `报告生成时间：${payload.generatedAt} · 数据来源：万惠 WANHUI 行情库`,
          size: 17,
          color: '999999',
        }),
      ],
    }),
  )

  const doc = new Document({
    sections: [
      {
        properties: { page: { margin: { top: 900, right: 900, bottom: 900, left: 900 } } },
        children,
      },
    ],
  })
  downloadBlob(await Packer.toBlob(doc), filename)
}
