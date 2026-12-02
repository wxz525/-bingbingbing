/**
 * 投资组合配置方案的前端本地持久化与预算换算。
 * 仅使用浏览器 localStorage，不涉及任何后端接口；
 * 金额与权重都基于用户设定的模拟总预算，不代表真实账户资金。
 */

export const PLAN_STORAGE_KEY = 'synapse.portfolio.plans.v1'
export const PLAN_SCHEMA_VERSION = 1
export const DEFAULT_BUDGET = 100000
export const REBALANCE_RULE = '日度再平衡'
/** 金额与权重的比较容差（元 / 百分点） */
export const BUDGET_EPSILON = 0.01

export type PlanRange = '3m' | '1y' | '3y' | 'all'

export const PLAN_RANGES: { key: PlanRange; label: string; days: number | null }[] = [
  { key: '3m', label: '近3月', days: 92 },
  { key: '1y', label: '近1年', days: 366 },
  { key: '3y', label: '近3年', days: 1096 },
  { key: 'all', label: '全部', days: null },
]

export const PLAN_RANGE_DAYS: Record<PlanRange, number | null> = {
  '3m': 92,
  '1y': 366,
  '3y': 1096,
  all: null,
}

export interface PlanAsset {
  name: string
  /** 行情库中的资产代码（wind_code），缺失时为 null */
  code?: string | null
  /** 模拟投入金额 */
  amount: number
  /** 相对模拟总预算的配置比例，0–100 */
  weight: number
}

export interface PortfolioPlan {
  id: string
  name: string
  budget: number
  assets: PlanAsset[]
  range: PlanRange
  benchmark: string
  rebalance: string
  createdAt: string
  updatedAt: string
}

export interface BudgetSummary {
  budget: number
  /** 已分配金额 */
  allocated: number
  /** 剩余预算，超额时为负 */
  remaining: number
  /** 已配置比例（百分点，可能超过 100） */
  weightTotal: number
  status: 'empty' | 'under' | 'exact' | 'over'
}

export function roundAmount(value: number): number {
  return Math.round(value * 100) / 100
}

export function sanitizeAmount(value: unknown): number {
  const parsed = typeof value === 'number' ? value : Number(value)
  if (!Number.isFinite(parsed) || parsed < 0) {
    return 0
  }
  return roundAmount(parsed)
}

export function sanitizeBudget(value: unknown): number {
  const parsed = typeof value === 'number' ? value : Number(value)
  if (!Number.isFinite(parsed) || parsed <= 0) {
    return 0
  }
  return roundAmount(parsed)
}

/** weight = amount / totalBudget */
export function weightOf(amount: number, budget: number): number {
  if (!Number.isFinite(amount) || !(budget > 0)) {
    return 0
  }
  return Math.round((Math.max(0, amount) / budget) * 10000) / 100
}

/** amount = totalBudget × weight / 100 */
export function amountOf(weight: number, budget: number): number {
  if (!(budget > 0)) {
    return 0
  }
  const safe = Number.isFinite(weight) ? Math.max(0, Math.min(100, weight)) : 0
  return roundAmount((budget * safe) / 100)
}

/** 等额分配，尾差按分补足，保证合计与预算完全一致 */
export function splitEvenly(budget: number, count: number): number[] {
  if (count <= 0) {
    return []
  }
  const totalCents = Math.max(0, Math.round((Number.isFinite(budget) ? budget : 0) * 100))
  const base = Math.floor(totalCents / count)
  const remainder = totalCents - base * count
  return Array.from({ length: count }, (_, index) => (base + (index < remainder ? 1 : 0)) / 100)
}

export function summarizeBudget(items: { amount: number }[], budget: number): BudgetSummary {
  const safeBudget = sanitizeBudget(budget)
  const allocated = roundAmount(
    items.reduce((sum, item) => sum + sanitizeAmount(item.amount), 0),
  )
  const remaining = roundAmount(safeBudget - allocated)
  const weightTotal = safeBudget > 0 ? Math.round((allocated / safeBudget) * 10000) / 100 : 0
  let status: BudgetSummary['status']
  if (allocated <= 0) {
    status = 'empty'
  } else if (Math.abs(remaining) <= BUDGET_EPSILON) {
    status = 'exact'
  } else if (remaining > 0) {
    status = 'under'
  } else {
    status = 'over'
  }
  return { budget: safeBudget, allocated, remaining, weightTotal, status }
}

