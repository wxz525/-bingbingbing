<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'

import {
  getNews,
  getNewsMeta,
  getSentimentOverview,
  getSentimentSeries,
  getSummary,
  listNews,
  listSummaries,
} from '@/api/news'
import type {
  NewsDetail,
  NewsListItem,
  NewsMeta,
  SentimentOverviewResponse,
  SentimentSeriesResponse,
  SummaryDetail,
  SummaryListItem,
} from '@/types/news'
import { ApiRequestError } from '@/api/http'
import { isAbortError } from '@/utils/format'
import { renderMarkdown } from '@/utils/markdown'
import SentimentChart from '@/components/SentimentChart.vue'

const NEWS_PAGE_SIZE = 20
const SUMMARY_PAGE_SIZE = 20
const POLL_INTERVAL = 5000
/** 新闻情绪强度图暂时隐藏，保留组件与接口以便后续恢复 */
const SHOW_SENTIMENT_CHART = false

const TOPIC_OPTIONS = [
  { value: 'macro', label: '宏观政策' },
  { value: 'tech', label: '科技/半导体' },
  { value: 'pharma', label: '医药/医疗' },
  { value: 'energy', label: '能源/资源' },
  { value: 'finance', label: '金融/资本市场' },
  { value: 'consumer', label: '消费/白酒' },
  { value: 'infrastructure', label: '基建/周期' },
  { value: 'event', label: '事件/地缘' },
  { value: 'capital_flow', label: '资金面情报' },
]
const LEVEL_OPTIONS = [
  { value: 'macro', label: '宏观市场' },
  { value: 'sector', label: '细分市场/行业' },
  { value: 'single', label: '个股/公司' },
]
const SENTIMENT_OPTIONS = [
  { value: 'bullish', label: '利好' },
  { value: 'neutral', label: '中性' },
  { value: 'bearish', label: '利空' },
]
const TOPIC_LABEL: Record<string, string> = Object.fromEntries(
  TOPIC_OPTIONS.map((o) => [o.value, o.label]),
)
const LEVEL_LABEL: Record<string, string> = Object.fromEntries(
  LEVEL_OPTIONS.map((o) => [o.value, o.label]),
)
const SENTIMENT_TYPE: Record<string, 'success' | 'info' | 'danger'> = {
  bullish: 'danger',
  neutral: 'info',
  bearish: 'success',
}

const activeSection = ref<'news' | 'summaries' | 'sentiment'>('news')

const newsMeta = ref<NewsMeta | null>(null)
const newsKeyword = ref('')
const newsRange = ref<[string, string] | null>(null)
const newsTopics = ref<string[]>([])
const newsLevels = ref<string[]>([])
const newsSentiments = ref<string[]>([])
const newsItems = ref<NewsListItem[]>([])
const newsTotal = ref(0)
const newsPage = ref(1)
const newsLoading = ref(false)
const newsError = ref('')
const selectedNewsId = ref('')
const newsDetail = ref<NewsDetail | null>(null)
const newsDetailLoading = ref(false)
const newsDetailError = ref('')

const summaryKeyword = ref('')
const summaryTopic = ref<string>('')
const summaryLevel = ref<string>('')
const summarySentiment = ref<string>('')
const summaryItems = ref<SummaryListItem[]>([])
const summaryTotal = ref(0)
const summaryPage = ref(1)
const summaryLoading = ref(false)
const summaryError = ref('')
const selectedSummaryName = ref('')
const summaryDetail = ref<SummaryDetail | null>(null)
const summaryDetailLoading = ref(false)
const summaryDetailError = ref('')
const relatedNews = ref<NewsListItem[]>([])
const relatedNewsLoading = ref(false)
const expandedRelatedId = ref<string | null>(null)
const relatedNewsDetail = ref<Record<string, NewsDetail>>({})
const relatedNewsDetailLoading = ref<Record<string, boolean>>({})

const sentimentOverview = ref<SentimentOverviewResponse | null>(null)
const sentimentOverviewLoading = ref(false)
const sentimentSeries = ref<SentimentSeriesResponse | null>(null)
const sentimentTopic = ref('tech')
const sentimentBucket = ref<'day' | 'week'>('week')
const sentimentRange = ref<[string, string] | null>(null)
const sentimentLoading = ref(false)
const sentimentError = ref('')

const expandedTopics = ref<string[]>([])
const eventTopic = ref('')
const eventSentiment = ref('')
const eventRange = ref<[string, string] | null>(null)
const eventItems = ref<NewsListItem[]>([])
const eventLoading = ref(false)
const eventError = ref('')

let newsController: AbortController | null = null
let summaryController: AbortController | null = null
let sentimentController: AbortController | null = null
let newsListRequestId = 0
let newsDetailRequestId = 0
let summaryListRequestId = 0
let summaryDetailRequestId = 0
let sentimentRequestId = 0
let pollTimer: number | null = null

const isIndexing = computed(() => newsMeta.value?.status === 'building')
const indexMissing = computed(() => newsMeta.value?.status === 'missing')
const indexFailed = computed(() => newsMeta.value?.status === 'error')
const metaSummary = computed(() => {
  const meta = newsMeta.value
  if (!meta || !meta.total) {
    return ''
  }
  const range =
    meta.min_date && meta.max_date ? `${meta.min_date} ~ ${meta.max_date}` : '日期未知'
  return `共 ${meta.total.toLocaleString('zh-CN')} 条 · ${range} · ${meta.source_count} 个来源`
})
const summaryHtml = computed(() =>
  summaryDetail.value ? renderMarkdown(summaryDetail.value.content) : '',
)

function toErrorMessage(error: unknown, fallback: string): string {
  if (error instanceof ApiRequestError) {
    return error.message
  }
  return fallback
}

function stopPolling(): void {
  if (pollTimer !== null) {
    window.clearInterval(pollTimer)
    pollTimer = null
  }
}

function startPolling(): void {
  if (pollTimer !== null) {
    return
  }
  pollTimer = window.setInterval(() => {
    void refreshWhileIndexing()
  }, POLL_INTERVAL)
}

async function refreshWhileIndexing(): Promise<void> {
  await loadNewsMeta()
  if (!isIndexing.value) {
    stopPolling()
  }
  await loadNews()
}

async function loadNewsMeta(): Promise<void> {
  try {
    const meta = await getNewsMeta()
    newsMeta.value = meta
    if (meta.status === 'building') {
      startPolling()
    } else {
      stopPolling()
    }
  } catch {
    // 元信息失败不阻塞列表展示，列表请求会给出具体错误。
  }
}

async function loadNews(): Promise<void> {
  newsLoading.value = true
  newsError.value = ''
  const requestId = ++newsListRequestId
  try {
    const response = await listNews({
      keyword: newsKeyword.value.trim() || undefined,
      start: newsRange.value?.[0],
      end: newsRange.value?.[1],
      topics: newsTopics.value.length ? newsTopics.value : undefined,
      level: newsLevels.value.length ? newsLevels.value : undefined,
      sentiment: newsSentiments.value.length ? newsSentiments.value : undefined,
      page: newsPage.value,
      pageSize: NEWS_PAGE_SIZE,
    })
    if (requestId !== newsListRequestId) {
      return
    }
    newsItems.value = response.items
    newsTotal.value = response.total
  } catch (error) {
    if (isAbortError(error) || requestId !== newsListRequestId) {
      return
    }
    newsItems.value = []
    newsTotal.value = 0
    newsError.value = toErrorMessage(error, '新闻列表加载失败，请稍后重试')
  } finally {
    if (requestId === newsListRequestId) {
      newsLoading.value = false
    }
  }
}

