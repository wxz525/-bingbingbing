import type {
  NewsDetail,
  NewsListResponse,
  NewsMeta,
  SentimentOverviewResponse,
  SentimentSeriesResponse,
  SummaryDetail,
  SummaryListResponse,
} from '@/types/news'
import { fetchJson } from '@/api/http'

export const NEWS_PATHS = {
  meta: '/api/v1/news/meta',
  list: '/api/v1/news',
  detail: (newsId: string) => `/api/v1/news/${encodeURIComponent(newsId)}`,
  summaries: '/api/v1/summaries',
  summaryDetail: (name: string) => `/api/v1/summaries/${encodeURIComponent(name)}`,
  sentimentOverview: '/api/v1/sentiment/overview',
  sentimentSeries: '/api/v1/sentiment/series',
}

function requestJson<T>(path: string, signal?: AbortSignal): Promise<T> {
  return fetchJson<T>(path, { signal, fallbackMessage: '资讯数据加载失败' })
}

export function getNewsMeta(signal?: AbortSignal): Promise<NewsMeta> {
  return requestJson<NewsMeta>(NEWS_PATHS.meta, signal)
}

export function listNews(
  params: {
    keyword?: string
    start?: string
    end?: string
    topics?: string[]
    level?: string[]
    sentiment?: string[]
    page?: number
    pageSize?: number
  } = {},
  signal?: AbortSignal,
): Promise<NewsListResponse> {
  const search = new URLSearchParams()
  if (params.keyword) {
    search.set('q', params.keyword)
  }
  if (params.start) {
    search.set('start', params.start)
  }
  if (params.end) {
    search.set('end', params.end)
  }
  if (params.topics && params.topics.length) {
    search.set('topics', params.topics.join(','))
  }
  if (params.level && params.level.length) {
    search.set('level', params.level.join(','))
  }
  if (params.sentiment && params.sentiment.length) {
    search.set('sentiment', params.sentiment.join(','))
  }
  search.set('page', String(params.page ?? 1))
  search.set('page_size', String(params.pageSize ?? 20))
  return requestJson<NewsListResponse>(`${NEWS_PATHS.list}?${search.toString()}`, signal)
}

export function getNews(newsId: string, signal?: AbortSignal): Promise<NewsDetail> {
  return requestJson<NewsDetail>(NEWS_PATHS.detail(newsId), signal)
}

export function listSummaries(
  params: {
    keyword?: string
    topics?: string[]
    level?: string[]
    sentiment?: string[]
    start?: string
    end?: string
    page?: number
    pageSize?: number
  } = {},
  signal?: AbortSignal,
): Promise<SummaryListResponse> {
  const search = new URLSearchParams()
  if (params.keyword) {
    search.set('q', params.keyword)
  }
  if (params.topics && params.topics.length) {
    search.set('topics', params.topics.join(','))
  }
  if (params.level && params.level.length) {
    search.set('level', params.level.join(','))
  }
  if (params.sentiment && params.sentiment.length) {
    search.set('sentiment', params.sentiment.join(','))
  }
  if (params.start) {
    search.set('start', params.start)
  }
  if (params.end) {
    search.set('end', params.end)
  }
  search.set('page', String(params.page ?? 1))
  search.set('page_size', String(params.pageSize ?? 20))
  return requestJson<SummaryListResponse>(`${NEWS_PATHS.summaries}?${search.toString()}`, signal)
}

export function getSummary(name: string, signal?: AbortSignal): Promise<SummaryDetail> {
  return requestJson<SummaryDetail>(NEWS_PATHS.summaryDetail(name), signal)
}

export function getSentimentOverview(signal?: AbortSignal): Promise<SentimentOverviewResponse> {
  return requestJson<SentimentOverviewResponse>(NEWS_PATHS.sentimentOverview, signal)
}

export function getSentimentSeries(
  params: { topic: string; start?: string; end?: string; bucket?: string },
  signal?: AbortSignal,
): Promise<SentimentSeriesResponse> {
  const search = new URLSearchParams()
  search.set('topic', params.topic)
  if (params.start) {
    search.set('start', params.start)
  }
  if (params.end) {
    search.set('end', params.end)
  }
  search.set('bucket', params.bucket ?? 'week')
  return requestJson<SentimentSeriesResponse>(`${NEWS_PATHS.sentimentSeries}?${search.toString()}`, signal)
}
