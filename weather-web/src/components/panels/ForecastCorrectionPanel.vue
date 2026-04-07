<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'

const props = defineProps({
  loading: { type: Boolean, default: false },
  data: { type: Object, default: null }
})

defineEmits(['refresh', 'train'])

const lineRef = ref(null)
const horizonRef = ref(null)

const rows = computed(() => props.data?.rows || [])
const metrics = computed(() => props.data?.metrics || {})
const model = computed(() => props.data?.model || {})
const overall = computed(() => metrics.value.overall || {})
const rankingRows = computed(() => metrics.value.strategyRanking || props.data?.backtest?.ranking || [])
const horizonRows = computed(() => metrics.value.by_horizon || props.data?.backtest?.byHorizon || [])
const cityRows = computed(() => metrics.value.by_city || props.data?.backtest?.byCity || [])
const splitInfo = computed(() => metrics.value.split || props.data?.backtest?.split || {})
const dataSourceLabel = computed(() => {
  const source = props.data?.dataSource || ''
  const map = {
    live_daily_forecast: '实时日预报',
    warehouse_daily: '天气仓库快照',
    forecast_snapshots: '历史预测快照'
  }
  return map[source] || '模型结果'
})

const metricRawMae = computed(() => Number(overall.value.raw_mae ?? metrics.value.mae_before ?? 0))
const metricCorrectedMae = computed(() => Number(overall.value.corrected_mae ?? metrics.value.mae_after ?? 0))
const metricRawRmse = computed(() => Number(overall.value.raw_rmse ?? metrics.value.rmse_before ?? 0))
const metricCorrectedRmse = computed(() => Number(overall.value.corrected_rmse ?? metrics.value.rmse_after ?? 0))
const metricImprovement = computed(() => Number(overall.value.improvement_pct ?? metrics.value.improvement_pct ?? metrics.value.improvement_rate ?? 0))
const selectedStrategy = computed(() => metrics.value.selected_strategy || props.data?.mode || model.value.mode || 'overall_bias')
const sampleCount = computed(() => Number(metrics.value.sample_count || model.value.sampleCount || 0))
const modelEnabled = computed(() => Boolean(props.data?.model_enabled ?? model.value.enabled))
const trainedAt = computed(() => model.value.trainedAt || props.data?.trained_at || '--')
const fallbackMode = computed(() => {
  if (modelEnabled.value) return ''
  return sampleCount.value > 0 ? '当前使用基础偏差修正链路' : '当前尚未训练模型'
})

function formatModeLabel(mode) {
  const map = {
    raw: '原始结果',
    overall_bias: '整体偏差',
    city_bias: '城市偏差',
    city_horizon_bias: '城市+时效偏差',
    residual_regression: '残差回归',
    residual_regression_global: '全局残差回归',
    fallback_chain: '分层回退链'
  }
  return map[mode] || mode || '--'
}

function formatRange(range) {
  if (!range?.count) return '暂无'
  return `${range.start || '--'} 至 ${range.end || '--'}`
}

function disposeChart(refDom) {
  if (!window.echarts || !refDom?.value) return
  const chart = window.echarts.getInstanceByDom(refDom.value)
  if (chart) chart.dispose()
}

function drawLineChart() {
  if (!window.echarts || !lineRef.value) return
  disposeChart(lineRef)
  const chart = window.echarts.init(lineRef.value)
  const hasRows = rows.value.length > 0
  chart.setOption({
    tooltip: { trigger: 'axis' },
    legend: { top: 0, textStyle: { color: '#49647b' } },
    grid: { top: 34, right: 18, bottom: 30, left: 34 },
    xAxis: {
      type: 'category',
      data: hasRows ? rows.value.map((item) => (item.target_time || item.date || '').slice(5, 16) || `D${item.horizon_days}`) : [],
      axisLine: { lineStyle: { color: 'rgba(60,90,120,.18)' } }
    },
    yAxis: {
      type: 'value',
      splitLine: { lineStyle: { color: 'rgba(60,90,120,.1)' } }
    },
    series: hasRows
      ? [
          {
            name: '原始预报',
            type: 'line',
            smooth: true,
            data: rows.value.map((item) => Number(item.raw_temp || 0)),
            lineStyle: { color: '#7d8fa3', width: 2 },
            itemStyle: { color: '#7d8fa3' }
          },
          {
            name: '校正后预报',
            type: 'line',
            smooth: true,
            data: rows.value.map((item) => Number(item.corrected_temp || 0)),
            lineStyle: { color: '#2684ff', width: 3 },
            itemStyle: { color: '#2684ff' }
          },
          {
            name: '实际值',
            type: 'line',
            smooth: true,
            data: rows.value.map((item) => (item.actual_temp == null ? null : Number(item.actual_temp))),
            lineStyle: { color: '#16a085', type: 'dashed' },
            itemStyle: { color: '#16a085' }
          }
        ]
      : []
  })
}