function searchNews(): void {
  newsPage.value = 1
  newsController?.abort()
  selectedNewsId.value = ''
  newsDetail.value = null
  newsDetailError.value = ''
  void loadNews()
}

function resetNews(): void {
  newsKeyword.value = ''
  newsRange.value = null
  newsTopics.value = []
  newsLevels.value = []
  newsSentiments.value = []
  searchNews()
}

/** 网状筛选：点击即切换选中并立即生效，同一维度内多选为「或」关系 */
function toggleNewsFilter(dimension: 'topics' | 'levels' | 'sentiments', value: string): void {
  const target =
    dimension === 'topics'
      ? newsTopics
      : dimension === 'levels'
        ? newsLevels
        : newsSentiments
  target.value = target.value.includes(value)
    ? target.value.filter((item) => item !== value)
    : [...target.value, value]
  searchNews()
}

function changeNewsPage(page: number): void {
  newsPage.value = page
  void loadNews()
}

async function selectNews(item: NewsListItem): Promise<void> {
  selectedNewsId.value = item.id
  newsController?.abort()
  const controller = new AbortController()
  newsController = controller
  const requestId = ++newsDetailRequestId
  newsDetail.value = null
  newsDetailError.value = ''
  newsDetailLoading.value = true
  try {
    const response = await getNews(item.id, controller.signal)
    if (requestId !== newsDetailRequestId) {
      return
    }
    newsDetail.value = response
  } catch (error) {
    if (isAbortError(error) || requestId !== newsDetailRequestId) {
      return
    }
    newsDetailError.value = toErrorMessage(error, '新闻正文加载失败，请稍后重试')
  } finally {
    if (requestId === newsDetailRequestId) {
      newsDetailLoading.value = false
    }
  }
}

async function loadSummaries(): Promise<void> {
  summaryLoading.value = true
  summaryError.value = ''
  const requestId = ++summaryListRequestId
  try {
    const response = await listSummaries({
      keyword: summaryKeyword.value.trim() || undefined,
      topic: summaryTopic.value || undefined,
      level: summaryLevel.value || undefined,
      sentiment: summarySentiment.value || undefined,
      page: summaryPage.value,
      pageSize: SUMMARY_PAGE_SIZE,
    })
    if (requestId !== summaryListRequestId) {
      return
    }
    summaryItems.value = response.items
    summaryTotal.value = response.total
  } catch (error) {
    if (isAbortError(error) || requestId !== summaryListRequestId) {
      return
    }
    summaryItems.value = []
    summaryTotal.value = 0
    summaryError.value = toErrorMessage(error, '资金流摘要加载失败，请稍后重试')
  } finally {
    if (requestId === summaryListRequestId) {
      summaryLoading.value = false
    }
  }
}

function searchSummaries(): void {
  summaryPage.value = 1
  summaryController?.abort()
  selectedSummaryName.value = ''
  summaryDetail.value = null
  summaryDetailError.value = ''
  void loadSummaries()
}

function resetSummaries(): void {
  summaryKeyword.value = ''
  summaryTopic.value = ''
  summaryLevel.value = ''
  summarySentiment.value = ''
  searchSummaries()
}

function changeSummaryPage(page: number): void {
  summaryPage.value = page
  void loadSummaries()
}

async function selectSummary(item: SummaryListItem): Promise<void> {
  selectedSummaryName.value = item.name
  summaryController?.abort()
  relatedNews.value = []
  relatedNewsLoading.value = false
  const controller = new AbortController()
  summaryController = controller
  const requestId = ++summaryDetailRequestId
  summaryDetail.value = null
  summaryDetailError.value = ''
  summaryDetailLoading.value = true
  try {
    const response = await getSummary(item.name, controller.signal)
    if (requestId !== summaryDetailRequestId) {
      return
    }
    summaryDetail.value = response
    void loadRelatedNews(response)
  } catch (error) {
    if (isAbortError(error) || requestId !== summaryDetailRequestId) {
      return
    }
    summaryDetailError.value = toErrorMessage(error, '摘要内容加载失败，请稍后重试')
  } finally {
    if (requestId === summaryDetailRequestId) {
      summaryDetailLoading.value = false
    }
  }
}

async function loadRelatedNews(summary: SummaryDetail): Promise<void> {
  if (!summary.topics.length && !summary.date) {
    return
  }
  relatedNewsLoading.value = true
  try {
    let start: string | undefined
    let end: string | undefined
    if (summary.date) {
      const d = new Date(summary.date)
      const fmt = (dt: Date) => {
        const y = dt.getFullYear()
        const m = String(dt.getMonth() + 1).padStart(2, '0')
        const day = String(dt.getDate()).padStart(2, '0')
        return `${y}-${m}-${day}`
      }
      const before = new Date(d.getTime() - 7 * 86400000)
      const after = new Date(d.getTime() + 7 * 86400000)
      start = fmt(before)
      end = fmt(after)
    }
    // 取前 3 个 topic，过滤掉 capital_flow（太泛）避免匹配过多噪音
    const topicFiltered = summary.topics.filter((t) => t !== 'capital_flow').slice(0, 3)
    if (!topicFiltered.length) {
      return
    }
    const response = await listNews({
      topics: topicFiltered,
      start,
      end,
      pageSize: 10,
    })
    relatedNews.value = response.items
  } catch (error) {
    if (isAbortError(error)) {
      return
    }
    relatedNews.value = []
  } finally {
    relatedNewsLoading.value = false
  }
}

async function toggleRelatedNews(item: NewsListItem): Promise<void> {
  const isExpanded = expandedRelatedId.value === item.id
  if (isExpanded) {
    expandedRelatedId.value = null
    return
  }
  expandedRelatedId.value = item.id
  if (relatedNewsDetail.value[item.id] || relatedNewsDetailLoading.value[item.id]) {
    return
  }
  relatedNewsDetailLoading.value = { ...relatedNewsDetailLoading.value, [item.id]: true }
  try {
    const response = await getNews(item.id)
    relatedNewsDetail.value = { ...relatedNewsDetail.value, [item.id]: response }
  } catch (error) {
    if (isAbortError(error)) {
      return
    }
    relatedNewsDetail.value = { ...relatedNewsDetail.value, [item.id]: { ...item, content: '' } }
  } finally {
    const next = { ...relatedNewsDetailLoading.value }
    delete next[item.id]
    relatedNewsDetailLoading.value = next
  }
}

async function loadSentimentOverview(): Promise<void> {
  sentimentOverviewLoading.value = true
  try {
    sentimentOverview.value = await getSentimentOverview()
  } catch (error) {
    if (isAbortError(error)) {
      return
    }
    sentimentOverview.value = null
  } finally {
    sentimentOverviewLoading.value = false
  }
}

