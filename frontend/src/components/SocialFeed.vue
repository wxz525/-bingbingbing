<script setup lang="ts">
import { ref, watch, computed } from 'vue'
import { fetchJson } from '@/api/http'
interface Post {
  tweet_id: string
  author_display_name: string | null
  user_name: string | null
  text: string
  created_at_twitter: string | null
  like_count: number | null
  reply_count: number | null
  retweet_count: number | null
  view_count: number | null
  url: string
}
interface Article {
  title: string
  publish_date: string
  related_party: string
  url: string
}
type Entry = Post | Article
const props = defineProps<{ kind: string }>()
const twitter = computed(() => props.kind === 'twitter')
const keyword = ref(''),
  dates = ref<[string, string] | null>(null),
  page = ref(1)
const busy = ref(false),
  error = ref(''),
  items = ref<Entry[]>([]),
  selected = ref<Entry>(),
  total = ref(0)
const size = 20
let applied = new URLSearchParams()
function search() {
  applied = new URLSearchParams()
  if (keyword.value.trim()) applied.set(twitter.value ? 'keyword' : 'title', keyword.value.trim())
  if (dates.value) {
    applied.set('start', dates.value[0])
    applied.set('end', dates.value[1])
  }
  void load(1)
}
function reset() {
  keyword.value = ''
  dates.value = null
  search()
}
let id = 0
async function load(n: number) {
  const token = ++id
  page.value = n
  busy.value = true
  error.value = ''
  items.value = []
  selected.value = undefined
  const params = new URLSearchParams(applied)
  const path = '/api/v1/' + (twitter.value ? 'twitter/posts' : 'wechat/articles')
  const get = (limit: number, offset: number) => {
    params.set('limit', String(limit))
    params.set('offset', String(offset))
    return fetchJson<{ total: number; items: Entry[] }>(path + '?' + params)
  }
  try {
    // 海外社媒接口正序分页，从尾部取整页后反转，避免末页重复
    const reverse = twitter.value
    const count = reverse ? (await get(1, 0)).total : 0
    const remaining = count - (n - 1) * size
    const response = reverse
      ? remaining > 0
        ? await get(Math.min(remaining, size), Math.max(0, remaining - size))
        : { items: [], total: count }
      : await get(size, (n - 1) * size)
    if (id !== token) return
    total.value = response.total
    items.value = reverse ? response.items.reverse() : response.items
    selected.value = items.value[0]
  } catch (e) {
    if (id === token) {
      error.value = e instanceof Error ? e.message : '加载失败'
      total.value = 0
    }
  } finally {
    if (id === token) busy.value = false
  }
}
watch(() => props.kind, reset, { immediate: true })
const link = computed(() =>
  /^https?:\/\//i.test(selected.value?.url || '') ? selected.value?.url : undefined,
)
</script>
<template>
  <div class="news-layout__main">
    <div class="news-toolbar">
      <el-input
        v-model="keyword"
        maxlength="100"
        :placeholder="twitter ? '搜索帖子内容' : '搜索文章标题'"
        clearable
        @keyup.enter="search"
      />
      <el-date-picker
        v-model="dates"
        type="daterange"
        value-format="YYYY-MM-DD"
        start-placeholder="开始日期"
        end-placeholder="结束日期"
      />
      <el-button type="primary" @click="search">查询</el-button
      ><el-button @click="reset">重置</el-button>
    </div>
    <p v-if="error">{{ error }}</p>
    <div class="news-body" v-loading="busy">
      <section class="news-list" :key="page">
        <button
          v-for="item in items"
          :key="'tweet_id' in item ? item.tweet_id : item.url"
          class="news-item"
          :class="{ 'news-item--active': selected === item }"
          @click="selected = item"
        >
          <span class="news-item__title">{{ 'text' in item ? item.text : item.title }}</span>
          <span class="news-item__meta">{{
            'text' in item
              ? [item.created_at_twitter, item.author_display_name || item.user_name].join('　')
              : [item.publish_date, item.related_party].join('　')
          }}</span>
        </button>
        <p v-if="!busy && !error && !items.length">没有匹配的资讯</p>
        <el-pagination
          v-if="total > size"
          small
          layout="prev,pager,next"
          :pager-count="5"
          :total="total"
          :page-size="size"
          :current-page="page"
          @current-change="load"
        />
      </section>
      <article class="news-detail" v-if="selected" :key="selected.url">
        <template v-if="'text' in selected">
          <h2>{{ selected.author_display_name || selected.user_name || '海外社媒' }}</h2>
          <p>{{ selected.created_at_twitter }}　{{ selected.user_name }}</p>
          <p class="news-detail__content" style="white-space: pre-wrap">{{ selected.text }}</p>
          <p>
            点赞 {{ selected.like_count ?? '—' }}　转发 {{ selected.retweet_count ?? '—' }}　评论
            {{ selected.reply_count ?? '—' }}　浏览 {{ selected.view_count ?? '—' }}
          </p>
        </template>
        <template v-else>
          <h2>{{ selected.title }}</h2>
          <p>{{ selected.publish_date }}　{{ selected.related_party }}</p>
        </template>
        <a v-if="link" :href="link" target="_blank" rel="noopener noreferrer">查看原文 ↗</a>
      </article>
    </div>
  </div>
</template>
