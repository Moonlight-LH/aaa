<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'

const props = defineProps({
  loading: { type: Boolean, default: false },
  data: { type: Object, default: null }
})

const emit = defineEmits(['refresh'])
const weatherChartRef = ref(null)
const attentionChartRef = ref(null)

const weatherSeries = computed(() => props.data?.weatherSeries || props.data?.series || [])
const weatherAnomalies = computed(() => props.data?.weatherAnomalies || props.data?.anomalies || [])
const attentionSeries = computed(() => props.data?.attentionSeries || [])
const attentionAnomalies = computed(() => props.data?.attentionAnomalies || [])

function drawWeatherChart() {
  if (!window.echarts || !weatherChartRef.value || !weatherSeries.value.length) return
  const old = window.echarts.getInstanceByDom(weatherChartRef.value)
  if (old) old.dispose()
  const chart = window.echarts.init(weatherChartRef.value)
  chart.setOption({
    tooltip: { trigger: 'axis' },
    legend: { top: 0 },
    grid: { top: 42, right: 18, bottom: 28, left: 42 },
    xAxis: { type: 'category', data: weatherSeries.value.map((item) => item.date?.slice(5) || item.date) },
    yAxis: { type: 'value', name: '温度', splitLine: { lineStyle: { color: 'rgba(60,90,120,.1)' } } },
    series: [
      {
        name: '温度',
        type: 'line',
        smooth: true,
        data: weatherSeries.value.map((item) => item.temperature == null ? null : Number(item.temperature)),
        lineStyle: { color: '#2684ff', width: 3 },
        areaStyle: { color: 'rgba(38,132,255,.12)' }
      },
      {
        name: '滚动中位数',
        type: 'line',
        smooth: true,
        data: weatherSeries.value.map((item) => item.temperatureRollingMedian == null ? null : Number(item.temperatureRollingMedian)),
        lineStyle: { color: '#ff8a3d', width: 2, type: 'dashed' }
      },
      {
        name: '历史同期均值',
        type: 'line',
        smooth: true,
        data: weatherSeries.value.map((item) => item.temperatureHistoricalMean == null ? null : Number(item.temperatureHistoricalMean)),
        lineStyle: { color: '#36b37e', width: 2, type: 'dotted' }
      },
      {
        name: 'MAD下界',
        type: 'line',
        smooth: true,
        symbol: 'none',
        data: weatherSeries.value.map((item) => item.temperatureMadLow == null ? null : Number(item.temperatureMadLow)),
        lineStyle: { color: 'rgba(239,90,90,.45)', width: 1 }
      },
      {
        name: 'MAD上界',
        type: 'line',
        smooth: true,
        symbol: 'none',
        data: weatherSeries.value.map((item) => item.temperatureMadHigh == null ? null : Number(item.temperatureMadHigh)),
        lineStyle: { color: 'rgba(239,90,90,.45)', width: 1 }
      },
      {
        name: '异常点',
        type: 'scatter',
        data: weatherSeries.value.map((item) => item.is_anomaly ? Number(item.temperature || 0) : null),
        symbolSize: 14,
        itemStyle: { color: '#ef5a5a' }
      }
    ]
  })
}

function drawAttentionChart() {
  if (!window.echarts || !attentionChartRef.value || !attentionSeries.value.length) return
  const old = window.echarts.getInstanceByDom(attentionChartRef.value)
  if (old) old.dispose()
  const chart = window.echarts.init(attentionChartRef.value)
  chart.setOption({
    tooltip: { trigger: 'axis' },
    legend: { top: 0 },
    grid: { top: 42, right: 18, bottom: 28, left: 42 },
    xAxis: { type: 'category', data: attentionSeries.value.map((item) => item.date?.slice(5) || item.date) },
    yAxis: { type: 'value', name: '查询量', splitLine: { lineStyle: { color: 'rgba(60,90,120,.1)' } } },
    series: [
      {
        name: '查询量',
        type: 'bar',
        data: attentionSeries.value.map((item) => Number(item.query_count || 0)),
        itemStyle: { color: 'rgba(38,132,255,.72)', borderRadius: [10, 10, 0, 0] }
      },
      {
        name: '滚动中位数',
        type: 'line',
        smooth: true,
        data: attentionSeries.value.map((item) => item.rollingMedian == null ? null : Number(item.rollingMedian)),
        lineStyle: { color: '#ff8a3d', width: 2, type: 'dashed' }
      },
      {
        name: '关注异常',
        type: 'scatter',
        data: attentionSeries.value.map((item) => item.is_anomaly ? Number(item.query_count || 0) : null),
        symbolSize: 14,
        itemStyle: { color: '#ff8a3d' }
      }
    ]
  })
}

function resizeCharts() {
  if (!window.echarts) return
  if (weatherChartRef.value) {
    const chart = window.echarts.getInstanceByDom(weatherChartRef.value)
    if (chart) chart.resize()
  }
  if (attentionChartRef.value) {
    const chart = window.echarts.getInstanceByDom(attentionChartRef.value)
    if (chart) chart.resize()
  }
}

watch(() => props.data, async () => {
  await nextTick()
  drawWeatherChart()
  drawAttentionChart()
}, { deep: true })

onMounted(async () => {
  await nextTick()
  drawWeatherChart()
  drawAttentionChart()
  window.addEventListener('resize', resizeCharts)
})

onBeforeUnmount(() => {
  window.removeEventListener('resize', resizeCharts)
})
</script>