async function loadSentimentSeries(): Promise<void> {
  sentimentLoading.value = true
  sentimentError.value = ''
  const requestId = ++sentimentRequestId
  sentimentController?.abort()
  const controller = new AbortController()
  sentimentController = controller
  try {
    const response = await getSentimentSeries(
      {
        topic: sentimentTopic.value,
        start: sentimentRange.value?.[0],
        end: sentimentRange.value?.[1],
        bucket: sentimentBucket.value,
      },
      controller.signal,
    )
    if (requestId !== sentimentRequestId) {
      return
    }
    sentimentSeries.value = response
  } catch (error) {
    if (isAbortError(error) || requestId !== sentimentRequestId) {
      return
    }
    sentimentSeries.value = null
    sentimentError.value = toErrorMessage(error, '情绪指数加载失败，请稍后重试')
  } finally {
    if (requestId === sentimentRequestId) {
      sentimentLoading.value = false
    }
  }
}

function reloadSentimentSeries(): void {
  void loadSentimentSeries()
}

function selectSentimentTopic(topic: string): void {
  sentimentTopic.value = topic
  reloadSentimentSeries()
}

function isTopicExpanded(topic: string): boolean {
  return expandedTopics.value.includes(topic)
}

function toggleTopicDetail(topic: string): void {
  expandedTopics.value = isTopicExpanded(topic)
    ? expandedTopics.value.filter((item) => item !== topic)
    : [...expandedTopics.value, topic]
}

/** 重要市场事件：直接复用已有新闻列表，不构造未经整理的结构化事件 */
async function loadEvents(): Promise<void> {
  eventLoading.value = true
  eventError.value = ''
  try {
    const response = await listNews({
      topics: eventTopic.value ? [eventTopic.value] : undefined,
      sentiment: eventSentiment.value ? [eventSentiment.value] : undefined,
      start: eventRange.value?.[0],
      end: eventRange.value?.[1],
      pageSize: 8,
    })
    eventItems.value = response.items
  } catch (error) {
    if (isAbortError(error)) {
      return
    }
    eventItems.value = []
    eventError.value = toErrorMessage(error, '重要事件加载失败，请稍后重试')
  } finally {
    eventLoading.value = false
  }
}

function openEvent(item: NewsListItem): void {
  activeSection.value = 'news'
  newsKeyword.value = ''
  newsRange.value = null
  newsTopics.value = []
  newsLevels.value = []
  newsSentiments.value = []
  newsPage.value = 1
  newsItems.value = []
  void loadNews()
  void selectNews(item)
}

function formatCount(value: number): string {
  if (value >= 10000) {
    return `${(value / 10000).toFixed(1)} 万`
  }
  return String(value)
}

function share(part: number, total: number): string {
  if (!total) {
    return '0%'
  }
  return `${((part / total) * 100).toFixed(2)}%`
}

function shareText(part: number, total: number): string {
  if (!total) {
    return '0%'
  }
  return `${((part / total) * 100).toFixed(1)}%`
}

onMounted(() => {
  void loadNewsMeta()
  void loadNews()
  void loadSummaries()
  void loadSentimentOverview()
  void loadSentimentSeries()
  void loadEvents()
})

onBeforeUnmount(() => {
  stopPolling()
  newsController?.abort()
  summaryController?.abort()
  sentimentController?.abort()
})
</script>