function drawHorizonChart() {
  if (!window.echarts || !horizonRef.value) return
  disposeChart(horizonRef)
  const chart = window.echarts.init(horizonRef.value)
  chart.setOption({
    tooltip: { trigger: 'axis' },
    grid: { top: 16, right: 18, bottom: 28, left: 34 },
    xAxis: {
      type: 'category',
      data: horizonRows.value.map((item) => item.bucket || '--'),
      axisLine: { lineStyle: { color: 'rgba(60,90,120,.18)' } }
    },
    yAxis: {
      type: 'value',
      axisLabel: { formatter: '{value}%' },
      splitLine: { lineStyle: { color: 'rgba(60,90,120,.1)' } }
    },
    series: [
      {
        name: '改善幅度',
        type: 'bar',
        data: horizonRows.value.map((item) => Number(item.improvement_pct || 0)),
        itemStyle: {
          color: (params) => (Number(params.value) >= 0 ? '#2f80ff' : '#d65c5c'),
          borderRadius: [8, 8, 0, 0]
        }
      }
    ]
  })
}

watch(
  () => props.data,
  async () => {
    await nextTick()
    drawLineChart()
    drawHorizonChart()
  },
  { deep: true }
)

onMounted(() => {
  drawLineChart()
  drawHorizonChart()
})

onBeforeUnmount(() => {
  disposeChart(lineRef)
  disposeChart(horizonRef)
})
</script>

<template>
  <article class="panel-card">
    <div class="head">
      <div>
        <h3>预报校正</h3>
        <p>{{ data?.report || '基于历史预报与实况偏差，对未来温度预报做本地化订正。' }}</p>
      </div>
      <div class="actions">
        <button class="ghost-btn" :disabled="loading" @click="$emit('refresh')">{{ loading ? '加载中...' : '刷新' }}</button>
        <button class="primary-btn" :disabled="loading" @click="$emit('train')">训练模型</button>
      </div>
    </div>

    <div class="kpis">
      <div class="kpi">
        <span>模型状态</span>
        <strong>{{ modelEnabled ? '已启用' : '基础修正' }}</strong>
        <small>{{ formatModeLabel(selectedStrategy) }}</small>
      </div>
      <div class="kpi">
        <span>MAE 对比</span>
        <strong>{{ metricRawMae.toFixed(2) }} → {{ metricCorrectedMae.toFixed(2) }}</strong>
        <small>改善 {{ metricImprovement.toFixed(1) }}%</small>
      </div>
      <div class="kpi">
        <span>RMSE 对比</span>
        <strong>{{ metricRawRmse.toFixed(2) }} → {{ metricCorrectedRmse.toFixed(2) }}</strong>
        <small>样本 {{ sampleCount }}</small>
      </div>
    </div>

    <div class="status-row">
      <span>当前策略：{{ formatModeLabel(selectedStrategy) }}</span>
      <span>模型版本：{{ model.version || data?.model_version || '--' }}</span>
      <span>最近训练：{{ trainedAt }}</span>
      <span>预测来源：{{ dataSourceLabel }}</span>
    </div>

    <div v-if="fallbackMode" class="notice-card">
      <strong>{{ fallbackMode }}</strong>
      <span>这不是替代官方预报，而是在样本允许时提供本地化误差修正。</span>
    </div>

    <div ref="lineRef" class="chart"></div>

    <div class="cards two">
      <div class="inner-card">
        <h4>按时效改善效果</h4>
        <div v-if="horizonRows.length" ref="horizonRef" class="small-chart"></div>
        <p v-else class="empty-text">{{ loading ? '加载中...' : '暂无时效评估结果' }}</p>
      </div>
      <div class="inner-card">
        <h4>时间切分</h4>
        <div class="split-list">
          <div class="split-item">
            <strong>训练集</strong>
            <span>{{ splitInfo.train?.count || 0 }} 条</span>
            <small>{{ formatRange(splitInfo.train) }}</small>
          </div>
          <div class="split-item">
            <strong>验证集</strong>
            <span>{{ splitInfo.valid?.count || 0 }} 条</span>
            <small>{{ formatRange(splitInfo.valid) }}</small>
          </div>
          <div class="split-item">
            <strong>测试集</strong>
            <span>{{ splitInfo.test?.count || 0 }} 条</span>
            <small>{{ formatRange(splitInfo.test) }}</small>
          </div>
        </div>
      </div>
    </div>

    <div class="cards two">
      <div class="inner-card">
        <h4>策略排名</h4>
        <div v-if="rankingRows.length" class="rank-list">
          <div v-for="item in rankingRows" :key="item.mode" class="rank-item" :class="{ active: item.mode === selectedStrategy }">
            <strong>{{ formatModeLabel(item.mode) }}</strong>
            <span>MAE {{ Number(item.mae || 0).toFixed(2) }} / RMSE {{ Number(item.rmse || 0).toFixed(2) }}</span>
            <small>改善 {{ Number(item.improvement_pct || 0).toFixed(1) }}% / 样本 {{ item.sample_count || 0 }}</small>
          </div>
        </div>
        <p v-else class="empty-text">{{ loading ? '加载中...' : '暂无策略对比结果' }}</p>
      </div>
      <div class="inner-card">
        <h4>样本充足城市</h4>
        <div v-if="cityRows.length" class="rank-list">
          <div v-for="item in cityRows" :key="item.city" class="rank-item">
            <strong>{{ item.city }}</strong>
            <span>Raw MAE {{ Number(item.raw_mae || 0).toFixed(2) }} → {{ Number(item.corrected_mae || 0).toFixed(2) }}</span>
            <small>改善 {{ Number(item.improvement_pct || 0).toFixed(1) }}% / 样本 {{ item.sample_count || 0 }}</small>
          </div>
        </div>
        <p v-else class="empty-text">{{ loading ? '加载中...' : '暂无城市级评估结果' }}</p>
      </div>
    </div>

    <div v-if="rows.length" class="table-wrap">
      <table>
        <thead>
          <tr>
            <th>目标时间</th>
            <th>原始值</th>
            <th>校正值</th>
            <th>预测偏差</th>
            <th>策略</th>
            <th>置信度</th>
            <th>支持样本</th>
            <th>回退原因</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="row in rows" :key="`${row.target_time || row.date}-${row.horizon_days}`">
            <td>{{ row.target_time || row.date }}</td>
            <td>{{ Number(row.raw_temp || 0).toFixed(1) }}℃</td>
            <td>{{ Number(row.corrected_temp || 0).toFixed(1) }}℃</td>
            <td>{{ Number(row.predicted_bias ?? row.delta ?? 0).toFixed(2) }}℃</td>
            <td>{{ formatModeLabel(row.strategy_used) }}</td>
            <td>{{ Math.round(Number(row.confidence_score ?? row.confidence ?? 0) * 100) }}%</td>
            <td>{{ row.support_sample_count || 0 }}</td>
            <td>{{ row.fallback_reason || '--' }}</td>
          </tr>
        </tbody>
      </table>
    </div>
    <p v-else class="empty-text">{{ loading ? '加载中...' : '暂无校正结果' }}</p>
  </article>
