<script setup lang="ts">
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import {
  activateModel,
  getEventDetail,
  getSpec,
  getStats,
  listEvents,
  listModelRuns,
  refreshNewsSample,
  reviewAnnotation,
  saveAnnotation,
  trainModel,
  type SaveParams,
} from '@/api/annotation'
import type {
  AnnotationDetailResponse,
  AnnotationEventListItem,
  AnnotationItem,
  AnnotationLabel,
  AnnotationModelRun,
  AnnotationSpec,
  AnnotationStatsResponse,
} from '@/types/annotation'

const spec = ref<AnnotationSpec | null>(null)
const stats = ref<AnnotationStatsResponse | null>(null)
const events = ref<AnnotationEventListItem[]>([])
const total = ref(0)
const loading = ref(false)
const error = ref<string | null>(null)

const filters = reactive({
  source_type: 'news' as 'news' | 'summary',
  curated: true,
  start: '',
  end: '',
  event_type: '',
  status: '',
  importance: '',
  has_label: '' as '' | 'true' | 'false',
  country: '',
  keyword: '',
  limit: 100,
  offset: 0,
})

const drawerVisible = ref(false)
const detail = ref<AnnotationDetailResponse | null>(null)
const detailLoading = ref(false)
const detailError = ref<string | null>(null)
const featureDisabled = ref(false)
const needsLogin = ref(false)
const loginError = ref<string | null>(null)
const loginForm = reactive({ username: '', password: '' })
const loggingIn = ref(false)

const form = reactive<AnnotationLabel>(emptyLabel())

function emptyLabel(): AnnotationLabel {
  return {
    event_type: null,
    sentiment: null,
    macro_meaning: [],
    asset_directions: {
      equity:    { direction: null, score: null },
      bond:      { direction: null, score: null },
      fx:        { direction: null, score: null },
      commodity: { direction: null, score: null },
    },
    confidence: 'medium',
    rationale: null,
    horizon: 'short',
    importance: 'medium',
    period: null,
    release_at: null,
    event_at: null,
    ingested_at: null,
  }
}

function resetForm(ann: AnnotationItem | null) {
  Object.assign(form, emptyLabel())
  if (ann) {
    form.event_type = ann.event_type
    form.sentiment = ann.sentiment
    form.macro_meaning = [...(ann.macro_meaning || [])]
    form.asset_directions = JSON.parse(JSON.stringify(ann.asset_directions || {}))
    form.confidence = ann.confidence ?? 'medium'
    form.rationale = ann.rationale
    form.horizon = ann.horizon ?? 'short'
    form.importance = ann.importance ?? 'medium'
    form.period = ann.period
    form.release_at = ann.release_at
    form.event_at = ann.event_at
    form.ingested_at = ann.ingested_at
  }
}

async function loadSpec() {
  try {
    spec.value = await getSpec()
    featureDisabled.value = false
    needsLogin.value = false
  } catch (e: any) {
    if (e?.code === 'INTERNAL_FEATURE_DISABLED') { featureDisabled.value = true; return }
    if (e?.status === 401 || e?.code === 'UNAUTHORIZED' || e?.code === 'TOKEN_INVALID') { needsLogin.value = true; return }
    throw e
  }
}

async function doLogin() {
  loginError.value = null
  if (!loginForm.username || !loginForm.password) { loginError.value = '请输入账号和密码'; return }
  loggingIn.value = true
  try {
    const base = (import.meta.env.VITE_API_BASE_URL as string)?.replace(/\/$/, '') || ''
    const resp = await fetch(`${base}/api/v1/auth/token`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ username: loginForm.username, password: loginForm.password }),
    })
    const data = await resp.json().catch(() => ({}))
    if (!resp.ok || !data.access_token) { loginError.value = data.message || '账号或密码错误'; return }
    localStorage.setItem('token', data.access_token)
    ElMessage.success('登录成功')
    window.location.reload()
  } catch (e: any) { loginError.value = '网络错误：' + (e.message || '无法连接后端') }
  finally { loggingIn.value = false }
}

function doLogout() {
  localStorage.removeItem('token')
  spec.value = null; needsLogin.value = true; events.value = []; stats.value = null
  ElMessage.success('已退出登录')
}