<template>
  <article class="panel-card">
    <div class="head">
      <div>
        <h3>异常天气检测</h3>
        <p>{{ data?.report || '从气象异常和查询关注异常两个维度识别风险变化。' }}</p>
      </div>
      <button class="primary-btn" :disabled="loading" @click="$emit('refresh')">{{ loading ? '分析中...' : '刷新检测' }}</button>
    </div>

    <div class="summary-grid">
      <div class="summary-item">
        <span>气象异常点</span>
        <strong>{{ weatherAnomalies.length }}</strong>
        <small>{{ data?.detectionModes?.weather || 'rolling_median_mad + seasonal_iqr' }}</small>
      </div>
      <div class="summary-item">
        <span>关注异常点</span>
        <strong>{{ attentionAnomalies.length }}</strong>
        <small>{{ data?.detectionModes?.attention || 'rolling_median_mad' }}</small>
      </div>
      <div class="summary-item">
        <span>气象结论</span>
        <strong>{{ data?.weather_report || '暂无明显波动' }}</strong>
      </div>
      <div class="summary-item">
        <span>关注结论</span>
        <strong>{{ data?.attention_report || '暂无明显波动' }}</strong>
      </div>
    </div>

    <div class="chart-grid">
      <section class="chart-card">
        <div class="chart-head">
          <h4>气象异常</h4>
          <span>历史同期基线 + 滚动鲁棒检测</span>
        </div>
        <div ref="weatherChartRef" class="chart"></div>
      </section>

      <section class="chart-card">
        <div class="chart-head">
          <h4>查询关注异常</h4>
          <span>行为热度与天气异常分离展示</span>
        </div>
        <div ref="attentionChartRef" class="chart"></div>
      </section>
    </div>

    <div class="list-grid">
      <section class="list-card">
        <div class="list-head">
          <h4>气象异常明细</h4>
          <span>{{ weatherAnomalies.length }} 条</span>
        </div>
        <div v-if="weatherAnomalies.length" class="list">
          <div v-for="item in weatherAnomalies.slice(0, 6)" :key="`${item.date}-${item.metric}`" class="list-item">
            <strong>{{ item.date }} · {{ item.anomalyType || item.label }}</strong>
            <small>{{ item.severity }} · 当前 {{ item.evidence?.currentValue ?? item.value }} / 滚动中位数 {{ item.evidence?.rollingMedian ?? '--' }} / 历史同期均值 {{ item.evidence?.historicalMean ?? '--' }}</small>
            <span>{{ item.reason }}</span>
          </div>
        </div>
        <p v-else class="empty-text">{{ loading ? '分析中...' : '暂无明显气象异常点' }}</p>
      </section>

      <section class="list-card">
        <div class="list-head">
          <h4>查询关注异常明细</h4>
          <span>{{ attentionAnomalies.length }} 条</span>
        </div>
        <div v-if="attentionAnomalies.length" class="list">
          <div v-for="item in attentionAnomalies.slice(0, 6)" :key="`${item.date}-${item.metric}`" class="list-item attention">
            <strong>{{ item.date }} · {{ item.anomalyType || item.label }}</strong>
            <small>{{ item.severity }} · 当前 {{ item.evidence?.currentValue ?? item.value }} / 滚动中位数 {{ item.evidence?.rollingMedian ?? '--' }}</small>
            <span>{{ item.reason }}</span>
          </div>
        </div>
        <p v-else class="empty-text">{{ loading ? '分析中...' : '暂无明显关注异常点' }}</p>
      </section>
    </div>
  </article>
</template>

<style scoped>
.panel-card { padding: 18px; border-radius: 22px; border: 1px solid rgba(28,70,107,.12); background: rgba(255,255,255,.9); box-shadow: 0 18px 40px rgba(27,77,113,.08); }
.head { display: flex; align-items: flex-start; justify-content: space-between; gap: 12px; }
.head h3 { margin: 0; font-size: 20px; color: #16334c; }
.head p { margin: 8px 0 0; color: #5f7a94; line-height: 1.7; }
.primary-btn { min-height: 40px; border: none; border-radius: 14px; padding: 0 14px; color: #fff; font-weight: 700; background: linear-gradient(135deg, #2684ff, #58b2ff); cursor: pointer; }
.summary-grid { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 12px; margin-top: 18px; }
.summary-item { padding: 14px 16px; border-radius: 16px; border: 1px solid rgba(28,70,107,.12); background: rgba(255,255,255,.82); }
.summary-item span { display: block; font-size: 12px; color: #6c8aa5; }
.summary-item strong { display: block; margin-top: 8px; font-size: 20px; color: #16334c; line-height: 1.5; }
.summary-item small { display: block; margin-top: 8px; color: #5f7a94; line-height: 1.6; }
.chart-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 14px; margin-top: 18px; }
.chart-card, .list-card { padding: 14px; border-radius: 18px; border: 1px solid rgba(28,70,107,.12); background: rgba(255,255,255,.82); }
.chart-head, .list-head { display: flex; align-items: center; justify-content: space-between; gap: 12px; }
.chart-head h4, .list-head h4 { margin: 0; font-size: 16px; color: #16334c; }
.chart-head span, .list-head span { color: #6c8aa5; font-size: 12px; }
.chart { height: 280px; margin-top: 12px; }
.list-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 14px; margin-top: 16px; }
.list { display: grid; gap: 10px; margin-top: 12px; }
.list-item { padding: 12px 14px; border-radius: 14px; background: rgba(38,132,255,.08); border: 1px solid rgba(38,132,255,.14); }
.list-item.attention { background: rgba(255,138,61,.08); border-color: rgba(255,138,61,.14); }
.list-item small { display: block; margin-top: 6px; color: #8aa0b5; line-height: 1.6; }
.list-item span { display: block; margin-top: 6px; color: #5f7a94; line-height: 1.7; }
.empty-text { color: #5f7a94; margin: 12px 0 0; }

@media (max-width: 1200px) {
  .summary-grid,
  .chart-grid,
  .list-grid { grid-template-columns: 1fr; }
}
</style>
