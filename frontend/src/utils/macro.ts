export type Point = [string, number]

export function shiftDay(date: string, days: number) {
  const d = new Date(date + 'T00:00:00Z')
  d.setUTCDate(d.getUTCDate() + days)
  return d.toISOString().slice(0, 10)
}

export function shiftMonth(date: string, delta: number) {
  const d = new Date(date + 'T00:00:00Z')
  const last = new Date(Date.UTC(d.getUTCFullYear(), d.getUTCMonth() + delta + 1, 0))
  last.setUTCDate(Math.min(d.getUTCDate(), last.getUTCDate()))
  return last.toISOString().slice(0, 10)
}

export function summarize(points: Point[], months: number) {
  if (!points.length) return null
  const [date, value] = points[points.length - 1]
  const start = months ? shiftMonth(date, -months) : ''
  const window = points.filter(([d]) => d >= start)
  const values = window.map((p) => p[1])
  const prior = points[points.length - 2]?.[1]
  return {
    date,
    value,
    window,
    high: Math.max(...values),
    low: Math.min(...values),
    mean: values.reduce((sum, x) => sum + x, 0) / values.length,
    change: prior > 0 ? ((value - prior) / prior) * 100 : null,
  }
}

export function numberText(n: number) {
  return n.toLocaleString('zh-CN', { maximumSignificantDigits: 7 })
}

// 仅映射已核对的常用来源代码，其余保留原码
export const countries: Record<number, string> = {
  110: '中国香港',
  111: '印度',
  112: '印度尼西亚',
  122: '马来西亚',
  129: '菲律宾',
  132: '新加坡',
  136: '泰国',
  137: '土耳其',
  141: '越南',
  143: '中国台湾',
  244: '南非',
  309: '荷兰',
  310: '希腊',
  311: '葡萄牙',
  312: '西班牙',
  326: '挪威',
  330: '瑞典',
  344: '俄罗斯',
  347: '乌克兰',
  410: '巴西',
  412: '智利',
  429: '墨西哥',
  500: '北美洲',
  705: '欧盟',
  707: 'OECD',
  711: '欧英EFTA',
  909: '全球',
  142: '中国',
  502: '美国',
  116: '日本',
  304: '德国',
  303: '英国',
  901: '欧元区',
  601: '澳大利亚',
  501: '加拿大',
  305: '法国',
  307: '意大利',
  609: '新西兰',
  133: '韩国',
  331: '瑞士',
}
