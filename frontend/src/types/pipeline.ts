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

export interface PipelineTiming {
  p50: number
  p95: number
  mean: number
  max: number
  total: number
}

export interface PipelineTaskResult {
  bars_processed?: number
  start_date?: string
  end_date?: string
  alerts_created?: number
  duration_ms?: number
  per_bar_ms?: PipelineTiming
  latest_state?: {
    trade_date: string | null
    label: string | null
    confidence: number | null
    breadth_20: number | null
  }
}

export type PipelineTaskStatus = 'pending' | 'running' | 'succeeded' | 'failed'

export interface PipelineTask {
  id: number
  task_type: string
  status: PipelineTaskStatus
  params: Record<string, unknown>
  result: PipelineTaskResult | null
  error: string | null
  attempts: number
  max_attempts: number
  worker: string | null
  created_at: string
  started_at: string | null
  finished_at: string | null
}

export interface PipelineTaskListResponse {
  items: PipelineTask[]
}

export interface PipelineAlertListResponse {
  items: PipelineAlert[]
  total: number
}

export interface PipelineDemoSeedResponse {
  assets: string[]
  rows: number
  start_date: string
  end_date: string
  seed: number | null
}

export interface PipelineDemoPurgeResponse {
  assets: number
  rows: number
}
