<script setup>
import { nextTick, onMounted, ref, watch } from 'vue'

const props = defineProps({
  loading: { type: Boolean, default: false },
  alerts: { type: Array, default: () => [] },
  stats: { type: Object, default: null }
})

const emit = defineEmits(['refresh'])
const levelChartRef = ref(null)
const keywordChartRef = ref(null)

function drawCharts() {
  if (!window.echarts) return
  if (levelChartRef.value) {
    const old = window.echarts.getInstanceByDom(levelChartRef.value)
    if (old) old.dispose()
    const chart = window.echarts.init(levelChartRef.value)
    const levelData = props.stats?.levelDistribution || []
    chart.setOption({
      tooltip: { trigger: 'item' },
      series: [{ type: 'pie', radius: ['42%', '68%'], data: levelData }]
    })
  }
  if (keywordChartRef.value) {
    const old = window.echarts.getInstanceByDom(keywordChartRef.value)
    if (old) old.dispose()
    const chart = window.echarts.init(keywordChartRef.value)
    const keywordData = props.stats?.keywords || []
    chart.setOption({
      tooltip: { trigger: 'axis' },
      grid: { top: 18, right: 18, bottom: 28, left: 34 },
      xAxis: { type: 'category', data: keywordData.map((item) => item.name), axisLabel: { rotate: 20 } },
      yAxis: { type: 'value', splitLine: { lineStyle: { color: 'rgba(60,90,120,.1)' } } },
      series: [{ type: 'bar', data: keywordData.map((item) => item.value), itemStyle: { color: '#2684ff', borderRadius: [6, 6, 0, 0] } }]
    })
  }
}

watch(() => [props.alerts, props.stats], async () => {
  await nextTick()
  drawCharts()
}, { deep: true })

onMounted(drawCharts)
</script>

<template>
  <article class="panel-card">
    <div class="head">
      <div>
        <h3>预警情报</h3>
        <p>{{ stats?.report || '采集公开天气预警与气象公报，形成结构化情报面板。' }}</p>
      </div>
      <button class="primary-btn" :disabled="loading" @click="$emit('refresh')">{{ loading ? '刷新中...' : '手动刷新' }}</button>
    </div>

    <div class="metrics">
      <div class="metric"><span>情报总量</span><strong>{{ stats?.summary?.total || 0 }}</strong></div>
      <div class="metric"><span>来源数</span><strong>{{ stats?.summary?.sourceCount || 0 }}</strong></div>
      <div class="metric"><span>覆盖地区</span><strong>{{ stats?.summary?.regionCount || 0 }}</strong></div>
    </div>

    <div class="charts">
      <div ref="levelChartRef" class="chart"></div>
      <div ref="keywordChartRef" class="chart"></div>
    </div>

    <div v-if="alerts?.length" class="list">
      <div v-for="item in alerts.slice(0, 6)" :key="item.dedup_hash" class="list-item">
        <strong>{{ item.title }}</strong>
        <span>{{ item.source_name || item.source || '官方来源' }} · {{ item.region }} · {{ item.warning_type }} · {{ item.warning_level }} · {{ item.published_at }}</span>
        <small>{{ item.content }}</small>
      </div>
    </div>
    <p v-else class="empty-text">{{ loading ? '加载中...' : '暂无预警情报' }}</p>
  </article>
</template>

<style scoped>
.panel-card { padding: 18px; border-radius: 22px; border: 1px solid rgba(28,70,107,.12); background: rgba(255,255,255,.9); box-shadow: 0 18px 40px rgba(27,77,113,.08); }
.head { display: flex; align-items: flex-start; justify-content: space-between; gap: 12px; }
.head h3 { margin: 0; font-size: 20px; color: #16334c; }
.head p { margin: 8px 0 0; color: #5f7a94; line-height: 1.7; }
.primary-btn { min-height: 40px; border: none; border-radius: 14px; padding: 0 14px; color: #fff; font-weight: 700; background: linear-gradient(135deg, #2684ff, #58b2ff); cursor: pointer; }
.primary-btn:disabled { opacity: .65; cursor: not-allowed; }
.metrics { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 12px; margin: 14px 0; }
.metric { padding: 14px; border-radius: 18px; border: 1px solid rgba(28,70,107,.12); background: rgba(255,255,255,.82); }
.metric span { color: #5f7a94; }
.metric strong { display: block; margin-top: 8px; font-size: 30px; color: #16334c; }
.charts { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 12px; }
.chart { height: 260px; }
.list { display: grid; gap: 10px; margin-top: 14px; }
.list-item { padding: 12px 14px; border-radius: 14px; background: rgba(255,255,255,.82); border: 1px solid rgba(28,70,107,.12); }
.list-item span, .list-item small { display: block; color: #5f7a94; line-height: 1.7; }
.empty-text { color: #5f7a94; margin: 12px 0 0; }
</style>