<template>
  <div class="news-center" data-testid="news-center-view">
    <header class="macro-head">
      <div>
        <h1 class="macro-head__title">宏观与事件</h1>
      </div>
      <div class="macro-head__note">
        <span class="macro-head__note-title">数据说明</span>
        <span>
          当前仅展示资讯与情绪数据，未包含 CPI、PMI、政策利率等结构化宏观指标，
          也没有经济日历、预测值与实际公布值对照。
        </span>
      </div>
    </header>

    <el-tabs v-model="activeSection" class="news-center__tabs">
      <el-tab-pane label="新闻资讯" name="news">
        <div class="news-layout">
          <div class="news-filters__sentiment">
            <span class="news-filters__label">全部情绪</span>
            <div class="news-filters__chips news-filters__chips--vertical">
              <button
                v-for="opt in SENTIMENT_OPTIONS"
                :key="opt.value"
                type="button"
                class="news-chip"
                :class="{ 'is-active': newsSentiments.includes(opt.value) }"
                @click="toggleNewsFilter('sentiments', opt.value)"
              >
                {{ opt.label }}
              </button>
            </div>
          </div>
          <div class="news-layout__main">
          <div class="news-filters__row news-filters__row--topics">
            <span class="news-filters__label">全部主题</span>
            <div class="news-filters__chips">
              <button
                v-for="opt in TOPIC_OPTIONS"
                :key="opt.value"
                type="button"
                class="news-chip"
                :class="{ 'is-active': newsTopics.includes(opt.value) }"
                @click="toggleNewsFilter('topics', opt.value)"
              >
                {{ opt.label }}
              </button>
            </div>
          </div>
          <div class="news-filters__row">
            <span class="news-filters__label">全部层级</span>
            <div class="news-filters__chips">
              <button
                v-for="opt in LEVEL_OPTIONS"
                :key="opt.value"
                type="button"
                class="news-chip"
                :class="{ 'is-active': newsLevels.includes(opt.value) }"
                @click="toggleNewsFilter('levels', opt.value)"
              >
                {{ opt.label }}
              </button>
            </div>
          </div>

        <div class="news-toolbar">
          <el-input
            v-model="newsKeyword"
            class="news-toolbar__search"
            placeholder="搜索新闻标题或来源"
            clearable
            @keyup.enter="searchNews"
          />
          <el-date-picker
            v-model="newsRange"
            type="daterange"
            value-format="YYYY-MM-DD"
            start-placeholder="开始日期"
            end-placeholder="结束日期"
            class="news-toolbar__range"
          />
          <el-button type="primary" @click="searchNews">查询</el-button>
          <el-button @click="resetNews">重置</el-button>
          <span v-if="metaSummary && !isIndexing" class="news-toolbar__stats">{{ metaSummary }}</span>
        </div>

        <el-alert
          v-if="indexMissing"
          class="news-center__alert"
          type="warning"
          :closable="false"
          show-icon
          title="未找到新闻数据文件（data/新闻/无标题.csv），请确认数据目录后重启后端"
        />
        <el-alert
          v-else-if="indexFailed"
          class="news-center__alert"
          type="error"
          :closable="false"
          show-icon
          title="新闻索引构建失败，请查看后端日志后重启服务"
        />
        <el-alert
          v-else-if="isIndexing"
          class="news-center__alert"
          type="info"
          :closable="false"
          show-icon
          :title="`新闻索引正在后台构建，已处理 ${(newsMeta?.indexed_rows ?? 0).toLocaleString('zh-CN')} 条；构建完成后可检索全部新闻`"
        />
        <el-alert
          v-if="newsError"
          class="news-center__alert"
          type="error"
          :closable="false"
          show-icon
          :title="newsError"
        />

        <div class="news-body">
          <section class="news-list" v-loading="newsLoading">
            <button
              v-for="item in newsItems"
              :key="item.id"
              type="button"
              class="news-item"
              :class="{ 'news-item--active': item.id === selectedNewsId }"
              @click="selectNews(item)"
            >
              <span class="news-item__title">{{ item.title }}</span>
              <span class="news-item__meta">
                <span>{{ item.date ?? '日期未知' }}</span>
                <span v-if="item.source">{{ item.source }}</span>
                <span v-if="item.stocks.length" class="news-item__stocks">
                  {{ item.stocks.length }} 只个股
                </span>
              </span>
              <span v-if="item.sentiment || item.topics.length" class="news-item__tags">
                <el-tag
                  v-if="item.sentiment && SENTIMENT_TYPE[item.sentiment]"
                  :type="SENTIMENT_TYPE[item.sentiment]"
                  size="small"
                  effect="light"
                  round
                >
                  {{ SENTIMENT_OPTIONS.find((o) => o.value === item.sentiment)?.label ?? item.sentiment }}
                </el-tag>
                <el-tag
                  v-for="topic in item.topics"
                  :key="topic"
                  size="small"
                  effect="plain"
                  round
                >
                  {{ TOPIC_LABEL[topic] ?? topic }}
                </el-tag>
              </span>
            </button>

            <el-empty
              v-if="!newsItems.length && !newsLoading"
              :description="isIndexing ? '索引构建中，暂无数据' : '没有匹配的新闻'"
              :image-size="80"
            />

            <el-pagination
              v-if="newsTotal > NEWS_PAGE_SIZE"
              class="news-list__pagination"
              layout="prev, pager, next"
              small
              :total="newsTotal"
              :page-size="NEWS_PAGE_SIZE"
              :current-page="newsPage"
              @current-change="changeNewsPage"
            />
          </section>

          <section class="news-detail" v-loading="newsDetailLoading">
            <el-alert
              v-if="newsDetailError"
              type="error"
              :closable="false"
              show-icon
              :title="newsDetailError"
            />
            <template v-else-if="newsDetail">
              <h2 class="news-detail__title">{{ newsDetail.title }}</h2>
              <div class="news-detail__meta">
                <span>{{ newsDetail.date ?? '日期未知' }}</span>
                <span v-if="newsDetail.source">来源：{{ newsDetail.source }}</span>
                <span v-if="newsDetail.market_level">层级：{{ LEVEL_LABEL[newsDetail.market_level] ?? newsDetail.market_level }}</span>
              </div>
              <div v-if="newsDetail.sentiment || newsDetail.topics.length" class="news-detail__tags">
                <el-tag
                  v-if="newsDetail.sentiment && SENTIMENT_TYPE[newsDetail.sentiment]"
                  :type="SENTIMENT_TYPE[newsDetail.sentiment]"
                  effect="light"
                  round
                >
                  {{ SENTIMENT_OPTIONS.find((o) => o.value === newsDetail!.sentiment)?.label ?? newsDetail!.sentiment }}
                </el-tag>
                <el-tag
                  v-for="topic in newsDetail.topics"
                  :key="topic"
                  effect="plain"
                  round
                >
                  {{ TOPIC_LABEL[topic] ?? topic }}
                </el-tag>
              </div>
              <div v-if="newsDetail.stocks.length" class="news-detail__stocks">
                <el-tag
                  v-for="code in newsDetail.stocks"
                  :key="code"
                  size="small"
                  type="info"
                  effect="plain"
                >
                  {{ code }}
                </el-tag>
              </div>
              <div class="news-detail__content">{{ newsDetail.content }}</div>
            </template>
            <el-empty v-else description="选择左侧新闻查看正文" :image-size="100" />
          </section>
        </div>
          </div>
        </div>
      </el-tab-pane>

      <el-tab-pane label="资金流摘要" name="summaries">
        <div class="news-toolbar">
          <el-input
            v-model="summaryKeyword"
            class="news-toolbar__search"
            placeholder="搜索摘要标题或机构"
            clearable
            @keyup.enter="searchSummaries"
          />
          <el-select
            v-model="summaryTopic"
            placeholder="全部主题"
            clearable
            class="news-toolbar__filter"
            @change="searchSummaries"
          >
            <el-option
              v-for="opt in TOPIC_OPTIONS"
              :key="opt.value"
              :value="opt.value"
              :label="opt.label"
            />
          </el-select>
          <el-select
            v-model="summaryLevel"
            placeholder="全部层级"
            clearable
            class="news-toolbar__filter"
            @change="searchSummaries"
          >
            <el-option
              v-for="opt in LEVEL_OPTIONS"
              :key="opt.value"
              :value="opt.value"
              :label="opt.label"
            />
          </el-select>
          <el-select
            v-model="summarySentiment"
            placeholder="全部情绪"
            clearable
            class="news-toolbar__filter"
            @change="searchSummaries"
          >
            <el-option
              v-for="opt in SENTIMENT_OPTIONS"
              :key="opt.value"
              :value="opt.value"
              :label="opt.label"
            />
          </el-select>
          <el-button type="primary" @click="searchSummaries">查询</el-button>
          <el-button @click="resetSummaries">重置</el-button>
          <span class="news-toolbar__stats">共 {{ summaryTotal }} 篇摘要</span>
        </div>

        <el-alert
          v-if="summaryError"
          class="news-center__alert"
          type="error"
          :closable="false"
          show-icon
          :title="summaryError"
        />

        <div class="news-body">
          <section class="news-list" v-loading="summaryLoading">
            <button
              v-for="item in summaryItems"
              :key="item.name"
              type="button"
              class="news-item"
              :class="{ 'news-item--active': item.name === selectedSummaryName }"
              @click="selectSummary(item)"
            >
              <span class="news-item__title">{{ item.title }}</span>
              <span class="news-item__meta">
                <span>{{ item.date ?? '日期未知' }}</span>
                <span v-if="item.institution">{{ item.institution }}</span>
              </span>
              <span v-if="item.sentiment || item.topics.length" class="news-item__tags">
                <el-tag
                  v-if="item.sentiment && SENTIMENT_TYPE[item.sentiment]"
                  :type="SENTIMENT_TYPE[item.sentiment]"
                  size="small"
                  effect="light"
                  round
                >
                  {{ SENTIMENT_OPTIONS.find((o) => o.value === item.sentiment)?.label ?? item.sentiment }}
                </el-tag>
                <el-tag
                  v-for="topic in item.topics"
                  :key="topic"
                  size="small"
                  effect="plain"
                  round
                >
                  {{ TOPIC_LABEL[topic] ?? topic }}
                </el-tag>
              </span>
            </button>

            <el-empty
              v-if="!summaryItems.length && !summaryLoading"
              description="没有匹配的资金流摘要"
              :image-size="80"
            />

            <el-pagination
              v-if="summaryTotal > SUMMARY_PAGE_SIZE"
              class="news-list__pagination"
              layout="prev, pager, next"
              small
              :total="summaryTotal"
              :page-size="SUMMARY_PAGE_SIZE"
              :current-page="summaryPage"
              @current-change="changeSummaryPage"
            />
          </section>

          <section class="news-detail" v-loading="summaryDetailLoading">
            <el-alert
              v-if="summaryDetailError"
              type="error"
              :closable="false"
              show-icon
              :title="summaryDetailError"
            />
            <template v-else-if="summaryDetail">
              <h2 class="news-detail__title">{{ summaryDetail.title }}</h2>
              <div class="news-detail__meta">
                <span>{{ summaryDetail.date ?? '日期未知' }}</span>
                <span v-if="summaryDetail.institution">
                  机构：{{ summaryDetail.institution }}
                </span>
                <span v-if="summaryDetail.market_level">层级：{{ LEVEL_LABEL[summaryDetail.market_level] ?? summaryDetail.market_level }}</span>
              </div>
              <div v-if="summaryDetail.sentiment || summaryDetail.topics.length" class="news-detail__tags">
                <el-tag
                  v-if="summaryDetail.sentiment && SENTIMENT_TYPE[summaryDetail.sentiment]"
                  :type="SENTIMENT_TYPE[summaryDetail.sentiment]"
                  effect="light"
                  round
                >
                  {{ SENTIMENT_OPTIONS.find((o) => o.value === summaryDetail!.sentiment)?.label ?? summaryDetail!.sentiment }}
                </el-tag>
                <el-tag
                  v-for="topic in summaryDetail.topics"
                  :key="topic"
                  effect="plain"
                  round
                >
                  {{ TOPIC_LABEL[topic] ?? topic }}
                </el-tag>
              </div>
              <div class="news-detail__markdown" v-html="summaryHtml"></div>

              <div class="related-news" v-loading="relatedNewsLoading">
                <div class="related-news__title">相关新闻（{{ relatedNews.length }} 条）</div>
                <el-empty
                  v-if="!relatedNewsLoading && !relatedNews.length"
                  description="近 7 天内未找到主题匹配的新闻"
                  :image-size="60"
                />
                <ul v-else-if="relatedNews.length" class="related-news__list">
                  <li
                    v-for="item in relatedNews"
                    :key="item.id"
                    class="related-news__item"
                    :class="{ 'is-expanded': expandedRelatedId === item.id }"
                  >
                    <button
                      type="button"
                      class="related-news__head"
                      @click="toggleRelatedNews(item)"
                    >
                      <span class="related-news__meta">
                        {{ item.date ?? '' }}
                        <el-tag
                          v-if="item.sentiment && SENTIMENT_TYPE[item.sentiment]"
                          :type="SENTIMENT_TYPE[item.sentiment]"
                          size="small"
                          effect="light"
                          round
                          style="margin-left: 4px"
                        >
                          {{ SENTIMENT_OPTIONS.find((o) => o.value === item.sentiment)?.label ?? item.sentiment }}
                        </el-tag>
                      </span>
                      <span class="related-news__title-text">{{ item.title }}</span>
                      <span class="related-news__chev" aria-hidden="true"></span>
                    </button>
                    <div v-if="expandedRelatedId === item.id" class="related-news__expand">
                      <div v-if="relatedNewsDetailLoading[item.id]" class="related-news__loading">
                        正在加载新闻正文…
                      </div>
                      <template v-else-if="relatedNewsDetail[item.id]">
                        <div class="related-news__expand-meta">
                          <span>{{ relatedNewsDetail[item.id].date ?? '日期未知' }}</span>
                          <span v-if="relatedNewsDetail[item.id].source">来源：{{ relatedNewsDetail[item.id].source }}</span>
                          <span v-if="relatedNewsDetail[item.id].market_level">
                            层级：{{ LEVEL_LABEL[relatedNewsDetail[item.id].market_level!] ?? relatedNewsDetail[item.id].market_level }}
                          </span>
                        </div>
                        <div v-if="relatedNewsDetail[item.id].sentiment || relatedNewsDetail[item.id].topics.length" class="related-news__expand-tags">
                          <el-tag
                            v-if="relatedNewsDetail[item.id].sentiment && SENTIMENT_TYPE[relatedNewsDetail[item.id].sentiment!]"
                            :type="SENTIMENT_TYPE[relatedNewsDetail[item.id].sentiment!]"
                            effect="light"
                            round
                          >
                            {{ SENTIMENT_OPTIONS.find((o) => o.value === relatedNewsDetail[item.id]!.sentiment)?.label ?? relatedNewsDetail[item.id]!.sentiment }}
                          </el-tag>
                          <el-tag
                            v-for="topic in relatedNewsDetail[item.id].topics"
                            :key="topic"
                            effect="plain"
                            round
                          >
                            {{ TOPIC_LABEL[topic] ?? topic }}
                          </el-tag>
                        </div>
                        <div v-if="relatedNewsDetail[item.id].stocks.length" class="related-news__expand-stocks">
                          <el-tag
                            v-for="code in relatedNewsDetail[item.id].stocks"
                            :key="code"
                            size="small"
                            type="info"
                            effect="plain"
                          >
                            {{ code }}
                          </el-tag>
                        </div>
                        <div class="related-news__expand-content">{{ relatedNewsDetail[item.id].content }}</div>
                        <button type="button" class="related-news__collapse" @click="toggleRelatedNews(item)">
                          收起
                        </button>
                      </template>
                      <div v-else class="related-news__loading">新闻正文加载失败</div>
                    </div>
                  </li>
                </ul>
              </div>
            </template>
            <el-empty v-else description="选择左侧摘要查看内容" :image-size="100" />
          </section>
        </div>
      </el-tab-pane>

      <el-tab-pane label="主题与事件" name="sentiment">
        <div v-if="SHOW_SENTIMENT_CHART" class="news-toolbar">
          <el-select
            v-model="sentimentTopic"
            class="news-toolbar__filter"
            @change="reloadSentimentSeries"
          >
            <el-option
              v-for="opt in TOPIC_OPTIONS"
              :key="opt.value"
              :value="opt.value"
              :label="opt.label"
            />
          </el-select>
          <el-date-picker
            v-model="sentimentRange"
            type="daterange"
            value-format="YYYY-MM-DD"
            start-placeholder="开始日期"
            end-placeholder="结束日期"
            class="news-toolbar__range"
            :clearable="true"
            @change="reloadSentimentSeries"
          />
          <el-radio-group v-model="sentimentBucket" size="default" @change="reloadSentimentSeries">
            <el-radio-button value="week">按周</el-radio-button>
            <el-radio-button value="day">按日</el-radio-button>
          </el-radio-group>
          <span v-if="sentimentSeries" class="news-toolbar__stats">
            共 {{ sentimentSeries.points.length }} 个周期 · {{ sentimentSeries.summaries.length }} 条机构观点
          </span>
        </div>

        <el-alert
          v-if="sentimentError && SHOW_SENTIMENT_CHART"
          class="news-center__alert"
          type="error"
          :closable="false"
          show-icon
          :title="sentimentError"
        />

        <section class="topic-section">
          <div class="topic-section__head">
            <div>
              <h3 class="topic-section__title">主题情绪分布</h3>
              <p class="topic-section__hint">
                基于已有新闻标签统计。情绪标签只描述资讯文本倾向，不代表未来市场涨跌预测。
              </p>
            </div>
          </div>

          <div class="sentiment-topics" v-loading="sentimentOverviewLoading">
            <div
              v-for="topic in sentimentOverview?.topics ?? []"
              :key="topic.topic"
              class="sentiment-card"
              :class="{ 'sentiment-card--active': topic.topic === sentimentTopic }"
              role="button"
              tabindex="0"
              @click="selectSentimentTopic(topic.topic)"
              @keydown.enter="selectSentimentTopic(topic.topic)"
            >
              <span class="sentiment-card__head-row">
                <span class="sentiment-card__label">{{ TOPIC_LABEL[topic.topic] ?? topic.topic }}</span>
                <span class="sentiment-card__total">{{ formatCount(topic.news_total) }} 条</span>
              </span>
              <span class="sentiment-card__stack" aria-hidden="true">
                <i
                  class="sentiment-card__stack-seg sentiment-card__stack-seg--bull"
                  :style="{ width: share(topic.news_bullish, topic.news_total) }"
                ></i>
                <i
                  class="sentiment-card__stack-seg sentiment-card__stack-seg--neutral"
                  :style="{ width: share(topic.news_neutral, topic.news_total) }"
                ></i>
                <i
                  class="sentiment-card__stack-seg sentiment-card__stack-seg--bear"
                  :style="{ width: share(topic.news_bearish, topic.news_total) }"
                ></i>
              </span>
              <span class="sentiment-card__ratio">
                利好 {{ shareText(topic.news_bullish, topic.news_total) }} ·
                中性 {{ shareText(topic.news_neutral, topic.news_total) }} ·
                利空 {{ shareText(topic.news_bearish, topic.news_total) }}
              </span>

              <button
                type="button"
                class="sentiment-card__toggle"
                @click.stop="toggleTopicDetail(topic.topic)"
              >
                {{ isTopicExpanded(topic.topic) ? '收起明细' : '展开明细' }}
              </button>

              <div v-if="isTopicExpanded(topic.topic)" class="sentiment-card__detail">
                <span class="sentiment-card__legend">
                  <span class="sentiment-card__legend-item">
                    <i class="sentiment-card__dot sentiment-card__dot--bull"></i>
                    利好 {{ formatCount(topic.news_bullish) }}
                  </span>
                  <span class="sentiment-card__legend-item">
                    <i class="sentiment-card__dot sentiment-card__dot--neutral"></i>
                    中性 {{ formatCount(topic.news_neutral) }}
                  </span>
                  <span class="sentiment-card__legend-item">
                    <i class="sentiment-card__dot sentiment-card__dot--bear"></i>
                    利空 {{ formatCount(topic.news_bearish) }}
                  </span>
                </span>
                <span class="sentiment-card__meta sentiment-card__meta--summary">
                  机构摘要 {{ formatCount(topic.summary_total) }} 篇 · 利好
                  {{ formatCount(topic.summary_bullish) }} / 利空
                  {{ formatCount(topic.summary_bearish) }}
                </span>
              </div>
            </div>
            <el-empty
              v-if="!sentimentOverviewLoading && !(sentimentOverview?.topics?.length)"
              description="暂无主题情绪概览"
              :image-size="60"
            />
          </div>
        </section>

        <div v-if="SHOW_SENTIMENT_CHART" class="sentiment-chart-wrap" v-loading="sentimentLoading">
          <SentimentChart
            :points="sentimentSeries?.points ?? []"
            :summaries="sentimentSeries?.summaries ?? []"
          />
        </div>

        <section class="event-section">
          <div class="event-section__head">
            <div>
              <h3 class="event-section__title">重要市场事件</h3>
              <p class="event-section__hint">
                直接复用已有财经资讯，不构造经济日历、宏观指标或机构观点；点击事件查看原文。
              </p>
            </div>
            <div class="event-filters">
              <el-select
                v-model="eventTopic"
                class="event-filter"
                placeholder="全部类别"
                clearable
                @change="loadEvents"
              >
                <el-option
                  v-for="opt in TOPIC_OPTIONS"
                  :key="opt.value"
                  :value="opt.value"
                  :label="opt.label"
                />
              </el-select>
              <el-select
                v-model="eventSentiment"
                class="event-filter"
                placeholder="全部情绪"
                clearable
                @change="loadEvents"
              >
                <el-option
                  v-for="opt in SENTIMENT_OPTIONS"
                  :key="opt.value"
                  :value="opt.value"
                  :label="opt.label"
                />
              </el-select>
              <el-date-picker
                v-model="eventRange"
                type="daterange"
                value-format="YYYY-MM-DD"
                start-placeholder="开始日期"
                end-placeholder="结束日期"
                class="event-range"
                @change="loadEvents"
              />
            </div>
          </div>

          <el-alert
            v-if="eventError"
            class="news-center__alert"
            type="error"
            :closable="false"
            show-icon
            :title="eventError"
          />

          <div v-loading="eventLoading" class="event-list">
            <button
              v-for="item in eventItems"
              :key="item.id"
              type="button"
              class="event-item"
              @click="openEvent(item)"
            >
              <span class="event-item__date">{{ item.date ?? '日期未知' }}</span>
              <span class="event-item__main">
                <span class="event-item__title">{{ item.title }}</span>
                <span class="event-item__meta">
                  <span v-if="item.source">{{ item.source }}</span>
                  <span v-for="topic in item.topics" :key="topic">
                    {{ TOPIC_LABEL[topic] ?? topic }}
                  </span>
                </span>
              </span>
              <span class="event-item__tags">
                <el-tag
                  v-if="item.sentiment && SENTIMENT_TYPE[item.sentiment]"
                  :type="SENTIMENT_TYPE[item.sentiment]"
                  size="small"
                  effect="light"
                  round
                >
                  {{ SENTIMENT_OPTIONS.find((o) => o.value === item.sentiment)?.label ?? item.sentiment }}
                </el-tag>
                <span class="event-item__action">查看正文 →</span>
              </span>
            </button>
            <el-empty
              v-if="!eventLoading && !eventItems.length"
              description="暂无匹配的重要事件"
              :image-size="70"
            />
          </div>
        </section>
      </el-tab-pane>
    </el-tabs>
  </div>
