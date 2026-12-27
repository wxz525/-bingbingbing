import type {
  MarketAssetListResponse,
  MarketCompareResponse,
  MarketIndicator,
  MarketIndicatorListResponse,
  MarketRankingResponse,
  MarketSeries,
} from '@/types/market'
import { fetchJson } from '@/api/http'

export const MARKET_PATHS = {
  assets: '/api/v1/market/assets',
  series: (name: string) => `/api/v1/market/series/${encodeURIComponent(name)}`,
  compare: (names: string[], days: number | null) =>
    `/api/v1/market/compare?names=${encodeURIComponent(names.join(','))}${days === null ? '' : `&days=${days}`}`,
  ranking: (days: number | null) =>
    days === null ? '/api/v1/market/ranking' : `/api/v1/market/ranking?days=${days}`,
  indicators: (days: number | null) =>
    days === null ? '/api/v1/market/indicators' : `/api/v1/market/indicators?days=${days}`,
  indicator: (key: string, days: number | null) =>
    `/api/v1/market/indicators/${encodeURIComponent(key)}${days === null ? '' : `?days=${days}`}`,
}

function requestJson<T>(path: string, signal?: AbortSignal): Promise<T> {
  return fetchJson<T>(path, { signal, fallbackMessage: '行情数据加载失败' })
}

export function listMarketAssets(signal?: AbortSignal): Promise<MarketAssetListResponse> {
  return requestJson<MarketAssetListResponse>(MARKET_PATHS.assets, signal)
}

export function getMarketSeries(name: string, signal?: AbortSignal): Promise<MarketSeries> {
  return requestJson<MarketSeries>(MARKET_PATHS.series(name), signal)
}

export function getMarketCompare(
  names: string[],
  days: number | null,
  signal?: AbortSignal,
): Promise<MarketCompareResponse> {
  return requestJson<MarketCompareResponse>(MARKET_PATHS.compare(names, days), signal)
}

export function getMarketRanking(
  days: number | null,
  signal?: AbortSignal,
): Promise<MarketRankingResponse> {
  return requestJson<MarketRankingResponse>(MARKET_PATHS.ranking(days), signal)
}

export function getMarketIndicators(
  days: number | null,
  signal?: AbortSignal,
): Promise<MarketIndicatorListResponse> {
  return requestJson<MarketIndicatorListResponse>(MARKET_PATHS.indicators(days), signal)
}

export function getMarketIndicator(
  key: string,
  days: number | null,
  signal?: AbortSignal,
): Promise<MarketIndicator> {
  return requestJson<MarketIndicator>(MARKET_PATHS.indicator(key, days), signal)
}