</template>

<style scoped>
.panel-card { padding: 18px; border-radius: 22px; border: 1px solid rgba(28,70,107,.12); background: rgba(255,255,255,.9); box-shadow: 0 18px 40px rgba(27,77,113,.08); }
.head { display: flex; align-items: flex-start; justify-content: space-between; gap: 12px; }
.head h3 { margin: 0; font-size: 20px; color: #16334c; }
.head p { margin: 8px 0 0; color: #5f7a94; line-height: 1.7; }
.actions { display: flex; gap: 10px; flex-wrap: wrap; }
.primary-btn, .ghost-btn { min-height: 40px; border-radius: 14px; padding: 0 14px; font-weight: 700; cursor: pointer; }
.primary-btn { border: none; color: #fff; background: linear-gradient(135deg, #2684ff, #58b2ff); }
.ghost-btn { border: 1px solid rgba(28,70,107,.12); color: #355471; background: #eaf4ff; }
.primary-btn:disabled, .ghost-btn:disabled { opacity: .65; cursor: not-allowed; }
.kpis { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 12px; margin: 14px 0; }
.kpi { padding: 14px; border-radius: 18px; border: 1px solid rgba(28,70,107,.12); background: rgba(255,255,255,.82); }
.kpi span, .kpi small, .status-row span, .split-item small { color: #5f7a94; }
.kpi strong { display: block; margin: 8px 0 6px; font-size: 28px; line-height: 1.1; color: #16334c; }
.status-row { display: flex; gap: 16px; flex-wrap: wrap; margin-bottom: 12px; color: #5f7a94; }
.notice-card { display: grid; gap: 4px; margin-bottom: 12px; padding: 14px 16px; border-radius: 16px; background: rgba(255,196,0,.08); border: 1px solid rgba(255,196,0,.18); }
.notice-card strong { color: #16334c; }
.notice-card span { color: #5f7a94; line-height: 1.7; }
.chart { height: 300px; }
.small-chart { height: 240px; }
.cards.two { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 12px; margin: 12px 0; }
.inner-card { padding: 14px; border-radius: 18px; border: 1px solid rgba(28,70,107,.12); background: rgba(255,255,255,.84); }
.inner-card h4 { margin: 0 0 12px; font-size: 16px; color: #16334c; }
.rank-list, .split-list { display: grid; gap: 10px; }
.rank-item, .split-item { padding: 12px 14px; border-radius: 14px; background: #f5f9ff; color: #355471; display: grid; gap: 4px; }
.rank-item.active { background: rgba(38,132,255,.12); border: 1px solid rgba(38,132,255,.18); }
.table-wrap { overflow: auto; border: 1px solid rgba(28,70,107,.12); border-radius: 16px; background: rgba(255,255,255,.84); }
table { width: 100%; border-collapse: collapse; }
th, td { padding: 10px 12px; border-bottom: 1px solid rgba(28,70,107,.08); font-size: 12px; text-align: left; white-space: nowrap; }
th { background: #f3f8ff; color: #31516d; }
.empty-text { color: #5f7a94; margin: 12px 0 0; }
@media (max-width: 980px) {
  .head { flex-direction: column; }
  .kpis, .cards.two { grid-template-columns: 1fr; }
}
</style>