async function loadStats() { try { stats.value = await getStats() } catch { stats.value = null } }

async function doRefreshSample() {
  try {
    const result = await refreshNewsSample()
    ElMessage.success(`已重新生成精选集：${result.total} 条`)
    void loadEvents()
  } catch (e: any) {
    ElMessage.error(e.message || '重新生成失败（需要 admin 权限）')
  }
}

async function loadEvents() {
  loading.value = true; error.value = null
  try {
    const res = await listEvents({
      source_type: filters.source_type,
      curated: filters.source_type === 'news' ? filters.curated : undefined,
      start: filters.start || undefined, end: filters.end || undefined,
      event_type: filters.event_type || undefined, status: filters.status || undefined,
      importance: filters.importance || undefined,
      has_label: filters.has_label === '' ? undefined : filters.has_label === 'true',
      country: filters.country ? Number(filters.country) : undefined,
      keyword: filters.keyword || undefined, limit: filters.limit, offset: filters.offset,
    })
    events.value = res.items; total.value = res.total
  } catch (e: any) { error.value = e.message || '加载事件列表失败'; events.value = [] }
  finally { loading.value = false }
}

watch(filters, loadEvents, { deep: true })

async function openDetail(event: AnnotationEventListItem) {
  drawerVisible.value = true; detailLoading.value = true; detailError.value = null
  try {
    detail.value = await getEventDetail(event.event_id)
    resetForm(detail.value.annotation)
  } catch (e: any) { detailError.value = e.message || '加载事件详情失败' }
  finally { detailLoading.value = false }
}

async function doSave(action: string, note?: string) {
  if (!detail.value) return
  const current = detail.value.annotation
  const params: SaveParams = {
    label: { ...form }, action, expected_version: current?.version ?? null, note: note || null,
  }
  try {
    const updated = action === 'confirm' || action === 'reject' || action === 'revise'
      ? await reviewAnnotation(detail.value.event!.event_id as string, params)
      : await saveAnnotation(detail.value.event!.event_id as string, params)
    detail.value.annotation = updated; resetForm(updated)
    ElMessage.success(`已${actionLabel(action)}`)
    void loadEvents(); void loadStats()
  } catch (e: any) { ElMessage.error(e.message || '保存失败') }
}

function actionLabel(a: string) {
  return ({ save: '保存草稿', submit: '提交复核', confirm: '确认', reject: '驳回', revise: '退回修改' } as Record<string, string>)[a] || a
}

const statusMap = computed(() => {
  const m: Record<string, string> = {}
  spec.value?.statuses.forEach(s => { m[s.value] = s.label }); return m
})
function statusTagType(status: string) {
  return ({ draft: 'info', submitted: 'warning', confirmed: 'success', rejected: 'danger' } as Record<string, string>)[status] || 'info'
}

const runs = ref<AnnotationModelRun[]>([]); const runsLoading = ref(false)
async function loadRuns() {
  runsLoading.value = true
  try { runs.value = await listModelRuns() } catch { runs.value = [] }
  finally { runsLoading.value = false }
}
async function doTrain() {
  try {
    const run = await trainModel(); ElMessage.success(`训练完成：${run.model_version}`)
    if (run.warnings?.length) ElMessage.warning(run.warnings[0])
    await loadRuns()
  } catch (e: any) { ElMessage.error(e.message || '训练失败') }
}
async function doActivate(version: string) {
  try { await activateModel(version); ElMessage.success(`已设为生效版本：${version}`); await loadRuns() }
  catch (e: any) { ElMessage.error(e.message || '切换失败') }
}

onMounted(() => {
  void loadSpec().then(() => {
    if (featureDisabled.value) return
    void loadStats(); void loadEvents(); void loadRuns()
  }).catch((e: Error) => { error.value = e.message || '加载标注规范失败' })
})
</script>

