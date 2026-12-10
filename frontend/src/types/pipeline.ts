export interface PipelineAssetFeatures {
  ret_1d: number | null
  ret_5d: number | null
  ret_20d: number | null
  vol_20: number | null
  vol_pct_120: number | null
  vol_samples: number
  ma_gap_20: number | null
  drawdown_60: number | null
}

export interface PipelineAssetState {
  trend: string
  vol_bucket: string
  label: string
  label_text: string
  features: PipelineAssetFeatures
}

export interface PipelineStateVotes {
  trend?: Record<string, number>
  vol?: Record<string, number>
}

export interface PipelineStateDetails {
  label_text?: string
  votes?: PipelineStateVotes
  consensus?: number
  required?: number
  core_count?: number
  core_assets?: string[]
  assets?: Record<string, PipelineAssetState>
}

export interface PipelineState {
  trade_date: string
  label: string
  trend: string
  vol_bucket: string
  confidence: number
  breadth_20: number | null
  details: PipelineStateDetails
  computed_at: string
  task_id: number | null
}

export interface PipelineAlert {
  id: number
  trade_date: string
  rule: string
  level: string
  scope: string
  value: number | null
  threshold: number | null
  message: string
  created_at: string
  task_id: number | null
}

export interface PipelineAlertListResponse {
  items: PipelineAlert[]
  /** 全库事件总数，不受筛选影响 */
  total: number
  /** 当前筛选条件的事件数 */
  filtered_total: number
  offset: number
  range: PipelineAlertRange
  summary: PipelineAlertSummary
}

export interface PipelineAlertRange {
  min_date: string | null
  max_date: string | null
  latest_date: string | null
  assets: string[]
  /** 最近有数据的交易日（按日期倒序），用于「近 N 个交易日」口径 */
  trading_dates: string[]
}

export interface PipelineAlertAssetStat {
  asset: string
  count: number
  high: number
  latest_date: string | null
}

export interface PipelineAlertSummary {
  high: number
  warning: number
  /** 受影响资产数（不含市场级的 MARKET） */
  assets: number
  days: number
  by_rule: Record<string, number>
  top_assets: PipelineAlertAssetStat[]
  peak_date: string | null
  peak_count: number
  /** 前一等长区间的同条件事件数；基准不足时为 null */
  previous_total: number | null
}