</template>

<style scoped>
.news-center {
  display: flex;
  flex-direction: column;
}

.news-center__tabs :deep(.el-tabs__header) {
  margin-bottom: 12px;
}

.news-center__alert {
  margin-bottom: 12px;
}

.news-toolbar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 10px;
  margin-bottom: 12px;
}

.news-toolbar__search {
  width: 240px;
}

.news-toolbar__range {
  max-width: 260px;
}

.news-toolbar__stats {
  font-size: 13px;
  color: var(--text-muted);
}

/* 嵌入 news-layout 内部的工具栏：去掉外边距，补齐内边距与分隔线 */
.news-layout .news-toolbar {
  padding: 10px 14px;
  margin-bottom: 0;
  border-bottom: 1px solid var(--border);
}

/* news-layout 内部的提示条对齐内边距 */
.news-layout .news-center__alert {
  margin: 0;
  border-radius: 0;
  border-left: none;
  border-right: none;
}

/* 整体布局：左侧情绪纵列通高，右侧主题/层级/工具栏/内容依次排布 */
.news-layout {
  display: flex;
  border: 1px solid var(--border);
  border-radius: 8px;
  background: var(--bg-panel-2);
  overflow: hidden;
}

.news-layout__main {
  flex: 1 1 auto;
  min-width: 0;
  display: flex;
  flex-direction: column;
}