export interface AllocationCheck {
  valid: boolean
  message: string
  summary: BudgetSummary
}

/** 生成分析前的预算与资产校验，不做任何自动归一化 */
export function validateAllocation(
  items: { name: string; amount: number }[],
  budget: number,
  min = 2,
  max = 8,
): AllocationCheck {
  const summary = summarizeBudget(items, budget)
  if (summary.budget <= 0) {
    return { valid: false, message: '模拟总预算需大于 0', summary }
  }
  if (items.length < min) {
    return { valid: false, message: `至少配置 ${min} 个资产`, summary }
  }
  if (items.length > max) {
    return { valid: false, message: `最多配置 ${max} 个资产`, summary }
  }
  if (items.some((item) => !Number.isFinite(item.amount) || item.amount < 0)) {
    return { valid: false, message: '投入金额需为不小于 0 的数值', summary }
  }
  const names = items.map((item) => item.name)
  if (new Set(names).size !== names.length) {
    return { valid: false, message: '存在重复资产，请移除后重试', summary }
  }
  if (summary.status === 'over') {
    return {
      valid: false,
      message: `超出模拟总预算 ${Math.abs(summary.remaining).toFixed(2)}，请调低投入金额`,
      summary,
    }
  }
  if (summary.status !== 'exact') {
    return {
      valid: false,
      message: `还有 ${summary.remaining.toFixed(2)} 未分配，需分配完成后才能生成分析`,
      summary,
    }
  }
  return { valid: true, message: '预算已全部分配', summary }
}

/** 金额 → 参与组合计算的有效权重，合计精确为 100 */
export function analysisWeights(
  items: { name: string; amount: number }[],
  budget: number,
): { name: string; weight: number }[] {
  const weights = items.map((item) => ({
    name: item.name,
    weight: weightOf(sanitizeAmount(item.amount), budget),
  }))
  if (!weights.length) {
    return weights
  }
  const total = weights.reduce((sum, item) => sum + item.weight, 0)
  const last = weights[weights.length - 1]
  last.weight = roundAmount(last.weight + (100 - total))
  return weights
}

/* ------------------------------ 本地存储 ------------------------------ */

export interface PlanParseResult {
  plans: PortfolioPlan[]
  notice: string
  ok: boolean
}

export interface PlanStoreState {
  plans: PortfolioPlan[]
  notice: string
}

export interface PlanSaveResult {
  ok: boolean
  notice: string
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null
}

export function isPlanRange(value: unknown): value is PlanRange {
  return value === '3m' || value === '1y' || value === '3y' || value === 'all'
}

export function isPlanAsset(value: unknown): value is PlanAsset {
  if (!isRecord(value)) {
    return false
  }
  return (
    typeof value.name === 'string' &&
    !!value.name.trim() &&
    typeof value.amount === 'number' &&
    Number.isFinite(value.amount)
  )
}

export function isPortfolioPlan(value: unknown): value is PortfolioPlan {
  if (!isRecord(value)) {
    return false
  }
  return (
    typeof value.id === 'string' &&
    !!value.id &&
    typeof value.name === 'string' &&
    !!value.name.trim() &&
    typeof value.budget === 'number' &&
    Number.isFinite(value.budget) &&
    value.budget > 0 &&
    Array.isArray(value.assets) &&
    value.assets.length > 0 &&
    value.assets.every(isPlanAsset) &&
    isPlanRange(value.range) &&
    typeof value.benchmark === 'string' &&
    !!value.benchmark &&
    typeof value.rebalance === 'string' &&
    typeof value.createdAt === 'string' &&
    typeof value.updatedAt === 'string'
  )
}

function normalizePlan(plan: PortfolioPlan): PortfolioPlan {
  const budget = sanitizeBudget(plan.budget)
  return {
    ...plan,
    budget,
    assets: plan.assets.map((asset) => ({
      name: asset.name,
      code: typeof asset.code === 'string' ? asset.code : null,
      amount: sanitizeAmount(asset.amount),
      weight: weightOf(asset.amount, budget),
    })),
  }
}