<template>
  <div class="annotation-view">
    <div class="anno-internal-badge" data-testid="internal-tool-badge">内部工具 · 仅研发/投研团队使用，客户版不开放</div>

    <section v-if="featureDisabled" class="anno-error" data-testid="feature-disabled"><span>内部标注工具未启用，请联系管理员在内部环境开启。</span></section>

    <section v-else-if="needsLogin" class="anno-login">
      <div class="anno-login__card">
        <h2 class="anno-login__title">登录内部标注工作台</h2>
        <p class="anno-login__desc">内部研发/投研人员专用。标注数据仅后端持久化存储。</p>
        <el-form :model="loginForm" @submit.prevent="doLogin">
          <el-form-item label="账号"><el-input v-model="loginForm.username" placeholder="alice" /></el-form-item>
          <el-form-item label="密码"><el-input v-model="loginForm.password" type="password" show-password /></el-form-item>
          <div v-if="loginError" class="anno-error--inline">{{ loginError }}</div>
          <el-button type="primary" :loading="loggingIn" @click="doLogin" style="width:100%">登录</el-button>
        </el-form>
        <div class="anno-login__hint">内部账号：<b>alice</b>（标注）/ <b>bob</b>（复核+训练）</div>
      </div>
    </section>

    <template v-else>
    <header class="anno-head">
      <div>
        <h1 class="anno-head__title">宏观事件标注</h1>
        <p class="anno-head__desc">人工标签是唯一标准答案，模型输出仅作建议。</p>
      </div>
      <div v-if="stats" class="anno-stats">
        <span>已标注 <b>{{ stats.total }}</b></span>
        <span>待复核 <b>{{ stats.by_status.submitted || 0 }}</b></span>
        <span>已确认 <b>{{ stats.confirmed_count }}</b></span>
      </div>
      <el-button link type="info" @click="doLogout">退出登录</el-button>
    </header>

    <section v-if="error" class="anno-error">
      <span>{{ error }}</span><el-button size="small" @click="loadEvents">重试</el-button>
    </section>

    <div class="anno-filters">
      <el-select v-model="filters.source_type" placeholder="原文类型" style="width:150px">
        <el-option label="宏观新闻" value="news" />
        <el-option label="资金流研报" value="summary" />
      </el-select>
      <el-switch
        v-if="filters.source_type === 'news'"
        v-model="filters.curated"
        active-text="精选100条（类型均衡）"
        data-testid="curated-switch"
      />
      <el-button v-if="filters.source_type === 'news' && filters.curated" size="small" @click="doRefreshSample">
        重新生成精选
      </el-button>
      <el-date-picker v-model="filters.start" type="date" value-format="YYYY-MM-DD" placeholder="开始日期" clearable style="width:150px" />
      <el-date-picker v-model="filters.end" type="date" value-format="YYYY-MM-DD" placeholder="结束日期" clearable style="width:150px" />
      <el-select v-model="filters.event_type" placeholder="事件类型" clearable style="width:160px">
        <el-option v-for="o in spec?.event_types || []" :key="o.value" :label="o.label" :value="o.value" />
      </el-select>
      <el-select v-model="filters.status" placeholder="标注状态" clearable style="width:140px">
        <el-option v-for="o in spec?.statuses || []" :key="o.value" :label="o.label" :value="o.value" />
      </el-select>
      <el-select v-model="filters.has_label" placeholder="是否已标注" clearable style="width:130px">
        <el-option label="已标注" value="true" /><el-option label="未标注" value="false" />
      </el-select>
      <el-input v-model="filters.keyword" placeholder="关键词" clearable style="width:200px" />
    </div>

    <el-table :data="events" v-loading="loading" stripe @row-click="openDetail" style="width:100%">
      <el-table-column prop="indicator_name" label="原文标题" min-width="360" show-overflow-tooltip />
      <el-table-column label="类型" width="130">
        <template #default="{ row }">
          <el-tag v-if="row.category_label" size="small" type="info">{{ row.category_label }}</el-tag>
          <span v-else>—</span>
        </template>
      </el-table-column>
      <el-table-column label="来源" min-width="140">
        <template #default="{ row }">{{ row.source || '暂无' }}</template>
      </el-table-column>
      <el-table-column prop="occur_date" label="日期" width="120" />
      <el-table-column label="状态" width="110">
        <template #default="{ row }">
          <el-tag :type="statusTagType(row.annotation_status)" size="small">{{ statusMap[row.annotation_status] || row.annotation_status }}</el-tag>
        </template>
      </el-table-column>
    </el-table>
    <div v-if="!loading && events.length === 0 && !error" class="anno-empty">暂无匹配的原文</div>

    <el-drawer v-model="drawerVisible" :title="detail?.event?.indicator_name || '事件详情'" size="80%" destroy-on-close>
      <div v-loading="detailLoading">
        <div v-if="detailError" class="anno-error"><span>{{ detailError }}</span></div>

        <template v-if="detail">
          <div class="annotation-workbench">
            <aside class="event-source" data-testid="event-source-text">
              <h3 class="anno-section-title">{{ detail.event?.source_type === 'summary' ? '资金流研报原文' : '宏观新闻原文' }}</h3>
              <div class="event-source__name">{{ detail.event?.raw_title || detail.event?.indicator_name || '暂无标题' }}</div>
              <div class="event-source__meta">
                <span>来源：{{ detail.event?.source || '暂无' }}</span>
                <span>日期：{{ detail.event?.occur_date || '暂无' }}</span>
              </div>
              <pre class="event-source__content">{{ detail.event?.raw_content || '暂无正文' }}</pre>
            </aside>

            <section class="event-labeling">
              <div class="event-labeling__status">
                <el-tag :type="statusTagType(detail.annotation?.status || 'draft')" size="small">{{ statusMap[detail.annotation?.status || 'draft'] || '待标注' }}</el-tag>
                <el-tag v-if="detail.annotation?.status === 'confirmed'" type="success" size="small">具备训练资格</el-tag>
                <span v-else>未确认不进入训练集</span>
              </div>
              <h3 class="anno-section-title">人工标注（简单版）</h3>
              <el-form label-width="90px" size="default">
                <el-form-item label="事件类型">
                  <el-select v-model="form.event_type" placeholder="请选择" clearable style="width:100%">
                    <el-option v-for="o in spec?.event_types || []" :key="o.value" :label="o.label" :value="o.value" />
                  </el-select>
                </el-form-item>
                <el-form-item label="利好/利空（相关公司或行业）">
                  <el-select v-model="form.sentiment" placeholder="利好/利空/中性/不确定" clearable style="width:100%">
                    <el-option v-for="o in spec?.sentiments || []" :key="o.value" :label="o.label" :value="o.value" />
                  </el-select>
                </el-form-item>
                <el-form-item label="宏观含义">
                  <el-select v-model="form.macro_meaning" multiple collapse-tags collapse-tags-tooltip placeholder="可多选" style="width:100%">
                    <el-option v-for="o in spec?.macro_meanings || []" :key="o.value" :label="o.label" :value="o.value" />
                  </el-select>
                </el-form-item>
                <el-form-item label="判断依据">
                  <el-input v-model="form.rationale" type="textarea" :rows="4" placeholder="一句话理由（可选）" />
                </el-form-item>
              </el-form>

              <div class="anno-actions">
                <el-button @click="doSave('save')">保存草稿</el-button>
                <el-button type="primary" @click="doSave('submit')">提交复核</el-button>
                <el-button type="success" @click="doSave('confirm')">确认（复核）</el-button>
                <el-button @click="doSave('revise')">退回修改</el-button>
                <el-button type="danger" @click="doSave('reject')">驳回</el-button>
              </div>
            </section>
          </div>

          <h3 class="anno-section-title">修改历史</h3>
          <el-timeline v-if="detail.history.length">
            <el-timeline-item v-for="h in detail.history" :key="h.id" :timestamp="h.created_at" placement="top">
              <b>{{ h.action }}</b> · {{ h.actor || 'system' }} · {{ statusMap[h.status] || h.status }}
              <div v-if="h.note" class="history-note">{{ h.note }}</div>
            </el-timeline-item>
          </el-timeline>
          <div v-else class="anno-empty">暂无记录</div>
        </template>
      </div>
    </el-drawer>

    <section class="model-section">
      <div class="model-section__head">
        <h3>模型训练与评估</h3>
        <el-button type="primary" @click="doTrain">训练（仅已确认样本）</el-button>
      </div>
      <el-table :data="runs" v-loading="runsLoading" size="small">
        <el-table-column prop="model_version" label="模型版本" width="200" />
        <el-table-column prop="sample_count" label="样本数" width="80" />
        <el-table-column label="提示" min-width="200">
          <template #default="{ row }">
            <span v-if="row.warnings?.length" style="color:#e6a23c">{{ row.warnings[0] }}</span>
            <span v-else style="color:#67c23a">无</span>
          </template>
        </el-table-column>
        <el-table-column label="状态" width="100">
          <template #default="{ row }"><el-tag v-if="row.is_active" type="success" size="small">当前生效</el-tag></template>
        </el-table-column>
        <el-table-column label="操作" width="120">
          <template #default="{ row }"><el-button size="small" link :disabled="row.is_active" @click="doActivate(row.model_version)">设为生效</el-button></template>
        </el-table-column>
      </el-table>
    </section>
    </template>
  </div>
