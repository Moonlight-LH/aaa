<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'

const props = defineProps({
  loading: { type: Boolean, default: false },
  scene: { type: Object, default: null },
  metrics: { type: Object, default: null }
})

const emit = defineEmits(['train'])
const factorChartRef = ref(null)

const backtest = computed(() => props.metrics?.backtest || {})
const rankingRows = computed(() => backtest.value.ranking || props.metrics?.metrics?.strategyRanking || [])
const splitInfo = computed(() => backtest.value.split || props.metrics?.metrics?.split || {})
const sceneBiasRows = computed(() => Object.entries(props.metrics?.sceneBias || {}).sort((a, b) => Math.abs(Number(b[1] || 0)) - Math.abs(Number(a[1] || 0))))
const factorRows = computed(() => {
  if (Array.isArray(props.scene?.top_factors) && props.scene.top_factors.length) {
    return props.scene.top_factors.map((item) => ({
      factor: item.factor || item.label || '因子',
      impact: Number(item.impact ?? item.contribution ?? 0)
    }))
  }
  if (Array.isArray(props.scene?.factor_contributions) && props.scene.factor_contributions.length) {
    return props.scene.factor_contributions.map((item) => ({
      factor: item.label || item.factor || '因子',
      impact: Number(item.contribution ?? item.impact ?? 0)
    }))
  }
  return []
})

const reportText = computed(() => {
  if (props.metrics?.report) return props.metrics.report
  if (props.metrics?.sampleCount) return `当前已累计 ${props.metrics.sampleCount} 条可学习样本，系统会继续更新个性化偏好。`
  return '当前还没有足够的反馈样本，系统先展示规则分和当前场景影响因素。'
})

function formatModeLabel(mode) {
  const map = {
    raw: '规则原分',
    overall_delta: '整体偏移',
    scene_delta: '场景偏移',
    ridge: 'Ridge 回归'
  }
  return map[mode] || mode || '--'
}

function formatRange(range) {
  if (!range?.count) return '无'
  return `${range.start || '--'} 至 ${range.end || '--'}`
}

function disposeChart() {
  if (!window.echarts || !factorChartRef.value) return
  const old = window.echarts.getInstanceByDom(factorChartRef.value)
  if (old) old.dispose()
}

function drawChart() {
  if (!window.echarts || !factorChartRef.value || !factorRows.value.length) return
  disposeChart()
  const chart = window.echarts.init(factorChartRef.value)
  chart.setOption({
    tooltip: { trigger: 'axis', axisPointer: { type: 'shadow' } },
    grid: { top: 18, right: 18, bottom: 28, left: 104 },
    xAxis: { type: 'value', splitLine: { lineStyle: { color: 'rgba(60,90,120,.1)' } } },
    yAxis: { type: 'category', data: factorRows.value.map((item) => item.factor), axisLabel: { color: '#49647b' } },
    series: [{
      type: 'bar',
      data: factorRows.value.map((item) => ({
        value: Number(item.impact || 0),
        itemStyle: {
          color: Number(item.impact || 0) >= 0 ? '#22c55e' : '#ef7d2d',
          borderRadius: Number(item.impact || 0) >= 0 ? [0, 6, 6, 0] : [6, 0, 0, 6]
        }
      })),
      label: {
        show: true,
        position: 'right',
        formatter: ({ value }) => `${Number(value || 0) > 0 ? '+' : ''}${Number(value || 0).toFixed(1)}`
      }
    }]
  })
}

watch(() => [props.scene, props.metrics], async () => {
  await nextTick()
  drawChart()
}, { deep: true })

onMounted(drawChart)
onBeforeUnmount(disposeChart)
</script>