.news-filters__sentiment {
  flex: 0 0 auto;
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 8px;
  padding: 12px 14px;
  border-right: 1px solid var(--border);
}

.news-filters__row {
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 10px 14px;
  border-bottom: 1px solid var(--border);
}

.news-filters__row--topics {
  border-bottom: 1px solid var(--border);
}

.news-filters__label {
  flex: 0 0 auto;
  min-width: 58px;
  font-size: 13px;
  font-weight: 500;
  color: var(--text-secondary);
}

.news-filters__chips {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
}

.news-filters__chips--vertical {
  flex-direction: column;
  align-items: stretch;
  gap: 6px;
}

.news-chip {
  padding: 4px 14px;
  border: 1px solid var(--border);
  border-radius: 999px;
  background: var(--bg-panel);
  color: var(--text-primary);
  font-size: 13px;
  line-height: 1.5;
  cursor: pointer;
  transition:
    border-color 0.15s,
    background-color 0.15s,
    color 0.15s;
}

.news-chip:hover {
  border-color: var(--select-border);
  color: var(--select-text);
}

.news-chip.is-active {
  background: var(--select-bg);
  border-color: var(--select-border);
  color: var(--select-text);
  font-weight: 600;
}

.news-body {
  display: flex;
  gap: 16px;
  align-items: stretch;
  min-height: 560px;
  padding: 16px;
}

