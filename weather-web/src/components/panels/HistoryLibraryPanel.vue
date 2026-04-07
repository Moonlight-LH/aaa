<script setup>
import { nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'

const props = defineProps({
  loading: { type: Boolean, default: false },
  syncing: { type: Boolean, default: false },
  overview: { type: Object, default: null },
  cityAnalysis: { type: Object, default: null },
  city: { type: String, default: '北京' },
  days: { type: Number, default: 90 }
})

const emit = defineEmits(['refresh', 'sync'])
const sourceChartRef = ref(null)
const trendChartRef = ref(null)

function disposeChart(domRef) {
  if (!window.echarts || !domRef.value) return
  const chart = window.echarts.getInstanceByDom(domRef.value)
  if (chart) chart.dispose()
}

function drawSourceChart() {
  if (!window.echarts || !sourceChartRef.value) return
  const sourceTypes = props.overview?.sourceTypes || {}
  const entries = Object.entries(sourceTypes)
  disposeChart(sourceChartRef)
  if (!entries.length) return

  const chart = window.echarts.init(sourceChartRef.value)
  chart.setOption({
    tooltip: { trigger: 'item' },
    legend: { bottom: 0, textStyle: { color: '#4d6982' } },
    series: [
      {
        type: 'pie',
        radius: ['46%', '72%'],
        center: ['50%', '46%'],
        label: { color: '#355471', formatter: '{b}\n{d}%' },
        data: entries.map(([name, value]) => ({ name, value }))
      }
    ]
  })
}

function drawTrendChart() {
  if (!window.echarts || !trendChartRef.value) return
  const series = props.cityAnalysis?.series || []
  disposeChart(trendChartRef)
  if (!series.length) return

  const chart = window.echarts.init(trendChartRef.value)
  chart.setOption({
    tooltip: { trigger: 'axis' },
    legend: { top: 0, textStyle: { color: '#4d6982' } },
    grid: { top: 36, left: 36, right: 20, bottom: 32 },
    xAxis: {
      type: 'category',
      data: series.map((item) => String(item.date || '').slice(5)),
      axisLine: { lineStyle: { color: 'rgba(45,80,120,.18)' } }
    },
    yAxis: {
      type: 'value',
      splitLine: { lineStyle: { color: 'rgba(45,80,120,.10)' } }
    },
    series: [
      {
        name: '均温',
        type: 'line',
        smooth: true,
        data: series.map((item) => Number(item.avgTemp || 0)),
        lineStyle: { color: '#2684ff', width: 3 },
        itemStyle: { color: '#2684ff' }
      },
      {
        name: '最高温',
        type: 'line',
        smooth: true,
        data: series.map((item) => Number(item.highTemp || 0)),
        lineStyle: { color: '#ef7d2d' },
        itemStyle: { color: '#ef7d2d' }
      },
      {
        name: '最低温',
        type: 'line',
        smooth: true,
        data: series.map((item) => Number(item.lowTemp || 0)),
        lineStyle: { color: '#16a085', type: 'dashed' },
        itemStyle: { color: '#16a085' }
      }
    ]
  })
}

async function renderCharts() {
  await nextTick()
  drawSourceChart()
  drawTrendChart()
}

watch(() => props.overview, renderCharts, { deep: true })
watch(() => props.cityAnalysis, renderCharts, { deep: true })
watch(() => props.days, renderCharts)

onMounted(renderCharts)
onBeforeUnmount(() => {
  disposeChart(sourceChartRef)
  disposeChart(trendChartRef)
})
</script>

<template>
  <article class="panel-card">
    <div class="head">
      <div>
        <h3>历史天气库</h3>
        <p>{{ overview?.report || `${city} 近 ${days} 天历史样本将用于查库分析与趋势展示。` }}</p>
      </div>
      <div class="actions">
        <button class="ghost-btn" :disabled="loading || syncing" @click="$emit('refresh')">
          {{ loading ? '加载中...' : '刷新分析' }}
        </button>
        <button class="primary-btn" :disabled="syncing" @click="$emit('sync')">
          {{ syncing ? '同步中...' : '同步历史库' }}
        </button>
      </div>
    </div>

    <div class="kpis">
      <div class="kpi">
        <span>历史记录数</span>
        <strong>{{ overview?.summary?.rowCount || 0 }}</strong>
        <small>覆盖城市 {{ overview?.summary?.cityCount || 0 }}</small>
      </div>
      <div class="kpi">
        <span>最新日期</span>
        <strong>{{ overview?.summary?.latestDate || '--' }}</strong>
        <small>分析窗口 {{ overview?.summary?.days || days }} 天</small>
      </div>
      <div class="kpi">
        <span>{{ cityAnalysis?.city || city }} 均温</span>
        <strong>{{ cityAnalysis?.summary?.avgTemp ?? overview?.summary?.avgTemp ?? 0 }}℃</strong>
        <small>湿度 {{ cityAnalysis?.summary?.avgHumidity ?? overview?.summary?.avgHumidity ?? 0 }}%</small>
      </div>
    </div>

    <div class="cards two">
      <div class="inner-card">
        <h4>数据来源结构</h4>
        <div ref="sourceChartRef" class="chart"></div>
      </div>
      <div class="inner-card">
        <h4>{{ cityAnalysis?.city || city }} 历史走势</h4>
        <div ref="trendChartRef" class="chart"></div>
      </div>
    </div>

    <div class="cards two">
      <div class="inner-card">
        <h4>重点城市覆盖</h4>
        <div v-if="overview?.topCities?.length" class="list">
          <div v-for="item in overview.topCities.slice(0, 6)" :key="`${item.city}-${item.count}`" class="list-item">
            <strong>{{ item.city }}</strong>
            <span>{{ item.count }} 天</span>
          </div>
        </div>
        <p v-else class="empty-text">{{ loading ? '加载中...' : '暂无统计结果' }}</p>
      </div>
      <div class="inner-card">
        <h4>最近入库样本</h4>
        <div v-if="overview?.recentRows?.length" class="list">
          <div v-for="row in overview.recentRows.slice(0, 6)" :key="`${row.city}-${row.weather_date}`" class="list-item stacked">
            <strong>{{ row.city }} · {{ row.weather_date }}</strong>
            <span>{{ row.weather_text }} · 均温 {{ row.avg_temp ?? row.avgTemp }}℃ · 来源 {{ row.source_type || row.sourceType }}</span>
          </div>
        </div>
        <p v-else class="empty-text">{{ loading ? '加载中...' : '暂无入库记录' }}</p>
      </div>
    </div>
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
.kpi span, .kpi small { color: #5f7a94; }
.kpi strong { display: block; margin: 8px 0 6px; font-size: 28px; line-height: 1; color: #16334c; }
.cards.two { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 12px; margin-top: 12px; }
.inner-card { padding: 14px; border-radius: 18px; border: 1px solid rgba(28,70,107,.12); background: rgba(255,255,255,.84); }
.inner-card h4 { margin: 0 0 12px; font-size: 16px; color: #16334c; }
.chart { height: 300px; }
.list { display: grid; gap: 10px; }
.list-item { display: flex; align-items: center; justify-content: space-between; gap: 12px; padding: 12px 14px; border-radius: 14px; background: #f5f9ff; color: #355471; }
.list-item.stacked { display: grid; justify-content: stretch; }
.empty-text { color: #5f7a94; margin: 8px 0 0; }
@media (max-width: 980px) {
  .head { flex-direction: column; }
  .kpis, .cards.two { grid-template-columns: 1fr; }
}
</style>