<template>
  <article class="panel-card">
    <div class="head">
      <div>
        <h3>学习到的偏好</h3>
        <p>{{ reportText }}</p>
      </div>
      <button class="primary-btn" :disabled="loading" @click="$emit('train')">
        {{ loading ? '训练中...' : '训练个性化模型' }}
      </button>
    </div>

    <div class="compare" v-if="scene">
      <div class="box">
        <span>规则分</span>
        <strong>{{ scene.rule_score ?? scene.score ?? '--' }}</strong>
      </div>
      <div class="box highlight">
        <span>校正后分</span>
        <strong>{{ scene.corrected_score ?? scene.score ?? '--' }}</strong>
      </div>
      <div class="box">
        <span>修正幅度</span>
        <strong>{{ Number(scene.model_adjustment || 0) > 0 ? '+' : '' }}{{ scene.model_adjustment ?? 0 }}</strong>
      </div>
    </div>

    <div class="status-row">
      <span>模型状态：{{ metrics?.model?.enabled ? '已启用' : '未启用' }}</span>
      <span>样本量：{{ metrics?.sampleCount || 0 }}</span>
      <span>最近训练：{{ metrics?.model?.trainedAt || '--' }}</span>
      <span>当前策略：{{ formatModeLabel(metrics?.metrics?.selected_strategy || metrics?.model?.mode) }}</span>
    </div>

    <div v-if="backtest.summary" class="summary-card">
      <strong>{{ backtest.summary.headline }}</strong>
      <span>{{ backtest.summary.validation }}</span>
      <span>{{ backtest.summary.comparison }}</span>
    </div>

    <div class="kpis">
      <div class="kpi">
        <span>MAE 改善</span>
        <strong>{{ metrics?.metrics?.mae_improvement ?? 0 }}</strong>
        <small>{{ metrics?.metrics?.improvement_rate ?? 0 }}%</small>
      </div>
      <div class="kpi">
        <span>RMSE 对比</span>
        <strong>{{ metrics?.metrics?.rmse_before ?? 0 }} → {{ metrics?.metrics?.rmse_after ?? 0 }}</strong>
        <small>{{ metrics?.metrics?.evaluation_mode || '--' }}</small>
      </div>
      <div class="kpi">
        <span>当前场景置信度</span>
        <strong>{{ Math.round(Number(scene?.confidence || 0) * 100) }}%</strong>
        <small>版本 {{ metrics?.model?.version || '--' }}</small>
      </div>
    </div>

    <div class="cards two">
      <div class="inner-card">
        <h4>策略对比</h4>
        <div v-if="rankingRows.length" class="rank-list">
          <div
            v-for="item in rankingRows"
            :key="item.mode"
            class="rank-item"
            :class="{ active: item.mode === (metrics?.metrics?.selected_strategy || metrics?.model?.mode) }"
          >
            <strong>{{ formatModeLabel(item.mode) }}</strong>
            <span>MAE {{ item.mae }} · RMSE {{ item.rmse }}</span>
          </div>
        </div>
        <p v-else class="empty-text">{{ loading ? '加载中...' : '暂无回测结果' }}</p>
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
        <h4>影响因素</h4>
        <div v-if="factorRows.length" ref="factorChartRef" class="chart"></div>
        <p v-else class="empty-text">{{ loading ? '加载中...' : '当前场景还没有可展示的因子贡献' }}</p>
      </div>
      <div class="inner-card">
        <h4>场景偏移画像</h4>
        <div v-if="sceneBiasRows.length" class="rank-list">
          <div v-for="[name, value] in sceneBiasRows.slice(0, 6)" :key="name" class="rank-item">
            <strong>{{ name }}</strong>
            <span>{{ Number(value) > 0 ? '+' : '' }}{{ Number(value).toFixed(2) }}</span>
          </div>
        </div>
        <p v-else class="empty-text">{{ loading ? '加载中...' : '暂无场景偏移数据' }}</p>
      </div>
    </div>
  </article>
</template>

<style scoped>
.panel-card { padding: 18px; border-radius: 22px; border: 1px solid rgba(28,70,107,.12); background: rgba(255,255,255,.9); box-shadow: 0 18px 40px rgba(27,77,113,.08); }
.head { display: flex; align-items: flex-start; justify-content: space-between; gap: 12px; }
.head h3 { margin: 0; font-size: 20px; color: #16334c; }
.head p { margin: 8px 0 0; color: #5f7a94; line-height: 1.7; }
.primary-btn { min-height: 40px; border: none; border-radius: 14px; padding: 0 14px; color: #fff; font-weight: 700; background: linear-gradient(135deg, #ef7d2d, #f9a45d); cursor: pointer; }
.compare { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 12px; margin: 14px 0; }
.box { padding: 14px; border-radius: 18px; border: 1px solid rgba(28,70,107,.12); background: rgba(255,255,255,.82); }
.box.highlight { background: linear-gradient(135deg, rgba(239,125,45,.12), rgba(249,164,93,.08)); }
.box span, .status-row span, .kpi span, .kpi small, .split-item small { color: #5f7a94; }
.box strong, .kpi strong { display: block; margin-top: 8px; font-size: 30px; color: #16334c; }
.status-row { display: flex; gap: 16px; flex-wrap: wrap; margin-bottom: 12px; }
.summary-card { display: grid; gap: 6px; margin-bottom: 12px; padding: 14px 16px; border-radius: 16px; background: rgba(239,125,45,.08); border: 1px solid rgba(239,125,45,.16); }
.summary-card strong { color: #16334c; }
.summary-card span { color: #5f7a94; line-height: 1.7; }
.kpis { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 12px; margin: 12px 0; }
.kpi { padding: 14px; border-radius: 18px; border: 1px solid rgba(28,70,107,.12); background: rgba(255,255,255,.82); }
.cards.two { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 12px; margin-top: 12px; }
.inner-card { padding: 14px; border-radius: 18px; border: 1px solid rgba(28,70,107,.12); background: rgba(255,255,255,.84); }
.inner-card h4 { margin: 0 0 12px; font-size: 16px; color: #16334c; }
.rank-list, .split-list { display: grid; gap: 10px; }
.rank-item, .split-item { padding: 12px 14px; border-radius: 14px; background: #f5f9ff; color: #355471; display: grid; gap: 4px; }
.rank-item.active { background: rgba(239,125,45,.12); border: 1px solid rgba(239,125,45,.18); }
.chart { height: 250px; }
.empty-text { color: #5f7a94; margin: 12px 0 0; }
@media (max-width: 980px) {
  .head { flex-direction: column; }
  .compare, .kpis, .cards.two { grid-template-columns: 1fr; }
}
</style>