</template>

<style scoped>
.annotation-view { padding: 24px; max-width: 1400px; margin: 0 auto; }
.anno-internal-badge { display:inline-block; margin-bottom:10px; padding:3px 10px; border-radius:999px; font-size:12px; color:#8a6d3b; background:#fff7e6; border:1px solid #f0d9a8; }
.anno-head { display:flex; justify-content:space-between; align-items:flex-end; gap:16px; margin-bottom:16px; }
.anno-head__title { margin:0; font-size:22px; }
.anno-head__desc { margin:6px 0 0; color:#888; font-size:13px; }
.anno-stats { display:flex; gap:16px; font-size:13px; color:#888; }
.anno-stats b { color:#222; margin:0 4px; }
.anno-filters { display:flex; gap:10px; flex-wrap:wrap; margin-bottom:12px; }
.anno-section-title { margin:20px 0 10px; font-size:15px; border-left:3px solid var(--el-color-primary); padding-left:8px; }
.anno-actions { display:flex; gap:8px; margin:12px 0; flex-wrap:wrap; }
.anno-tip { padding:8px 12px; margin-top:10px; background:#f4f4f5; border-radius:6px; font-size:12px; color:#909399; }
.history-note { color:#666; font-size:12px; margin-top:4px; }
.anno-empty { padding:24px; text-align:center; color:#999; }
.anno-login { display:flex; justify-content:center; padding:60px 0; }
.anno-login__card { width:360px; padding:32px; border:1px solid var(--el-border-color-light); border-radius:12px; background:var(--el-bg-color); box-shadow:0 4px 16px rgba(0,0,0,.06); }
.anno-login__title { margin:0 0 8px; font-size:18px; }
.anno-login__desc { margin:0 0 20px; font-size:12px; color:#888; line-height:1.6; }
.anno-login__hint { margin-top:16px; font-size:12px; color:#888; text-align:center; }
.anno-error--inline { padding:8px 12px; margin-bottom:12px; background:#fef0f0; color:#f56c6c; border-radius:6px; font-size:13px; }
.anno-error { padding:12px; background:#fff0f0; border-radius:6px; margin-bottom:12px; display:flex; justify-content:space-between; align-items:center; color:#c0392b; }
.model-section { margin-top:32px; }
.model-section__head { display:flex; justify-content:space-between; align-items:center; margin-bottom:10px; }
.annotation-workbench { display:grid; grid-template-columns:minmax(280px, 1fr) minmax(320px, 1fr); gap:20px; align-items:start; }
.event-source { position:sticky; top:0; max-height:calc(100vh - 150px); overflow:auto; padding:16px; border:1px solid var(--el-border-color-light); border-radius:8px; background:var(--el-fill-color-lighter); }
.event-source .anno-section-title { margin-top:0; }
.event-source__name { margin-bottom:10px; color:var(--el-text-color-primary); font-size:18px; font-weight:600; line-height:1.6; white-space:pre-wrap; }
.event-source__meta { display:flex; gap:16px; flex-wrap:wrap; margin-bottom:14px; color:var(--el-text-color-secondary); font-size:12px; }
.event-source__content { margin:0; color:var(--el-text-color-primary); font-family:inherit; font-size:14px; line-height:1.8; white-space:pre-wrap; overflow-wrap:anywhere; }
.event-labeling__status { display:flex; align-items:center; gap:8px; min-height:24px; color:var(--el-text-color-secondary); font-size:12px; }
.event-labeling .anno-section-title { margin-top:12px; }
@media (max-width: 900px) {
  .annotation-workbench { grid-template-columns:1fr; }
  .event-source { position:static; max-height:none; }
}
</style>