.news-list {
  flex: 0 0 380px;
  display: flex;
  flex-direction: column;
  gap: 6px;
  max-height: 680px;
  overflow-y: auto;
  padding: 12px;
  border-radius: 10px;
  background: var(--bg-panel);
  box-shadow: var(--shadow-panel);
}

.news-item {
  display: flex;
  flex-direction: column;
  gap: 6px;
  width: 100%;
  padding: 10px 12px;
  border: none;
  border-radius: 8px;
  background: transparent;
  text-align: left;
  cursor: pointer;
  transition: background-color 0.15s ease;
}

.news-item:hover {
  background: var(--bg-hover);
}

.news-item--active {
  background: var(--select-bg);
  box-shadow: inset 2px 0 0 var(--select-border);
}

.news-item__title {
  font-size: 14px;
  line-height: 1.5;
  color: var(--text-primary);
}

.news-item--active .news-item__title {
  color: var(--select-text);
  font-weight: 600;
}

.news-item__meta {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
  font-size: 13px;
  color: var(--text-secondary);
}

.news-item__stocks {
  color: var(--text-faint);
}

.news-item__tags {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
}

.news-list__pagination {
  justify-content: center;
  margin-top: 8px;
}

.news-detail {
  flex: 1;
  min-width: 0;
  max-height: 680px;
  overflow-y: auto;
  padding: 24px 28px;
  border-radius: 10px;
  background: var(--bg-panel);
  box-shadow: var(--shadow-panel);
}

.news-detail__title {
  margin: 0 0 12px;
  font-size: 20px;
  line-height: 1.4;
  color: var(--text-primary);
}

.news-detail__meta {
  display: flex;
  flex-wrap: wrap;
  gap: 16px;
  margin-bottom: 12px;
  font-size: 13px;
  color: var(--text-secondary);
}

.news-detail__stocks {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin-bottom: 16px;
}

.news-detail__tags {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin-bottom: 12px;
}

.news-detail__content {
  margin-top: 4px;
  font-size: 15px;
  line-height: 1.9;
  color: var(--text-primary);
  max-width: 74ch;
}

.news-detail__content p {
  margin: 0 0 12px;
  white-space: pre-wrap;
  word-break: break-word;
}

.news-detail__content :deep(strong),
.news-detail__abstract :deep(strong) {
  font-weight: 600;
}

.news-detail__abstract {
  margin: 4px 0 18px;
  padding: 12px 14px;
  border-left: 3px solid var(--select-border);
  background: var(--bg-panel-2);
  border-radius: 0 6px 6px 0;
  font-size: 15px;
  line-height: 1.8;
  color: var(--text-primary);
}

.news-detail__tables {
  margin-top: 18px;
  display: flex;
  flex-direction: column;
  gap: 20px;
}

.news-table {
  margin: 0;
}

.news-table__caption {
  margin-bottom: 8px;
  font-size: 14px;
  font-weight: 600;
  color: var(--text-primary);
}

.news-table table {
  width: 100%;
  max-width: 560px;
  border-collapse: collapse;
  font-size: 14px;
  font-variant-numeric: tabular-nums;
}

.news-table th,
.news-table td {
  padding: 7px 12px;
  border-bottom: 1px solid var(--border);
  text-align: left;
  white-space: nowrap;
}

.news-table th {
  color: var(--text-secondary);
  font-weight: 500;
}

.news-table th.num,
.news-table td.num {
  text-align: right;
}

.news-table tbody tr:last-child td {
  border-bottom: none;
}

.news-detail__related {
  display: flex;
  flex-direction: column;
  gap: 10px;
  margin-top: 22px;
  padding-top: 16px;
  border-top: 1px solid var(--border);
}

.news-detail__related-group {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
}

.news-detail__related-label {
  font-size: 13px;
  color: var(--text-secondary);
  margin-right: 4px;
}

.news-detail__markdown {
  font-size: 14px;
  line-height: 1.9;
  color: var(--text-primary);
  word-break: break-word;
}

.news-detail__markdown :deep(h3),
.news-detail__markdown :deep(h4) {
  margin: 18px 0 8px;
  font-size: 15px;
  color: var(--text-primary);
}

.news-detail__markdown :deep(p) {
  margin: 8px 0;
}

.news-detail__markdown :deep(ul),
.news-detail__markdown :deep(ol) {
  margin: 8px 0;
  padding-left: 22px;
}

.news-detail__markdown :deep(li) {
  margin: 4px 0;
}

.related-news {
  margin-top: 24px;
  padding-top: 20px;
  border-top: 1px dashed var(--border);
}

.related-news__title {
  font-size: 14px;
  font-weight: 600;
  color: var(--text-primary);
  margin-bottom: 12px;
}

.related-news__list {
  list-style: none;
  padding: 0;
  margin: 0;
}

.related-news__item {
  border-radius: 6px;
  overflow: hidden;
  transition: background-color 0.15s;
}

.related-news__item:hover {
  background-color: var(--bg-hover);
}

.related-news__item.is-expanded {
  background-color: var(--bg-panel);
}

.related-news__head {
  display: flex;
  flex-direction: column;
  gap: 3px;
  width: 100%;
  padding: 10px 12px;
  border: none;
  background: transparent;
  text-align: left;
  cursor: pointer;
  font: inherit;
}

.related-news__meta {
  display: block;
  font-size: 13px;
  color: var(--text-muted);
}