export function parsePlanPayload(raw: string | null): PlanParseResult {
  if (!raw) {
    return { plans: [], notice: '', ok: true }
  }
  let payload: unknown
  try {
    payload = JSON.parse(raw) as unknown
  } catch {
    return { plans: [], notice: '本地保存的方案数据无法解析，已忽略损坏数据', ok: false }
  }

  let items: unknown
  let version: unknown
  if (Array.isArray(payload)) {
    items = payload
    version = PLAN_SCHEMA_VERSION
  } else if (isRecord(payload)) {
    items = payload.items
    version = payload.version
  } else {
    return { plans: [], notice: '本地保存的方案数据格式异常，已忽略', ok: false }
  }

  if (!Array.isArray(items)) {
    return { plans: [], notice: '本地保存的方案数据格式异常，已忽略', ok: false }
  }

  const valid = items.filter(isPortfolioPlan).map(normalizePlan)
  const skipped = items.length - valid.length
  const notices: string[] = []
  if (version !== PLAN_SCHEMA_VERSION) {
    notices.push('检测到不同版本的本地方案数据，已读取其中可识别的方案')
  }
  if (skipped > 0) {
    notices.push(`已忽略 ${skipped} 条无法识别的方案数据`)
  }
  return { plans: valid, notice: notices.join('；'), ok: true }
}

function getBrowserStorage(): Storage | null {
  try {
    if (typeof window === 'undefined' || !window.localStorage) {
      return null
    }
    return window.localStorage
  } catch {
    return null
  }
}

export function loadPlans(storage: Storage | null = getBrowserStorage()): PlanStoreState {
  if (!storage) {
    return { plans: [], notice: '当前浏览器不可用本地存储，方案无法持久保存' }
  }
  let raw: string | null = null
  try {
    raw = storage.getItem(PLAN_STORAGE_KEY)
  } catch {
    return { plans: [], notice: '读取本地方案失败，当前会话内方案不会保留' }
  }
  const parsed = parsePlanPayload(raw)
  return { plans: parsed.plans, notice: parsed.notice }
}

export function savePlans(
  plans: PortfolioPlan[],
  storage: Storage | null = getBrowserStorage(),
): PlanSaveResult {
  if (!storage) {
    return { ok: false, notice: '当前浏览器不可用本地存储，方案未能保存' }
  }
  try {
    storage.setItem(
      PLAN_STORAGE_KEY,
      JSON.stringify({ version: PLAN_SCHEMA_VERSION, items: plans }),
    )
    return { ok: true, notice: '' }
  } catch {
    return { ok: false, notice: '本地存储写入失败（可能空间不足），方案未能保存' }
  }
}

let planSequence = 0

export function createPlanId(): string {
  planSequence += 1
  const random = Math.random().toString(36).slice(2, 7)
  return `plan-${Date.now().toString(36)}-${planSequence.toString(36)}${random}`
}

export interface PlanInput {
  name: string
  budget: number
  assets: { name: string; amount: number; code?: string | null }[]
  range: PlanRange
  benchmark: string
  rebalance?: string
}

export function createPlan(
  input: PlanInput,
  now: string = new Date().toISOString(),
): PortfolioPlan {
  const budget = sanitizeBudget(input.budget)
  return {
    id: createPlanId(),
    name: input.name.trim() || '未命名方案',
    budget,
    assets: input.assets.map((asset) => ({
      name: asset.name,
      code: asset.code ?? null,
      amount: sanitizeAmount(asset.amount),
      weight: weightOf(asset.amount, budget),
    })),
    range: input.range,
    benchmark: input.benchmark,
    rebalance: input.rebalance ?? REBALANCE_RULE,
    createdAt: now,
    updatedAt: now,
  }
}

/** 复制为独立方案：新 ID、新时间戳，资产数组深拷贝 */
export function clonePlan(
  plan: PortfolioPlan,
  name = `${plan.name} 副本`,
  now: string = new Date().toISOString(),
): PortfolioPlan {
  return {
    ...plan,
    id: createPlanId(),
    name: name.trim() || `${plan.name} 副本`,
    assets: plan.assets.map((asset) => ({ ...asset })),
    createdAt: now,
    updatedAt: now,
  }
}

export function planStateSignature(plan: {
  budget: number
  range: PlanRange
  benchmark: string
  assets: { name: string; amount: number }[]
}): string {
  return JSON.stringify({
    budget: roundAmount(plan.budget),
    range: plan.range,
    benchmark: plan.benchmark,
    assets: plan.assets.map((asset) => [asset.name, roundAmount(asset.amount)]),
  })
}
