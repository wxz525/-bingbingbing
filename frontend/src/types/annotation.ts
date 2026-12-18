export interface AnnotationSpec {
  spec_version: string
  event_types: { value: string; label: string }[]
  sentiments: { value: string; label: string }[]
  macro_meanings: { value: string; label: string }[]
  asset_classes: { value: string; label: string }[]
  directions: { value: string; label: string }[]
  confidences: { value: string; label: string }[]
  statuses: { value: string; label: string }[]
  horizons: { value: string; label: string }[]
  importances: { value: string; label: string }[]
  score_min: number
  score_max: number
  score_meaning: Record<string, string>
  horizon_definition?: Record<string, string>
  importance_definition?: Record<string, string>
  trainable_statuses: string[]
  annotator_roles: string[]
  reviewer_roles: string[]
  review_actions?: string[]
  annotate_actions?: string[]
  model_targets?: { name: string; label: string; kind: string; baseline: string }[]
  confidence_source?: string
}

export interface AnnotationAssetDirection {
  direction: string | null
  score: number | null
}

export interface AnnotationLabel {
  event_type: string | null
  sentiment: string | null
  macro_meaning: string[]
  asset_directions: Record<string, AnnotationAssetDirection>
  confidence: string | null
  rationale: string | null
  horizon: string | null
  importance: string | null
  period: string | null
  release_at: string | null
  event_at: string | null
  ingested_at: string | null
  event_group?: string | null
}

export interface AnnotationItem extends AnnotationLabel {
  event_id: string
  version: number
  status: string
  spec_version: string
  annotator: string | null
  reviewer: string | null
  annotated_at: string | null
  reviewed_at: string | null
  assignee?: string | null
  claimed_at?: string | null
  updated_at: string
}

export interface AnnotationEventListItem {
  event_id: string
  occur_date: string
  occur_time: string
  occur_datetime: string
  indicator_name: string
  home_country: number
  indicator_former: number | null
  indicator_forecast: number | null
  indicator_fact: number | null
  annotation_status: string
  event_type: string | null
  source_type?: 'calendar' | 'news' | 'summary'
  source?: string | null
  category?: string | null
  category_label?: string | null
}

export interface AnnotationEventListResponse {
  items: AnnotationEventListItem[]
  total: number
  limit: number
  offset: number
}

export interface AnnotationPrediction {
  event_id: string
  model_version: string
  source: string
  event_type: string | null
  macro_meaning: string[]
  asset_directions: Record<string, AnnotationAssetDirection>
  confidence: string | null
  rationale: string | null
  created_at: string
}

export interface AnnotationHistoryItem {
  id: number
  event_id: string
  version: number
  status: string
  snapshot: Record<string, unknown>
  action: string
  actor: string | null
  note: string | null
  created_at: string
}

export interface AnnotationDetailResponse {
  event: Record<string, unknown> | null
  annotation: AnnotationItem | null
  predictions: AnnotationPrediction[]
  history: AnnotationHistoryItem[]
}

export interface AnnotationStatsResponse {
  total: number
  by_status: Record<string, number>
  by_event_type: Record<string, number>
  confirmed_count: number
  trainable: number
}

export interface AnnotationModelRun {
  model_version: string
  spec_version: string
  feature_version: string
  train_start: string | null
  train_end: string | null
  test_start: string | null
  test_end: string | null
  sample_count: number
  train_count: number
  test_count: number
  metrics: Record<string, unknown> | null
  per_class: Record<string, unknown> | null
  warnings: string[]
  is_active: boolean
  created_at: string
}