.related-news__title-text {
  font-size: 13px;
  color: var(--text-primary);
  line-height: 1.5;
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
  padding-right: 20px;
}

.related-news__chev {
  position: absolute;
  right: 14px;
  top: 50%;
  width: 10px;
  height: 10px;
  border-right: 2px solid var(--text-muted);
  border-bottom: 2px solid var(--text-muted);
  transform: translateY(-70%) rotate(45deg);
  transition: transform 0.2s;
  pointer-events: none;
}

.related-news__head {
  position: relative;
}

.related-news__item.is-expanded .related-news__chev {
  transform: translateY(-30%) rotate(-135deg);
}

.related-news__expand {
  padding: 12px 14px 14px;
  border-top: 1px solid var(--border);
  background: var(--bg-panel-2);
}

.related-news__expand-meta {
  display: flex;
  flex-wrap: wrap;
  gap: 12px;
  font-size: 13px;
  color: var(--text-secondary);
  margin-bottom: 10px;
}

.related-news__expand-tags,
.related-news__expand-stocks {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin-bottom: 10px;
}

.related-news__expand-content {
  font-size: 14px;
  line-height: 1.75;
  color: var(--text-primary);
  white-space: pre-wrap;
  word-break: break-word;
}

.related-news__collapse {
  margin-top: 12px;
  padding: 4px 14px;
  border: 1px solid var(--border);
  border-radius: 999px;
  background: var(--bg-panel);
  color: var(--text-secondary);
  font-size: 13px;
  cursor: pointer;
  transition: border-color 0.15s, color 0.15s;
}

.related-news__collapse:hover {
  border-color: var(--select-border);
  color: var(--select-text);
}

.related-news__loading {
  font-size: 13px;
  color: var(--text-muted);
  padding: 8px 0;
}

.sentiment-topics {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(215px, 1fr));
  gap: 12px;
  margin: 14px 0 18px;
}

.sentiment-card {
  display: flex;
  flex-direction: column;
  gap: 6px;
  text-align: left;
  padding: 12px 14px;
  background: var(--bg-panel);
  border: 1px solid var(--border);
  border-radius: 8px;
  cursor: pointer;
  transition: border-color 0.15s, box-shadow 0.15s;
}

.sentiment-card:hover {
  border-color: var(--accent-border);
  box-shadow: var(--shadow-panel);
}

.sentiment-card--active {
  border-color: var(--select-border);
  background: var(--select-bg);
  box-shadow: none;
}

.sentiment-card--active .sentiment-card__label {
  color: var(--select-text);
}

.sentiment-card__label {
  font-size: 13px;
  font-weight: 600;
  color: var(--text-primary);
}

.sentiment-card__stack {
  display: flex;
  height: 10px;
  border-radius: 5px;
  overflow: hidden;
  background: var(--bg-hover);
}

.sentiment-card__stack-seg {
  display: block;
  height: 100%;
  transition: width 0.3s ease;
}

.sentiment-card__stack-seg--bull {
  background: var(--up);
}

.sentiment-card__stack-seg--neutral {
  background: var(--neutral);
}

.sentiment-card__stack-seg--bear {
  background: var(--down);
}

.sentiment-card__legend {
  display: flex;
  flex-wrap: wrap;
  gap: 4px 10px;
  font-size: 13px;
  color: var(--text-secondary);
  line-height: 1.5;
}

.sentiment-card__legend-item {
  display: inline-flex;
  align-items: center;
  gap: 3px;
  white-space: nowrap;
}

.sentiment-card__dot {
  display: inline-block;
  width: 7px;
  height: 7px;
  border-radius: 50%;
}

.sentiment-card__dot--bull {
  background: var(--up);
}

.sentiment-card__dot--neutral {
  background: var(--neutral);
}

.sentiment-card__dot--bear {
  background: var(--down);
}

.sentiment-card__meta {
  font-size: 13px;
  color: var(--text-secondary);
}

.sentiment-card__meta--summary {
  color: var(--text-muted);
}

.sentiment-chart-wrap {
  background: var(--bg-panel);
  border: 1px solid var(--border);
  border-radius: 8px;
  padding: 14px;
}

.sentiment-card__head-row {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 10px;
}

.sentiment-card__total {
  font-size: var(--fs-small);
  font-weight: 600;
  color: var(--text-primary);
}

.sentiment-card__ratio {
  font-size: 13px;
  line-height: 1.5;
  color: var(--text-muted);
}

.sentiment-card__toggle {
  align-self: flex-start;
  padding: 0;
  border: 0;
  background: transparent;
  color: var(--select-text);
  font-family: inherit;
  font-size: 13px;
  cursor: pointer;
}

.sentiment-card__toggle:hover {
  text-decoration: underline;
}

.sentiment-card__detail {
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding-top: 6px;
  border-top: 1px dashed var(--border);
}

.topic-section {
  margin-top: 8px;
}

.topic-section__head,
.event-section__head {
  display: flex;
  flex-wrap: wrap;
  align-items: flex-end;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 12px;
}

.topic-section__title,
.event-section__title {
  margin: 0;
  font-size: var(--fs-h1);
  font-weight: 600;
  color: var(--text-primary);
}

.topic-section__hint,
.event-section__hint {
  margin: 6px 0 0;
  max-width: 680px;
  font-size: var(--fs-aux);
  line-height: 1.6;
  color: var(--text-muted);
}

.event-section {
  margin-top: 26px;
  padding-top: 20px;
  border-top: 1px solid var(--border);
}

.event-filters {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}

.event-filter {
  width: 132px;
}

.event-range {
  max-width: 250px;
}

.event-list {
  display: flex;
  flex-direction: column;
  gap: 6px;
  min-height: 80px;
}

.event-item {
  display: grid;
  grid-template-columns: 96px minmax(0, 1fr) auto;
  align-items: center;
  gap: 14px;
  width: 100%;
  padding: 12px 14px;
  border: 1px solid var(--border);
  border-radius: var(--radius-control);
  background: var(--bg-panel);
  text-align: left;
  cursor: pointer;
  transition: border-color 0.15s ease, background-color 0.15s ease;
}

.event-item:hover {
  border-color: var(--select-border);
  background: var(--bg-hover);
}

.event-item__date {
  font-size: var(--fs-aux);
  color: var(--text-muted);
}

.event-item__main {
  display: flex;
  flex-direction: column;
  gap: 3px;
  min-width: 0;
}

.event-item__title {
  font-size: var(--fs-small);
  font-weight: 600;
  line-height: 1.5;
  color: var(--text-primary);
}

.event-item__meta {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
  font-size: 13px;
  color: var(--text-muted);
}

.event-item__tags {
  display: flex;
  align-items: center;
  gap: 10px;
}

.event-item__action {
  font-size: 13px;
  font-weight: 600;
  color: var(--select-text);
  white-space: nowrap;
}

@media (max-width: 900px) {
  .news-body {
    flex-direction: column;
    min-height: 0;
  }

  .news-list {
    flex: 1 1 auto;
    width: 100%;
    max-height: 420px;
  }

  .event-item {
    grid-template-columns: minmax(0, 1fr);
  }

  .event-item__tags {
    justify-content: space-between;
  }
}
</style>
