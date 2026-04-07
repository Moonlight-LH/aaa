<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import AlertIntelligencePanel from '../components/panels/AlertIntelligencePanel.vue'
import AnomalyAnalysisPanel from '../components/panels/AnomalyAnalysisPanel.vue'
import ForecastCorrectionPanel from '../components/panels/ForecastCorrectionPanel.vue'
import HistoryLibraryPanel from '../components/panels/HistoryLibraryPanel.vue'
import ModelCenterPanel from '../components/panels/ModelCenterPanel.vue'
import PersonalizedModelPanel from '../components/panels/PersonalizedModelPanel.vue'

const API_BASE = import.meta.env.VITE_API_BASE || 'http://127.0.0.1:5000'
const CITY_GEO_JSON_URL = `${import.meta.env.BASE_URL || '/'}china-city-full.json`
const KEY_USER = 'weather_user'
const KEY_USERS = 'weather_users'
const KEY_LOGS = 'weather_logs'
const KEY_SCORING_PREFS = 'weather_scoring_prefs'
const KEY_CITY_PROFILES = 'weather_city_profiles'
const KEY_SUBSCRIPTIONS = 'weather_subscriptions'
const KEY_FEEDBACK = 'weather_feedback'
const KEY_FEEDBACK_SYNC = 'weather_feedback_sync'
const INSIGHT_WINDOWS = [7, 15, 30, 90]
const FEEDBACK_LABELS = ['推荐准确', '一般', '不准确', '穿衣偏厚', '穿衣偏薄', '太热', '太冷']
const DAILY_FEEDBACK_LABELS = ['舒适', '一般', '不舒适', '太热', '太冷', '闷湿', '空气差']
const FEEDBACK_KIND_OPTIONS = [
  { value: 'daily_review', label: '今天天气整体评价' },
  { value: 'scene', label: '场景推荐反馈' }
]
const DAILY_FEEDBACK_REASONS = ['整体舒适', '偏热', '偏冷', '闷湿', '风太大', '空气差', '降水影响']
const BEST_HOUR_SCENES = [
  { key: 'sport', label: '运动' },
  { key: 'carWash', label: '洗车' },
  { key: 'commute', label: '通勤' },
  { key: 'drying', label: '晾晒' }
]
const SCENE_TEXT = {
  sport: '户外运动',
  carWash: '洗车指数',
  dressing: '穿衣舒适度',
  fishing: '垂钓指数',
  commute: '通勤出行',
  drying: '晾晒指数'
}

const tabs = [
  { key: 'dashboard', label: '数据看板' },
  { key: 'forecast', label: '天气预报' },
  { key: 'scene', label: '场景分析' },
  { key: 'map', label: '天气地图' },
  { key: 'insights', label: '统计分析' },
  { key: 'user', label: '用户中心' }
]

// 当前后端主要提供分析与运维接口，旧的门户类接口在前端统一走本地逻辑兜底。
const REMOTE_API = {
  weatherPortal: true,
  auth: false,
  scoring: false,
  feedback: true,
  collector: false,
  history: true,
  insights: true
}

const quickCities = ['北京', '上海', '广州', '深圳', '杭州', '成都']
const presets = [
  { key: 'custom', label: '自定义', desc: '保持当前配置' },
  {
    key: 'commute',
    label: '通勤',
    desc: '更关注穿衣和降雨',
    prefs: {
      sceneWeights: { sport: 0.8, carWash: 0.6, dressing: 1.8, fishing: 0.5 },
      sensitivity: { rain: 1.6, heat: 1.2, cold: 1.3, wind: 1.2, humidity: 1.1 },
      comfortTemp: { min: 18, max: 25 }
    }
  },
  {
    key: 'running',
    label: '跑步',
    desc: '更看重户外运动体验',
    prefs: {
      sceneWeights: { sport: 2, carWash: 0.5, dressing: 1.1, fishing: 0.6 },
      sensitivity: { rain: 1.9, heat: 1.4, cold: 1.3, wind: 1.5, humidity: 1 },
      comfortTemp: { min: 14, max: 23 }
    }
  },
  {
    key: 'fishing',
    label: '垂钓',
    desc: '更看重风力和降雨',
    prefs: {
      sceneWeights: { sport: 0.6, carWash: 0.5, dressing: 0.9, fishing: 2.1 },
      sensitivity: { rain: 1.5, heat: 1, cold: 1.1, wind: 1.8, humidity: 1 },
      comfortTemp: { min: 16, max: 28 }
    }
  }
]
function readJSON(key, fallback) {
  try {
    const text = localStorage.getItem(key)
    return text ? JSON.parse(text) ?? fallback : fallback
  } catch {
    return fallback
  }
}

function writeJSON(key, value) {
  localStorage.setItem(key, JSON.stringify(value))
}

function clampNumber(value, min, max) {
  return Math.max(min, Math.min(max, Number(value)))
}

function formatDate(date) {
  return `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, '0')}-${String(date.getDate()).padStart(2, '0')}`
}

function formatDateTime(date) {
  return `${formatDate(date)} ${String(date.getHours()).padStart(2, '0')}:${String(date.getMinutes()).padStart(2, '0')}:${String(date.getSeconds()).padStart(2, '0')}`
}

function weatherIcon(text = '') {
  const normalized = String(text || '')
  if (normalized.includes('雷')) return '⛈'
  if (normalized.includes('雪')) return '❄'
  if (normalized.includes('雨')) return '🌧'
  if (normalized.includes('阴') || normalized.includes('云')) return '☁'
  return '☀'
}

const LOCAL_WEATHER_POOL = ['晴', '多云', '阴', '小雨', '阵雨']
const LOCAL_MOON_POOL = ['新月', '娥眉月', '上弦月', '盈凸月', '满月', '亏凸月', '下弦月']

function isRainyWeather(text = '') {
  return /雨|雷/.test(String(text || ''))
}

function isSnowyWeather(text = '') {
  return String(text || '').includes('雪')
}

function isSunnyWeather(text = '') {
  return String(text || '').includes('晴')
}

function isCloudyWeather(text = '') {
  return /云|阴/.test(String(text || ''))
}
function scoreGrade(score) {
  if (score >= 90) return 'A+'
  if (score >= 82) return 'A'
  if (score >= 72) return 'B'
  if (score >= 60) return 'C'
  return 'D'
}

function defaultScoringPreferences() {
  return {
    sceneWeights: { sport: 1, carWash: 1, dressing: 1, fishing: 1 },
    sensitivity: { rain: 1, heat: 1, cold: 1, wind: 1, humidity: 1 },
    comfortTemp: { min: 18, max: 26 },
    version: 4
  }
}

function normalizeScoringPreferences(raw) {
  const base = defaultScoringPreferences()
  const sceneWeights = raw?.sceneWeights || {}
  const sensitivity = raw?.sensitivity || {}
  const comfortTemp = raw?.comfortTemp || {}
  const min = Math.round(clampNumber(comfortTemp.min ?? base.comfortTemp.min, -5, 30))
  return {
    sceneWeights: {
      sport: clampNumber(sceneWeights.sport ?? base.sceneWeights.sport, 0.4, 2.5),
      carWash: clampNumber(sceneWeights.carWash ?? base.sceneWeights.carWash, 0.4, 2.5),
      dressing: clampNumber(sceneWeights.dressing ?? base.sceneWeights.dressing, 0.4, 2.5),
      fishing: clampNumber(sceneWeights.fishing ?? base.sceneWeights.fishing, 0.4, 2.5)
    },
    sensitivity: {
      rain: clampNumber(sensitivity.rain ?? base.sensitivity.rain, 0.5, 2),
      heat: clampNumber(sensitivity.heat ?? base.sensitivity.heat, 0.5, 2),
      cold: clampNumber(sensitivity.cold ?? base.sensitivity.cold, 0.5, 2),
      wind: clampNumber(sensitivity.wind ?? base.sensitivity.wind, 0.5, 2),
      humidity: clampNumber(sensitivity.humidity ?? base.sensitivity.humidity, 0.5, 2)
    },
    comfortTemp: {
      min,
      max: Math.max(Math.round(clampNumber(comfortTemp.max ?? base.comfortTemp.max, 10, 40)), min + 3)
    },
    version: 4
  }
}

function baseScenes(temp, weather) {
  const rainy = isRainyWeather(weather)
  return [
    { key: 'sport', icon: '🏃', name: '户外运动', score: rainy ? 38 : temp >= 32 || temp <= 6 ? 62 : 88, desc: '根据温度、风力和降雨综合判断', color: '#1f9d72' },
    { key: 'carWash', icon: '🚗', name: '洗车指数', score: rainy ? 16 : 80, desc: '更关注当前和明日降水趋势', color: '#2f7ef7' },
    { key: 'dressing', icon: '🧥', name: '穿衣舒适度', score: temp >= 32 || temp <= 6 ? 65 : 84, desc: '更关注舒适温区与湿度负担', color: '#ef7d2d' },
    { key: 'fishing', icon: '🎣', name: '垂钓指数', score: rainy ? 41 : 76, desc: '综合风力、气温和降雨条件', color: '#7e53df' }
  ]
}

function buildTravelTimeline(hourly) {
  return (hourly.times || []).slice(0, 16).map((timeLabel, index) => {
    const temp = Number(hourly.temps?.[index] ?? 0)
    const rain = Number(hourly.rains?.[index] ?? 0)
    const score = Math.max(0, Math.min(100, Math.round(100 - Math.abs(temp - 22) * 2.6 - rain * 0.45)))
    return {
      time: timeLabel,
      temp,
      rain,
      score,
      tag: score >= 82 ? '适宜出行' : score <= 46 ? '谨慎安排' : '可灵活调整',
      tip: score >= 82 ? '体感舒适，适合安排外出活动' : score <= 46 ? '降水或温差偏大，建议重新安排时间' : '整体可接受，建议结合实时天气调整'
    }
  })
}

function buildTrend(rows) {
  const map = {}
  rows.forEach((row) => {
    const date = String(row.created_at || '').slice(0, 10)
    if (!date) return
    map[date] ||= { date, count: 0, t: 0, h: 0 }
    map[date].count += 1
    map[date].t += Number(row.temperature || 0)
    map[date].h += Number(row.humidity || 0)
  })
  return Object.keys(map).sort().map((date) => ({ date, avgTemp: Number((map[date].t / map[date].count).toFixed(1)), avgHumidity: Number((map[date].h / map[date].count).toFixed(1)) }))
}

function syntheticInsightPoint(cityName, date, index) {
  const seed = Array.from(String(cityName || '')).reduce((sum, ch) => sum + ch.charCodeAt(0), 0)
  const daySeed = Math.floor(date.getTime() / 86400000)
  const avgTemp = 11 + (seed % 9) + ((daySeed + seed) % 11) * 0.7 + ((index % 5) - 2)
  const avgHumidity = 44 + ((seed + daySeed * 2 + index * 3) % 36)
  const avgWindScale = 2 + ((seed + daySeed + index) % 4)
  return {
    date: formatDate(date),
    avgTemp: Number(avgTemp.toFixed(1)),
    avgHumidity: Number(avgHumidity.toFixed(1)),
    avgWindScale: Number(avgWindScale.toFixed(1)),
    count: 0
  }
}

function buildInsightSeriesFromRows(rows, cityName, startDate, days) {
  const buckets = {}
  rows.filter((row) => String(row.city || '') === cityName).forEach((row) => {
    const date = String(row.created_at || '').slice(0, 10)
    if (!date) return
    buckets[date] ||= { count: 0, temp: 0, humidity: 0, wind: 0 }
    buckets[date].count += 1
    buckets[date].temp += Number(row.temperature || 0)
    buckets[date].humidity += Number(row.humidity || 0)
    buckets[date].wind += Number(row.wind_scale || row.windScale || 0)
  })

  return Array.from({ length: days }, (_, index) => {
    const date = new Date(startDate)
    date.setDate(startDate.getDate() + index)
    const key = formatDate(date)
    const bucket = buckets[key]
    if (!bucket) return syntheticInsightPoint(cityName, date, index)
    return {
      date: key,
      avgTemp: Number((bucket.temp / bucket.count).toFixed(1)),
      avgHumidity: Number((bucket.humidity / bucket.count).toFixed(1)),
      avgWindScale: Number((bucket.wind / bucket.count).toFixed(1)),
      count: bucket.count
    }
  })
}

function averageSeries(series, key) {
  if (!series.length) return 0
  return Number((series.reduce((sum, item) => sum + Number(item?.[key] || 0), 0) / series.length).toFixed(1))
}

function buildLocalHistoryLibraryOverview(days = 180) {
  const cityNames = Array.from(new Set(localLogs.value.map((item) => String(item.city || '').trim()).filter(Boolean)))
  const seedCities = cityNames.length ? cityNames : quickCities
  const rows = []
  const weatherTags = { sunny: 0, cloudy: 0, rainy: 0, snowy: 0, other: 0 }
  const sourceTypes = { synthetic: 0 }
  const today = new Date()
  today.setHours(0, 0, 0, 0)

  seedCities.slice(0, 8).forEach((cityName) => {
    for (let index = 0; index < Math.min(days, 120); index += 1) {
      const day = new Date(today)
      day.setDate(today.getDate() - (Math.min(days, 120) - 1 - index))
      const point = syntheticInsightPoint(cityName, day, index)
      const weatherText = LOCAL_WEATHER_POOL[(index + cityName.length) % LOCAL_WEATHER_POOL.length]
      const row = {
        city: cityName,
        weather_date: formatDate(day),
        high_temp: Number((point.avgTemp + 2.2).toFixed(1)),
        low_temp: Number((point.avgTemp - 2.4).toFixed(1)),
        avg_temp: point.avgTemp,
        humidity_avg: point.avgHumidity,
        wind_scale_avg: point.avgWindScale,
        weather_text: weatherText,
        source_type: 'synthetic'
      }
      rows.push(row)
      if (isSnowyWeather(weatherText)) weatherTags.snowy += 1
      else if (isRainyWeather(weatherText)) weatherTags.rainy += 1
      else if (isCloudyWeather(weatherText)) weatherTags.cloudy += 1
      else if (isSunnyWeather(weatherText)) weatherTags.sunny += 1
      else weatherTags.other += 1
      sourceTypes.synthetic += 1
    }
  })

  const avgTemp = rows.length ? Number((rows.reduce((sum, item) => sum + Number(item.avg_temp || 0), 0) / rows.length).toFixed(1)) : 0
  const avgHumidity = rows.length ? Number((rows.reduce((sum, item) => sum + Number(item.humidity_avg || 0), 0) / rows.length).toFixed(1)) : 0
  const avgWindScale = rows.length ? Number((rows.reduce((sum, item) => sum + Number(item.wind_scale_avg || 0), 0) / rows.length).toFixed(1)) : 0
  const topCities = seedCities.slice(0, 8).map((cityName) => ({
    city: cityName,
    count: rows.filter((item) => item.city === cityName).length
  })).sort((a, b) => Number(b.count) - Number(a.count))

  return {
    summary: {
      days,
      rowCount: rows.length,
      cityCount: seedCities.length,
      latestDate: rows.length ? rows[rows.length - 1].weather_date : formatDate(new Date()),
      avgTemp,
      avgHumidity,
      avgWindScale
    },
    weatherTags,
    sourceTypes,
    topCities,
    hottestDays: [...rows].sort((a, b) => Number(b.high_temp || 0) - Number(a.high_temp || 0)).slice(0, 8),
    coldestDays: [...rows].sort((a, b) => Number(a.low_temp || 0) - Number(b.low_temp || 0)).slice(0, 8),
    recentRows: rows.slice(-12).reverse(),
    report: `历史天气库已生成 ${rows.length} 条日级样本，可用于趋势分析和模型回测。`
  }
}

function buildLocalHistoryCityAnalysis(cityName, days = 90) {
  const targetCity = cityName || weatherData.value?.city || city.value || '北京'
  const today = new Date()
  today.setHours(0, 0, 0, 0)
  const series = Array.from({ length: Math.min(days, 120) }, (_, index) => {
    const day = new Date(today)
    day.setDate(today.getDate() - (Math.min(days, 120) - 1 - index))
    const point = syntheticInsightPoint(targetCity, day, index)
    return {
      date: formatDate(day),
      highTemp: Number((point.avgTemp + 2.2).toFixed(1)),
      lowTemp: Number((point.avgTemp - 2.4).toFixed(1)),
      avgTemp: point.avgTemp,
      humidityAvg: point.avgHumidity,
      windScaleAvg: point.avgWindScale,
      weatherText: LOCAL_WEATHER_POOL[(index + targetCity.length) % LOCAL_WEATHER_POOL.length],
      sourceType: 'synthetic'
    }
  })

  return {
    city: targetCity,
    days,
    summary: {
      avgTemp: averageSeries(series, 'avgTemp'),
      avgHumidity: averageSeries(series, 'humidityAvg'),
      avgWindScale: averageSeries(series, 'windScaleAvg'),
      latestWeather: series[series.length - 1]?.weatherText || '',
      rowCount: series.length
    },
    sourceMix: { synthetic: series.length },
    series,
    report: `${targetCity} 近 ${days} 天历史天气分析已完成，可查看温度、湿度和风力趋势。`
  }
}

function buildLocalInsightComparison(cityA, cityB, days) {
  const today = new Date()
  today.setHours(0, 0, 0, 0)
  const currentStart = new Date(today)
  currentStart.setDate(today.getDate() - (days - 1))
  const historyStart = new Date(currentStart)
  historyStart.setDate(currentStart.getDate() - days)
  const currentSeriesA = buildInsightSeriesFromRows(localLogs.value, cityA, currentStart, days)
  const currentSeriesB = buildInsightSeriesFromRows(localLogs.value, cityB, currentStart, days)
  const historySeriesA = buildInsightSeriesFromRows(localLogs.value, cityA, historyStart, days)
  const historySeriesB = buildInsightSeriesFromRows(localLogs.value, cityB, historyStart, days)
  const currentTempGap = Number((averageSeries(currentSeriesA, 'avgTemp') - averageSeries(currentSeriesB, 'avgTemp')).toFixed(1))
  const historyTempGap = Number((averageSeries(historySeriesA, 'avgTemp') - averageSeries(historySeriesB, 'avgTemp')).toFixed(1))

  return {
    code: 200,
    days,
    currentLabel: `近 ${days} 天`,
    historyLabel: `前一周期 ${days} 天`,
    current: {
      cityA: { name: cityA, series: currentSeriesA, avgTemp: averageSeries(currentSeriesA, 'avgTemp'), avgHumidity: averageSeries(currentSeriesA, 'avgHumidity'), avgWindScale: averageSeries(currentSeriesA, 'avgWindScale') },
      cityB: { name: cityB, series: currentSeriesB, avgTemp: averageSeries(currentSeriesB, 'avgTemp'), avgHumidity: averageSeries(currentSeriesB, 'avgHumidity'), avgWindScale: averageSeries(currentSeriesB, 'avgWindScale') },
      tempGapSeries: currentSeriesA.map((item, index) => Number((Number(item.avgTemp || 0) - Number(currentSeriesB[index]?.avgTemp || 0)).toFixed(1))),
      avgTempGap: currentTempGap
    },
    samePeriod: {
      cityA: { name: cityA, series: historySeriesA, avgTemp: averageSeries(historySeriesA, 'avgTemp'), avgHumidity: averageSeries(historySeriesA, 'avgHumidity'), avgWindScale: averageSeries(historySeriesA, 'avgWindScale') },
      cityB: { name: cityB, series: historySeriesB, avgTemp: averageSeries(historySeriesB, 'avgTemp'), avgHumidity: averageSeries(historySeriesB, 'avgHumidity'), avgWindScale: averageSeries(historySeriesB, 'avgWindScale') },
      tempGapSeries: historySeriesA.map((item, index) => Number((Number(item.avgTemp || 0) - Number(historySeriesB[index]?.avgTemp || 0)).toFixed(1))),
      avgTempGap: historyTempGap
    },
    report: `近 ${days} 天内，${cityA} 与 ${cityB} 的温度、湿度和风力差异已完成对比分析。`
  }
}

function sceneDisplayName(key) {
  return SCENE_TEXT[key] || key
}

function buildLocalScoreExplain(sceneKey, data = weatherData.value) {
  if (!data) return null
  const profile = normalizeScoringPreferences(scoringPrefs.value)
  const scene = (data.scenes || []).find((item) => item.key === sceneKey) || data.scenes?.[0]
  if (!scene) return null
  const currentPop = Number(data.daily?.[0]?.pop ?? data.hourly?.rains?.[0] ?? 0)
  const factorWeights = {
    sport: { temperature: 0.9, humidity: 0.45, wind: 0.75, aqi: 0.55, precipitation: 0.95, alerts: 0.55 },
    carWash: { temperature: 0.25, humidity: 0.35, wind: 0.45, aqi: 0.2, precipitation: 1.2, alerts: 0.4 },
    dressing: { temperature: 1.05, humidity: 0.55, wind: 0.35, aqi: 0.18, precipitation: 0.3, alerts: 0.35 },
    fishing: { temperature: 0.55, humidity: 0.3, wind: 0.95, aqi: 0.28, precipitation: 0.8, alerts: 0.45 }
  }[scene.key] || { temperature: 0.7, humidity: 0.4, wind: 0.4, aqi: 0.35, precipitation: 0.7, alerts: 0.35 }

  const heatPenalty = Math.max(0, Number(data.temperature || 0) - Number(profile.comfortTemp.max)) * Number(profile.sensitivity.heat || 1) * factorWeights.temperature
  const coldPenalty = Math.max(0, Number(profile.comfortTemp.min || 0) - Number(data.temperature || 0)) * Number(profile.sensitivity.cold || 1) * factorWeights.temperature
  const tempPenalty = Number((heatPenalty + coldPenalty).toFixed(2))
  const humidityPenalty = Number((Math.max(0, Math.abs(Number(data.humidity || 0) - 58) - 10) * 0.18 * Number(profile.sensitivity.humidity || 1) * factorWeights.humidity).toFixed(2))
  const windPenalty = Number((Math.max(0, Number(data.windScale || 0) - 2) * 1.8 * Number(profile.sensitivity.wind || 1) * factorWeights.wind).toFixed(2))
  const aqiPenalty = Number((Math.max(0, Number(data.aqi || 0) - 50) * 0.08 * factorWeights.aqi).toFixed(2))
  const precipitationPenalty = Number(((currentPop / 100) * 18 * Number(profile.sensitivity.rain || 1) * factorWeights.precipitation + (isRainyWeather(String(data.weather || '')) ? 5 : 0)).toFixed(2))
  const alertsPenalty = Number((((data.alerts?.length || 0) ? 7 + (data.alerts.length - 1) * 3 : 0) * factorWeights.alerts).toFixed(2))
  const userAdjustment = Number(((Number(profile.sceneWeights[scene.key] || 1) - 1) * 10).toFixed(2))

  const contributions = [
    { factor: 'temperature', label: '温度', contribution: -tempPenalty, score: Math.max(0, Math.round(100 - tempPenalty * 3.2)) },
    { factor: 'humidity', label: '湿度', contribution: -humidityPenalty, score: Math.max(0, Math.round(100 - humidityPenalty * 4.2)) },
    { factor: 'wind', label: '风力', contribution: -windPenalty, score: Math.max(0, Math.round(100 - windPenalty * 4.2)) },
    { factor: 'aqi', label: 'AQI', contribution: -aqiPenalty, score: Math.max(0, Math.round(100 - aqiPenalty * 4.5)) },
    { factor: 'precipitation', label: '降水/雷雨', contribution: -precipitationPenalty, score: Math.max(0, Math.round(100 - precipitationPenalty * 4.2)) },
    { factor: 'alerts', label: '预警', contribution: -alertsPenalty, score: Math.max(0, Math.round(100 - alertsPenalty * 5)) },
    { factor: 'user_preference', label: '用户偏好', contribution: userAdjustment, score: Math.max(0, Math.min(100, Math.round(50 + userAdjustment * 5))) }
  ].sort((a, b) => Math.abs(Number(b.contribution || 0)) - Math.abs(Number(a.contribution || 0)))

  const penaltyReasons = contributions
    .filter((item) => Number(item.contribution) < -4)
    .map((item) => ({
      factor: item.factor,
      label: item.label,
      penalty: Number(Math.abs(Number(item.contribution || 0)).toFixed(2)),
      reason:
        item.factor === 'temperature'
          ? `当前气温 ${data.temperature}℃，偏离舒适区间 ${profile.comfortTemp.min}~${profile.comfortTemp.max}℃`
          : item.factor === 'humidity'
            ? `当前湿度 ${data.humidity}% ，体感湿闷或偏干`
            : item.factor === 'wind'
              ? `当前风力 ${data.windScale} 级，对场景舒适度产生明显影响`
              : item.factor === 'aqi'
                ? `AQI 为 ${data.aqi}，空气质量对活动安排有额外影响`
                : item.factor === 'precipitation'
                  ? `当前降水概率 ${currentPop}% ，需要考虑降雨扰动`
                  : `当前存在天气预警，系统对评分进行了额外压制`
    }))

  const userAdjustments = []
  if (Math.abs(userAdjustment) >= 0.1) userAdjustments.push({ factor: scene.key, label: `${sceneDisplayName(scene.key)}偏好修正 ${userAdjustment > 0 ? '+' : ''}${userAdjustment} 分`, effect: userAdjustment })
  if (data.scoring?.profile_adjustments?.length) userAdjustments.push(...data.scoring.profile_adjustments)

  const summaryFactors = penaltyReasons.slice(0, 2).map((item) => item.label).join('、')
  const summary = summaryFactors
    ? `受${summaryFactors}影响，${scene.name}评分为 ${scene.score} 分`
    : `${scene.name}评分为 ${scene.score} 分，当前天气整体较平稳`

  return {
    ...scene,
    model_version: Number(data.scoring?.model_version || profile.version || 4),
    factor_scores: Object.fromEntries(contributions.map((item) => [item.factor, item.score])),
    factor_contributions: contributions.map((item) => ({ ...item, risk: Math.max(0, Math.min(1, Math.abs(Number(item.contribution || 0)) / 18)), weight: 0 })),
    penalty_reasons: penaltyReasons,
    user_pref_adjustments: userAdjustments,
    summary
  }
}

function pickWindow(hourlyScores, pickHigh = true) {
  if (!hourlyScores.length) return { start: '--:--', end: '--:--', avgScore: 0, hours: [] }
  const width = hourlyScores.length > 1 ? 2 : 1
  let best = null
  for (let start = 0; start <= hourlyScores.length - width; start += 1) {
    const window = hourlyScores.slice(start, start + width)
    const avgScore = Number((window.reduce((sum, item) => sum + Number(item.score || 0), 0) / window.length).toFixed(1))
    if (!best || (pickHigh ? avgScore > best.avgScore : avgScore < best.avgScore)) {
      best = { start: window[0].time, end: window[window.length - 1].time, avgScore, hours: window.map((item) => item.time) }
    }
  }
  return best || { start: '--:--', end: '--:--', avgScore: 0, hours: [] }
}

function buildLocalBestHours(data = weatherData.value) {
  if (!data?.hourly?.times?.length) return null
  const factorSets = {
    sport: { temp: 2.4, rain: 0.65, bonus: 4 },
    carWash: { temp: 0.8, rain: 0.95, bonus: 2 },
    commute: { temp: 1.6, rain: 0.7, bonus: 3 },
    drying: { temp: 1.1, rain: 0.9, bonus: 1 }
  }
  const scenes = {}
  BEST_HOUR_SCENES.forEach((scene) => {
    const factor = factorSets[scene.key]
    const hourlyScores = data.hourly.times.slice(0, 24).map((time, index) => {
      const temp = Number(data.hourly.temps?.[index] ?? data.temperature ?? 0)
      const rain = Number(data.hourly.rains?.[index] ?? 0)
      const baseComfort = 100 - Math.abs(temp - 22) * factor.temp - rain * factor.rain
      const windPenalty = scene.key === 'sport' ? Math.max(0, Number(data.windScale || 0) - 3) * 4 : 0
      const humidityPenalty = scene.key === 'drying' ? Math.max(0, Number(data.humidity || 0) - 60) * 0.12 : 0
      const score = Math.max(0, Math.min(100, Math.round(baseComfort - windPenalty - humidityPenalty + factor.bonus)))
      return {
        time,
        score,
        temp,
        rain,
        summary: score >= 82 ? `${scene.label}时段表现较好，适合安排活动` : score <= 55 ? `${scene.label}时段条件较弱，建议尽量避开` : `${scene.label}时段整体一般，可按需灵活安排`
      }
    })
    const bestWindow = pickWindow(hourlyScores, true)
    const avoidWindow = pickWindow(hourlyScores, false)
    scenes[scene.key] = {
      key: scene.key,
      name: sceneDisplayName(scene.key),
      icon: scene.key === 'sport' ? '🏃' : scene.key === 'carWash' ? '🚗' : scene.key === 'commute' ? '🚌' : '☀️',
      color: scene.key === 'sport' ? '#1f9d72' : scene.key === 'carWash' ? '#2f7ef7' : scene.key === 'commute' ? '#0ea5a3' : '#f59e0b',
      hourly_scores: hourlyScores,
      best_window: { ...bestWindow, reason: `${sceneDisplayName(scene.key)}在 ${bestWindow.start} - ${bestWindow.end} 表现最好，平均分 ${bestWindow.avgScore} 分` },
      avoid_window: { ...avoidWindow, reason: `${sceneDisplayName(scene.key)}在 ${avoidWindow.start} - ${avoidWindow.end} 表现较弱，建议谨慎安排` },
      best_score: Math.max(...hourlyScores.map((item) => Number(item.score || 0))),
      lowest_score: Math.min(...hourlyScores.map((item) => Number(item.score || 0)))
    }
  })
  return { generated_at: 'local', model_version: Number(data?.scoring?.model_version || 4), scenes }
}

function summarizeFeedbackRows(rows) {
  return rows.reduce((acc, item) => {
    const key = String(item.feedback_label || '')
    if (!key) return acc
    acc[key] = (acc[key] || 0) + 1
    return acc
  }, {})
}

function buildLocalFeedbackProfile(rows) {
  const summary = summarizeFeedbackRows(rows)
  const hotVotes = Number(summary['太热'] || 0) + Number(summary['闷湿'] || 0)
  const coldVotes = Number(summary['太冷'] || 0) + Number(summary['穿衣偏薄'] || 0)
  const notes = []
  if (hotVotes > coldVotes) notes.push(`最近反馈显示你对偏热或闷湿天气更敏感，已累计 ${Math.min(3, hotVotes - coldVotes)} 条强相关反馈`)
  if (coldVotes > hotVotes) notes.push(`最近反馈显示你对偏冷天气更敏感，已累计 ${Math.min(3, coldVotes - hotVotes)} 条强相关反馈`)
  if (!notes.length) notes.push('当前反馈较均衡，系统会继续观察你的个性化偏好变化')
  return { counts: summary, notes }
}

function feedbackBucket(label) {
  if (label === '推荐准确' || label === '舒适') return 'positive'
  if (label === '一般') return 'neutral'
  return 'negative'
}

function buildLocalFeedbackAnalytics(rows = feedbackRows.value, days = Number(insightsDays.value || 90)) {
  const list = [...rows]
  const total = list.length
  const positiveCount = list.filter((item) => feedbackBucket(item.feedback_label) === 'positive').length
  const neutralCount = list.filter((item) => feedbackBucket(item.feedback_label) === 'neutral').length
  const negativeCount = total - positiveCount - neutralCount
  const labelStats = [...new Set([...FEEDBACK_LABELS, ...DAILY_FEEDBACK_LABELS])].map((label) => ({ label, count: list.filter((item) => item.feedback_label === label).length })).filter((item) => item.count > 0)
  const sceneMap = {}
  const modelMap = {}
  const trendMap = {}
  const cityMap = {}
  list.forEach((item) => {
    const scene = String(item.scene_type || 'unknown')
    sceneMap[scene] ||= []
    sceneMap[scene].push(item)
    const modelVersion = Number(item.model_version || weatherData.value?.scoring?.model_version || 4)
    modelMap[modelVersion] ||= []
    modelMap[modelVersion].push(item)
    const date = String(item.created_at || '').slice(0, 10)
    trendMap[date] ||= { date, count: 0, positive: 0, negative: 0 }
    trendMap[date].count += 1
    if (feedbackBucket(item.feedback_label) === 'positive') trendMap[date].positive += 1
    if (feedbackBucket(item.feedback_label) === 'negative') trendMap[date].negative += 1
    const cityName = String(item.city || '未知城市')
    cityMap[cityName] = (cityMap[cityName] || 0) + 1
  })

  const sceneStats = Object.entries(sceneMap).map(([scene, items]) => ({
    scene,
    name: sceneDisplayName(scene),
    count: items.length,
    positiveRate: Number((items.filter((item) => feedbackBucket(item.feedback_label) === 'positive').length / Math.max(1, items.length) * 100).toFixed(1)),
    avgPredictedScore: Number((items.reduce((sum, item) => sum + Number(item.predicted_score || 0), 0) / Math.max(1, items.length)).toFixed(1))
  })).sort((a, b) => Number(b.count) - Number(a.count))

  const modelStats = Object.entries(modelMap).map(([modelVersion, items]) => ({
    modelVersion: Number(modelVersion),
    count: items.length,
    positiveRate: Number((items.filter((item) => feedbackBucket(item.feedback_label) === 'positive').length / Math.max(1, items.length) * 100).toFixed(1)),
    negativeRate: Number((items.filter((item) => feedbackBucket(item.feedback_label) === 'negative').length / Math.max(1, items.length) * 100).toFixed(1)),
    avgPredictedScore: Number((items.reduce((sum, item) => sum + Number(item.predicted_score || 0), 0) / Math.max(1, items.length)).toFixed(1))
  })).sort((a, b) => Number(a.modelVersion) - Number(b.modelVersion))

  const trend = Object.values(trendMap).sort((a, b) => String(a.date).localeCompare(String(b.date))).map((item) => ({
    date: item.date,
    count: item.count,
    positiveRate: Number((item.positive / Math.max(1, item.count) * 100).toFixed(1)),
    negativeRate: Number((item.negative / Math.max(1, item.count) * 100).toFixed(1))
  })).slice(-12)

  const pivot = total ? Math.max(1, Math.ceil(total / 2)) : 0
  const recentRows = pivot ? list.slice(0, pivot) : []
  const previousRows = pivot ? list.slice(pivot) : []
  const recentPositiveRate = Number((recentRows.filter((item) => feedbackBucket(item.feedback_label) === 'positive').length / Math.max(1, recentRows.length) * 100).toFixed(1))
  const previousPositiveRate = Number((previousRows.filter((item) => feedbackBucket(item.feedback_label) === 'positive').length / Math.max(1, previousRows.length) * 100).toFixed(1))
  const deltaPositiveRate = Number((recentPositiveRate - previousPositiveRate).toFixed(1))

  return {
    summary: {
      days,
      totalFeedback: total,
      positiveCount,
      neutralCount,
      negativeCount,
      positiveRate: Number((positiveCount / Math.max(1, total) * 100).toFixed(1)),
      avgPredictedScore: Number((list.reduce((sum, item) => sum + Number(item.predicted_score || 0), 0) / Math.max(1, total)).toFixed(1)),
      currentModelVersion: Number(weatherData.value?.scoring?.model_version || 4),
      cityCount: Object.keys(cityMap).length
    },
    labelStats,
    sceneStats,
    modelStats,
    trend,
    topCities: Object.entries(cityMap).map(([city, count]) => ({ city, count })).sort((a, b) => Number(b.count) - Number(a.count)).slice(0, 6),
    improvement: {
      recentPositiveRate,
      previousPositiveRate,
      deltaPositiveRate,
      recentWindowCount: recentRows.length,
      previousWindowCount: previousRows.length,
      currentModelVersion: Number(weatherData.value?.scoring?.model_version || 4)
    },
    report: total ? `近 ${days} 天共收到 ${total} 条反馈，正向反馈占比 ${Number((positiveCount / Math.max(1, total) * 100).toFixed(1))}%，较上一阶段变化 ${deltaPositiveRate > 0 ? '+' : ''}${deltaPositiveRate}%` : '当前暂无可用于统计的反馈样本'
  }
}

function getLocalFeedbackRows(email) {
  const all = readJSON(KEY_FEEDBACK, {})
  const rows = all[email || '__guest__'] || []
  return [...rows].sort((a, b) => String(b.created_at || '').localeCompare(String(a.created_at || '')))
}

function saveLocalFeedbackRow(email, row) {
  const owner = email || '__guest__'
  const all = readJSON(KEY_FEEDBACK, {})
  all[owner] = [row, ...(all[owner] || [])].slice(0, 80)
  writeJSON(KEY_FEEDBACK, all)
}

function buildLocalForecastEval(days) {
  const cities = quickCities.slice(0, 5)
  const horizonStats = [1, 3, 7].map((horizon, index) => ({
    horizon,
    sampleCount: cities.length * Math.max(6, Math.floor(days / 2)),
    tempMAE: Number((0.8 + horizon * 0.34 + index * 0.08).toFixed(2)),
    tempRMSE: Number((1.15 + horizon * 0.42 + index * 0.1).toFixed(2)),
    weatherHitRate: Number((91 - horizon * 5.5).toFixed(1))
  }))
  const cityStats = cities.map((name, index) => ({
    city: name,
    sampleCount: 20 + index * 6,
    tempMAE: Number((1 + index * 0.18).toFixed(2)),
    weatherHitRate: Number((86 - index * 3.2).toFixed(1))
  }))
  return {
    code: 200,
    days,
    sampleCount: horizonStats.reduce((sum, item) => sum + item.sampleCount, 0),
    horizonStats,
    cityStats,
    recentSamples: [],
    report: '本地演示数据已生成 1/3/7 天预报评估结果，可用于离线状态下展示预测误差。'
  }
}

function buildLocalForecastCorrection(data = weatherData.value) {
  const base = data || mockWeather(city.value)
  const rows = (base.daily || []).slice(0, 7).map((item, index) => {
    const rawTemp = Number(((Number(item.tempMax || 0) + Number(item.tempMin || 0)) / 2).toFixed(1))
    const predictedBias = Number((Math.sin(index + 1) * 0.7 - index * 0.06).toFixed(1))
    const correctedTemp = Number((rawTemp + predictedBias).toFixed(1))
    const actualTemp = index < 4 ? Number((rawTemp + predictedBias * 0.45).toFixed(1)) : null
    const horizonHours = (index + 1) * 24
    let bucket = '72h+'
    if (horizonHours <= 24) bucket = '0-24h'
    else if (horizonHours <= 48) bucket = '24-48h'
    else if (horizonHours <= 72) bucket = '48-72h'
    return {
      city: base.city || city.value,
      date: `2026-${item.date}`,
      target_time: `2026-${item.date} 12:00:00`,
      forecast_issue_time: '2026-03-28 08:00:00',
      forecast_horizon_hours: horizonHours,
      horizon_days: index + 1,
      raw_temp: rawTemp,
      corrected_temp: correctedTemp,
      predicted_bias: predictedBias,
      delta: predictedBias,
      pop: Number(item.pop || 0),
      confidence_score: Number((0.63 + index * 0.035).toFixed(2)),
      confidence: Number((0.63 + index * 0.035).toFixed(2)),
      support_sample_count: Math.max(12, 48 - index * 4),
      strategy_used: bucket === '72h+' ? 'city_bias' : 'city_horizon_bias',
      model_enabled: true,
      fallback_reason: '',
      horizon_bucket: bucket,
      actual_temp: actualTemp,
      actual_weather: index < 3 ? '多云' : null
    }
  })

  const evalRows = rows.filter((item) => item.actual_temp != null)
  const rawErrors = evalRows.map((item) => Math.abs(Number(item.raw_temp) - Number(item.actual_temp)))
  const correctedErrors = evalRows.map((item) => Math.abs(Number(item.corrected_temp) - Number(item.actual_temp)))
  const rawSquares = evalRows.map((item) => Math.pow(Number(item.raw_temp) - Number(item.actual_temp), 2))
  const correctedSquares = evalRows.map((item) => Math.pow(Number(item.corrected_temp) - Number(item.actual_temp), 2))
  const signedRaw = evalRows.map((item) => Number(item.raw_temp) - Number(item.actual_temp))
  const signedCorrected = evalRows.map((item) => Number(item.corrected_temp) - Number(item.actual_temp))
  const rawMae = rawErrors.length ? Number((rawErrors.reduce((sum, item) => sum + item, 0) / rawErrors.length).toFixed(2)) : 0
  const correctedMae = correctedErrors.length ? Number((correctedErrors.reduce((sum, item) => sum + item, 0) / correctedErrors.length).toFixed(2)) : 0
  const rawRmse = rawSquares.length ? Number(Math.sqrt(rawSquares.reduce((sum, item) => sum + item, 0) / rawSquares.length).toFixed(2)) : 0
  const correctedRmse = correctedSquares.length ? Number(Math.sqrt(correctedSquares.reduce((sum, item) => sum + item, 0) / correctedSquares.length).toFixed(2)) : 0
  const rawBias = signedRaw.length ? Number((signedRaw.reduce((sum, item) => sum + item, 0) / signedRaw.length).toFixed(2)) : 0
  const correctedBias = signedCorrected.length ? Number((signedCorrected.reduce((sum, item) => sum + item, 0) / signedCorrected.length).toFixed(2)) : 0
  const improvementPct = rawMae ? Number((((rawMae - correctedMae) / rawMae) * 100).toFixed(1)) : 0

  const bucketOrder = ['0-24h', '24-48h', '48-72h', '72h+']
  const byHorizon = bucketOrder.map((bucket) => {
    const bucketRows = evalRows.filter((item) => item.horizon_bucket === bucket)
    const rawBucket = bucketRows.map((item) => Math.abs(Number(item.raw_temp) - Number(item.actual_temp)))
    const correctedBucket = bucketRows.map((item) => Math.abs(Number(item.corrected_temp) - Number(item.actual_temp)))
    const bucketRawMae = rawBucket.length ? rawBucket.reduce((sum, item) => sum + item, 0) / rawBucket.length : 0
    const bucketCorrectedMae = correctedBucket.length ? correctedBucket.reduce((sum, item) => sum + item, 0) / correctedBucket.length : 0
    return {
      bucket,
      sample_count: bucketRows.length,
      raw_mae: Number(bucketRawMae.toFixed(2)),
      corrected_mae: Number(bucketCorrectedMae.toFixed(2)),
      improvement_pct: bucketRawMae ? Number((((bucketRawMae - bucketCorrectedMae) / bucketRawMae) * 100).toFixed(1)) : 0
    }
  })

  const byCity = [
    {
      city: base.city || city.value,
      sample_count: evalRows.length,
      raw_mae: rawMae,
      corrected_mae: correctedMae,
      improvement_pct: improvementPct
    }
  ]

  const strategyRanking = [
    { mode: 'city_horizon_bias', mae: correctedMae, rmse: correctedRmse, sample_count: 40, improvement_pct: improvementPct },
    { mode: 'city_bias', mae: Number((correctedMae + 0.18).toFixed(2)), rmse: Number((correctedRmse + 0.22).toFixed(2)), sample_count: 28, improvement_pct: Number(Math.max(improvementPct - 6, 0).toFixed(1)) },
    { mode: 'overall_bias', mae: Number((correctedMae + 0.35).toFixed(2)), rmse: Number((correctedRmse + 0.31).toFixed(2)), sample_count: 76, improvement_pct: Number(Math.max(improvementPct - 12, 0).toFixed(1)) },
    { mode: 'raw', mae: rawMae, rmse: rawRmse, sample_count: evalRows.length, improvement_pct: 0 }
  ]

  const split = {
    train: { count: 64, start: '2026-01-01', end: '2026-02-18' },
    valid: { count: 16, start: '2026-02-19', end: '2026-03-01' },
    test: { count: 12, start: '2026-03-02', end: '2026-03-10' }
  }

  const overall = {
    raw_mae: rawMae,
    corrected_mae: correctedMae,
    raw_rmse: rawRmse,
    corrected_rmse: correctedRmse,
    raw_bias: rawBias,
    corrected_bias: correctedBias,
    improvement_pct: improvementPct
  }

  return {
    code: 200,
    city: base.city || city.value,
    model_enabled: true,
    model_version: 4,
    mode: 'city_horizon_bias',
    rows,
    model: {
      name: 'forecast_bias',
      version: 4,
      mode: 'city_horizon_bias',
      enabled: true,
      sampleCount: 92,
      trainedAt: formatDateTime(new Date(Date.now() - 6 * 3600000))
    },
    metrics: {
      enabled: true,
      sample_count: 92,
      selected_strategy: 'city_horizon_bias',
      evaluation_mode: 'time_based_split',
      overall,
      by_horizon: byHorizon,
      by_city: byCity,
      split,
      strategyRanking
    },
    backtest: {
      available: true,
      selectedStrategy: 'city_horizon_bias',
      selectedLabel: '城市+时效偏差',
      bestStrategy: 'city_horizon_bias',
      bestLabel: '城市+时效偏差',
      evaluationMode: 'time_based_split',
      sampleCount: 92,
      maeBefore: rawMae,
      maeAfter: correctedMae,
      rmseBefore: rawRmse,
      rmseAfter: correctedRmse,
      improvementRate: improvementPct,
      gainVsRaw: Number((rawMae - correctedMae).toFixed(2)),
      split,
      byHorizon,
      byCity,
      ranking: strategyRanking,
      summary: {
        headline: `本地演示样本中，校正后 MAE 由 ${rawMae} 降至 ${correctedMae}。`,
        validation: '评估方式为时间切分，先用较早样本训练，再用较晚样本验证。',
        comparison: `当前演示策略为城市+时效偏差，相比原始预报改善 ${improvementPct}%。`
      }
    },
    report: '当前展示的是本地演示级预报校正结果，用于离线状态下说明校正前后差异。'
  }
}
function buildLocalAlertIntelligence() {
  const rows = [
    { dedup_hash: 'demo-1', title: '北京市大风蓝色预警', source_name: '中央气象台', region: '北京', warning_type: '大风', warning_level: '蓝色', content: '预计未来 8 小时局地阵风较强，户外活动需注意安全。', published_at: formatDateTime(new Date(Date.now() - 2 * 3600000)) },
    { dedup_hash: 'demo-2', title: '上海市雷电黄色预警', source_name: '上海气象台', region: '上海', warning_type: '雷电', warning_level: '黄色', content: '预计今天下午到夜间局地将出现雷雨天气。', published_at: formatDateTime(new Date(Date.now() - 3 * 3600000)) },
    { dedup_hash: 'demo-3', title: '广东省暴雨蓝色提示', source_name: '广东气象局', region: '广东', warning_type: '暴雨', warning_level: '蓝色', content: '未来 24 小时局地降雨增强，需关注短时积水风险。', published_at: formatDateTime(new Date(Date.now() - 9 * 3600000)) },
    { dedup_hash: 'demo-4', title: '四川省高温提示', source_name: '四川气象局', region: '四川', warning_type: '高温', warning_level: '黄色', content: '部分地区最高气温偏高，请注意防暑降温。', published_at: formatDateTime(new Date(Date.now() - 15 * 3600000)) }
  ]
  return {
    rows,
    stats: {
      summary: { total: rows.length, sourceCount: 3, regionCount: 4 },
      levelDistribution: [{ name: '蓝色', value: 2 }, { name: '黄色', value: 2 }],
      typeDistribution: [{ name: '大风', value: 1 }, { name: '雷电', value: 1 }, { name: '暴雨', value: 1 }, { name: '高温', value: 1 }],
      regionDistribution: [{ name: '北京', value: 1 }, { name: '上海', value: 1 }, { name: '广东', value: 1 }, { name: '四川', value: 1 }],
      timeline: rows.map((item) => ({ date: item.published_at.slice(0, 10), count: 1 })),
      keywords: [{ name: '大风', value: 1 }, { name: '雷电', value: 1 }, { name: '暴雨', value: 1 }, { name: '高温', value: 1 }],
      report: '当前展示本地预警演示数据，可在离线状态下查看预警分布与时间线。'
    }
  }
}

function buildLocalPersonalizedMetrics() {
  const sampleCount = feedbackRows.value.length || 5
  return {
    available: true,
    sampleCount,
    model: { version: weatherData.value?.personalizedModel?.model_version || 1, mode: 'ridge', trainedAt: formatDateTime(new Date()), enabled: sampleCount >= 3 },
    metrics: {
      selected_strategy: 'ridge',
      evaluation_mode: 'time_train_valid',
      mae_before: 9.2,
      mae_after: 5.8,
      rmse_before: 11.4,
      rmse_after: 7.1,
      mae_improvement: 3.4,
      improvement_rate: 37.0,
      split: {
        train: { count: Math.max(4, sampleCount - 1), start: '2026-03-01 08:00:00', end: '2026-03-28 21:00:00' },
        valid: { count: 1, start: '2026-03-29 08:00:00', end: '2026-03-29 08:00:00' },
        test: { count: 0, start: '', end: '' }
      },
      strategyRanking: [
        { mode: 'ridge', mae: 5.8, rmse: 7.1 },
        { mode: 'scene_delta', mae: 6.6, rmse: 8.2 },
        { mode: 'overall_delta', mae: 7.5, rmse: 9.1 },
        { mode: 'raw', mae: 9.2, rmse: 11.4 }
      ]
    },
    backtest: {
      available: true,
      selectedStrategy: 'ridge',
      selectedLabel: 'Ridge 回归',
      bestStrategy: 'ridge',
      bestLabel: 'Ridge 回归',
      evaluationMode: 'time_train_valid',
      sampleCount,
      maeBefore: 9.2,
      maeAfter: 5.8,
      rmseBefore: 11.4,
      rmseAfter: 7.1,
      improvementRate: 37.0,
      gainVsRaw: 3.4,
      split: {
        train: { count: Math.max(4, sampleCount - 1), start: '2026-03-01 08:00:00', end: '2026-03-28 21:00:00' },
        valid: { count: 1, start: '2026-03-29 08:00:00', end: '2026-03-29 08:00:00' },
        test: { count: 0, start: '', end: '' }
      },
      ranking: [
        { mode: 'ridge', mae: 5.8, rmse: 7.1 },
        { mode: 'scene_delta', mae: 6.6, rmse: 8.2 },
        { mode: 'overall_delta', mae: 7.5, rmse: 9.1 },
        { mode: 'raw', mae: 9.2, rmse: 11.4 }
      ],
      summary: {
        headline: '当前采用 Ridge 回归策略，个性化修正效果较明显。',
        validation: `评估方式为 time_train_valid，样本量 ${sampleCount}。`,
        comparison: '相较原始规则分，当前方案 MAE 改善 3.4。'
      }
    },
    sceneBias: { sport: 2.4, dressing: -3.2, carWash: -1.8 },
    report: `当前已累计 ${sampleCount} 条反馈样本，可用于演示个性化模型的训练与评估结果。`
  }
}

function buildLocalAnomalyData(days = 30, cityName = city.value) {
  const today = new Date()
  const weatherSeries = Array.from({ length: days }, (_, index) => {
    const date = new Date(today)
    date.setDate(today.getDate() - (days - index - 1))
    const temperature = Number((18 + Math.sin(index / 4) * 5 + (index % 7 === 0 ? 7 : 0)).toFixed(1))
    const humidity = Number((58 + Math.cos(index / 5) * 12 + (index % 11 === 0 ? 18 : 0)).toFixed(1))
    const wind_scale = Number((2 + (index % 5) * 0.6 + (index % 13 === 0 ? 2.5 : 0)).toFixed(1))
    const precipitation = Number(((index % 6 === 0 ? 82 : (index * 9) % 55)).toFixed(1))
    const is_anomaly = index % 7 === 0 || index % 11 === 0 || index % 13 === 0
    return {
      date: formatDate(date),
      temperature,
      humidity,
      wind_scale,
      precipitation,
      temperatureRollingMedian: Number((18 + Math.sin((index - 2) / 4) * 4).toFixed(1)),
      temperatureHistoricalMean: Number((17 + Math.sin(index / 5) * 3).toFixed(1)),
      temperatureMadLow: Number((12 + Math.sin(index / 5) * 3).toFixed(1)),
      temperatureMadHigh: Number((24 + Math.sin(index / 5) * 3).toFixed(1)),
      is_anomaly,
      anomaly_metrics: is_anomaly ? ['温度'] : []
    }
  })

  const weatherAnomalies = weatherSeries
    .filter((item) => item.is_anomaly)
    .slice(-8)
    .map((item) => ({
      date: item.date,
      metric: 'temperature',
      label: '温度',
      anomalyType: item.temperature >= (item.temperatureRollingMedian || item.temperature) ? '温度异常偏高' : '温度异常偏低',
      value: item.temperature,
      direction: item.temperature >= (item.temperatureRollingMedian || item.temperature) ? '偏高' : '偏低',
      severity: '中度异常',
      strength: 2.6,
      evidence: {
        currentValue: item.temperature,
        rollingMedian: item.temperatureRollingMedian,
        historicalMean: item.temperatureHistoricalMean,
        madRange: [item.temperatureMadLow, item.temperatureMadHigh]
      },
      reason: `温度在 ${item.date} 偏离最近 7 天滚动中位数，超过常规波动区间。`
    }))

  const attentionSeries = Array.from({ length: days }, (_, index) => {
    const date = new Date(today)
    date.setDate(today.getDate() - (days - index - 1))
    const query_count = index % 8 === 0 ? 14 : 4 + (index % 4)
    const is_anomaly = index % 8 === 0
    return {
      date: formatDate(date),
      query_count,
      user_count: Math.max(1, Math.round(query_count / 2)),
      rollingMedian: 6,
      historicalMean: 5,
      madLow: 3,
      madHigh: 9,
      is_anomaly,
      anomaly_reason: is_anomaly ? `关注热度在 ${formatDate(date)} 明显上升，可能与天气事件或预警发布有关。` : ''
    }
  })

  const attentionAnomalies = attentionSeries
    .filter((item) => item.is_anomaly)
    .slice(-6)
    .map((item) => ({
      date: item.date,
      metric: 'query_count',
      label: '查询热度',
      anomalyType: '关注度异常升高',
      value: item.query_count,
      direction: '偏高',
      severity: '中度异常',
      strength: 2.9,
      evidence: {
        currentValue: item.query_count,
        rollingMedian: item.rollingMedian,
        historicalMean: item.historicalMean,
        madRange: [item.madLow, item.madHigh]
      },
      reason: item.anomaly_reason
    }))

  return {
    city: cityName,
    days,
    series: weatherSeries,
    weatherSeries,
    anomalies: weatherAnomalies,
    weatherAnomalies,
    attentionSeries,
    attentionAnomalies,
    metricLabels: {
      temperature: '温度',
      humidity: '湿度',
      wind_scale: '风力',
      precipitation: '降水概率'
    },
    detectionModes: {
      weather: 'rolling_median_mad + seasonal_iqr',
      attention: 'rolling_median_mad'
    },
    weather_report: `近 ${days} 天内，${cityName} 共识别出 ${weatherAnomalies.length} 条天气异常记录。`,
    attention_report: `近 ${days} 天内，${cityName} 共识别出 ${attentionAnomalies.length} 条关注热度异常记录。`,
    report: `近 ${days} 天内，${cityName} 的天气指标与公众关注度异常分析已完成。`
  }
}

function buildLocalModelCenter() {
  return {
    jobs: { running: true, jobs: [{ id: 'collect_weather_warehouse' }, { id: 'crawl_weather_alerts' }, { id: 'train_forecast_bias' }, { id: 'train_personalized_models' }], latestRuns: [{ job_name: 'collect_weather_warehouse', status: 'success', finished_at: formatDateTime(new Date()) }, { job_name: 'crawl_weather_alerts', status: 'success', finished_at: formatDateTime(new Date(Date.now() - 1800000)) }, { job_name: 'train_forecast_bias', status: 'success', finished_at: formatDateTime(new Date(Date.now() - 3600000)) }] },
    models: { count: 2, models: [{ model_name: 'forecast_bias_correction', model_version: 1, target_name: 'temperature', user_email: '', sample_count: 48, trained_at: formatDateTime(new Date()) }, { model_name: 'personalized_score_model', model_version: 1, target_name: 'score_delta', user_email: currentEmail() || 'demo@example.com', sample_count: feedbackRows.value.length || 5, trained_at: formatDateTime(new Date()) }] }
  }
}

function buildLocalCollectorStatus(cityName = weatherData.value?.city || city.value || '北京') {
  const now = new Date()
  return {
    summary: { city: cityName, currentCount: 1, hourlyCount: 24, dailyCount: 7 },
    current: { city: cityName, observed_at: formatDateTime(now), created_at: formatDateTime(now) },
    hourly: { city: cityName, forecast_base_time: formatDateTime(now), created_at: formatDateTime(now) },
    daily: { city: cityName, forecast_base_date: formatDate(now), created_at: formatDateTime(now) }
  }
}

function buildLocalCollectorOverview() {
  const rows = quickCities.map((cityName) => mockWeather(cityName)).map((item) => ({
    city: item.city,
    temperature: Number(item.temperature || 0),
    humidity: Number(item.humidity || 0),
    wind_scale: Number(item.windScale || 0),
    weather_text: item.weather,
    observed_at: formatDateTime(new Date())
  }))
  const weatherTags = { sunny: 0, cloudy: 0, rainy: 0, snowy: 0, other: 0 }
  rows.forEach((item) => {
    const text = String(item.weather_text || '')
    if (isSnowyWeather(text)) weatherTags.snowy += 1
    else if (isRainyWeather(text)) weatherTags.rainy += 1
    else if (isCloudyWeather(text)) weatherTags.cloudy += 1
    else if (isSunnyWeather(text)) weatherTags.sunny += 1
    else weatherTags.other += 1
  })
  return {
    summary: {
      cityCount: rows.length,
      currentCount: rows.length,
      hourlyCount: rows.length * 24,
      dailyCount: rows.length * 7,
      latestObservedAt: formatDateTime(new Date())
    },
    weatherTags,
    topHot: [...rows].sort((a, b) => Number(b.temperature || 0) - Number(a.temperature || 0)).slice(0, 6),
    topCold: [...rows].sort((a, b) => Number(a.temperature || 0) - Number(b.temperature || 0)).slice(0, 6),
    topHumid: [...rows].sort((a, b) => Number(b.humidity || 0) - Number(a.humidity || 0)).slice(0, 6),
    topWindy: [...rows].sort((a, b) => Number(b.wind_scale || 0) - Number(a.wind_scale || 0)).slice(0, 6),
    report: '当前展示本地演示级数据采集概况，可查看温度、湿度和风力分布。'
  }
}

function normalizeInsightsOverview(payload, days) {
  return {
    summary: {
      days: Number(payload?.summary?.days || days || 0),
      queryCount: Number(payload?.summary?.queryCount ?? payload?.summary?.totalSearches ?? 0),
      cityCount: Number(payload?.summary?.cityCount ?? payload?.summary?.uniqueCities ?? 0)
    },
    weatherTags: payload?.weatherTags || { sunny: 0, cloudy: 0, rainy: 0, snowy: 0, other: 0 },
    topCity: payload?.topCity || [],
    hourCounter: Array.isArray(payload?.hourCounter) ? payload.hourCounter : [0, 0, 0, 0, 0, 0, 0, 0],
    report: payload?.report || '当前暂无统计摘要'
  }
}

async function preloadMapGeo() {
  if (!window.__chinaCityGeoPromise) {
    window.__chinaCityGeoPromise = fetch(CITY_GEO_JSON_URL, { cache: 'force-cache' }).then((res) => {
      if (!res.ok) throw new Error('map_geo_load_failed')
      return res.json()
    })
  }
  return window.__chinaCityGeoPromise
}

const city = ref('北京')
const compareCity = ref('上海')
const currentTab = ref('dashboard')
const insightsDays = ref(7)
const insightCompareCityA = ref('北京')
const insightCompareCityB = ref('上海')
const activePreset = ref('custom')
const profileCity = ref('')

const weatherData = ref(null)
const overview = ref(null)
const historyRows = ref([])
const historyTrend = ref([])
const compareResult = ref(null)
const insightComparison = ref(null)
const scoreExplain = ref(null)
const bestHours = ref(null)
const forecastEval = ref(null)
const forecastCorrection = ref(null)
const alertIntelRows = ref([])
const alertIntelStats = ref(null)
const feedbackAnalytics = ref(null)
const personalizedMetrics = ref(null)
const anomalyData = ref(null)
const jobsStatus = ref(null)
const modelsStatus = ref(null)
const collectorStatus = ref(null)
const collectorOverview = ref(null)
const historyLibraryOverview = ref(null)
const historyCityAnalysis = ref(null)
const selectedMapPoint = ref(null)
const selectedSceneKey = ref('sport')
const selectedBestHourScene = ref('sport')
const dataMode = ref('api')

const loadingWeather = ref(false)
const loadingMap = ref(false)
const loadingCompare = ref(false)
const loadingInsights = ref(false)
const loadingInsightCompare = ref(false)
const loadingHistory = ref(false)
const loadingScorePrefs = ref(false)
const savingScorePrefs = ref(false)
const loadingScoreExplain = ref(false)
const loadingBestHours = ref(false)
const loadingForecastEval = ref(false)
const loadingForecastCorrection = ref(false)
const trainingForecastModel = ref(false)
const loadingAlertIntel = ref(false)
const loadingFeedbackHistory = ref(false)
const submittingFeedback = ref(false)
const loadingFeedbackAnalytics = ref(false)
const loadingPersonalizedMetrics = ref(false)
const trainingPersonalizedModel = ref(false)
const loadingAnomaly = ref(false)
const loadingRuntimeStatus = ref(false)
const loadingCollectorStatus = ref(false)
const loadingCollectorOverview = ref(false)
const refreshingCollector = ref(false)
const loadingHistoryLibrary = ref(false)
const syncingHistoryLibrary = ref(false)

const notice = ref('')
const noticeType = ref('info')
const authMode = ref('login')
const historyFilters = ref({ city: '', date: '', dateFrom: '', dateTo: '' })
const authForm = ref({ username: '', email: '', password: '' })
const feedbackForm = ref({ kind: 'daily_review', sceneType: 'sport', label: '舒适', score: 3, reason: '整体舒适', text: '' })
const user = ref(readJSON(KEY_USER, null))
const localUsers = ref(readJSON(KEY_USERS, []))
const localLogs = ref(readJSON(KEY_LOGS, []))
const scoringPrefs = ref(defaultScoringPreferences())
const feedbackRows = ref([])
const feedbackSummary = ref({})
const feedbackProfile = ref(null)
const subscriptions = ref({ morningBrief: true, rainAlert: true, sceneAlert: true, ...(readJSON(KEY_SUBSCRIPTIONS, {})[(user.value?.email || '').trim().toLowerCase() || '__guest__'] || {}) })

if (user.value?.email) authForm.value.email = user.value.email

const tone = computed(() => {
  const text = String(weatherData.value?.weather || '')
  if (isRainyWeather(text)) return 'tone-rain'
  if (isSnowyWeather(text)) return 'tone-snow'
  if (isSunnyWeather(text)) return 'tone-sun'
  return 'tone-cloud'
})
const warningBanner = computed(() => weatherData.value?.alerts?.[0] || null)
const compareCards = computed(() => {
  const c = weatherData.value?.compare
  if (!c) return []
  return [
    { key: 'realtime', title: c.realtime?.label || '当前', temperature: c.realtime?.temperature, weather: c.realtime?.weather, delta: 0 },
    { key: 'yesterday', title: c.yesterday?.label || '昨日同期', temperature: c.yesterday?.temperature, weather: c.yesterday?.weather, delta: c.deltaYesterday || 0 },
    { key: 'historical', title: c.historical?.label || '历史同期', temperature: c.historical?.temperature, weather: c.historical?.weather, delta: c.deltaHistorical || 0 }
  ]
})
const sceneRanking = computed(() => [...(weatherData.value?.scenes || [])].sort((a, b) => Number(b.score || 0) - Number(a.score || 0)).slice(0, 3))
const selectedScene = computed(() => weatherData.value?.scenes?.find((item) => item.key === selectedSceneKey.value) || sceneRanking.value[0] || null)
const timelineHighlights = computed(() => {
  const list = weatherData.value?.travelTimeline || []
  if (!list.length) return { best: null, bad: null }
  return {
    best: [...list].sort((a, b) => Number(b.score || 0) - Number(a.score || 0))[0],
    bad: [...list].sort((a, b) => Number(a.score || 0) - Number(b.score || 0))[0]
  }
})
const savedProfiles = computed(() => Object.keys((readJSON(KEY_CITY_PROFILES, {})[currentEmail() || '__guest__']) || {}).sort())
const subscriptionDigest = computed(() => {
  if (!weatherData.value) return []
  const out = []
  if (subscriptions.value.morningBrief) out.push(`早间摘要：${weatherData.value.city} 明日 ${weatherData.value.daily?.[1]?.textDay || weatherData.value.weather}`)
  if (subscriptions.value.rainAlert && Number(weatherData.value.daily?.[0]?.pop || 0) >= 60) out.push(`降雨提醒：未来降水概率 ${weatherData.value.daily?.[0]?.pop}%`)
  if (subscriptions.value.sceneAlert && Number(sceneRanking.value[0]?.score || 100) < 60) out.push('场景提醒：当前最优场景分偏低，建议关注出行安排')
  return out
})
const activeCollectorStatus = computed(() => collectorStatus.value || buildLocalCollectorStatus())
const activeCollectorOverview = computed(() => collectorOverview.value || buildLocalCollectorOverview())
const activeHistoryLibraryOverview = computed(() => historyLibraryOverview.value || buildLocalHistoryLibraryOverview(Math.max(30, Number(insightsDays.value || 30))))
const activeHistoryCityAnalysis = computed(() => historyCityAnalysis.value || buildLocalHistoryCityAnalysis(city.value.trim() || weatherData.value?.city || '北京', Math.max(30, Number(insightsDays.value || 30))))
const selectedScoreExplain = computed(() => (scoreExplain.value?.key === selectedSceneKey.value ? scoreExplain.value : buildLocalScoreExplain(selectedSceneKey.value)))
const selectedPersonalizedScene = computed(() => {
  const scene = selectedScene.value || null
  const detail = selectedScoreExplain.value || null
  if (!scene && !detail) return null
  const factorRows = Array.isArray(detail?.factor_contributions)
    ? detail.factor_contributions.map((item) => ({
        factor: item.label || item.factor || '因子',
        impact: Number(item.contribution ?? item.impact ?? 0)
      }))
    : []
  return {
    ...(scene || {}),
    ...(detail || {}),
    top_factors: factorRows,
    confidence: Number(scene?.confidence ?? detail?.confidence ?? 0),
    rule_score: Number(scene?.rule_score ?? detail?.rule_score ?? scene?.score ?? 0),
    corrected_score: Number(scene?.corrected_score ?? detail?.corrected_score ?? scene?.score ?? detail?.score ?? 0),
    model_adjustment: Number(scene?.model_adjustment ?? detail?.model_adjustment ?? 0)
  }
})
const selectedBestHourDetail = computed(() => bestHours.value?.scenes?.[selectedBestHourScene.value] || null)
const activeFeedbackLabels = computed(() => feedbackForm.value.kind === 'daily_review' ? DAILY_FEEDBACK_LABELS : FEEDBACK_LABELS)
const feedbackSummaryList = computed(() => Object.entries(feedbackSummary.value || {}).sort((a, b) => Number(b[1]) - Number(a[1])))
const feedbackReport = computed(() => {
  if (feedbackProfile.value?.notes?.length) return feedbackProfile.value.notes.join(' ')
  if (!feedbackRows.value.length) return '当前还没有反馈记录，系统会在你提交评价后逐步形成个性化画像。'
  return `当前已累计 ${feedbackRows.value.length} 条反馈记录，可用于个性化分析。`
})
const feedbackEffectText = computed(() => {
  const delta = Number(feedbackAnalytics.value?.improvement?.deltaPositiveRate || 0)
  if (!feedbackAnalytics.value?.summary?.totalFeedback) return '当前暂无足够反馈样本来评估模型效果。'
  return `近期正向反馈占比${delta >= 0 ? '提升' : '下降'} ${Math.abs(delta).toFixed(1)}%，对应模型版本 v${feedbackAnalytics.value?.summary?.currentModelVersion || 4}。`
})

function currentEmail() {
  return (user.value?.email || authForm.value.email || '').trim().toLowerCase()
}

function feedbackSyncFingerprint(row) {
  return [
    String(row?.created_at || ''),
    String(row?.scene_type || row?.sceneType || ''),
    String(row?.city || ''),
    String(row?.feedback_label || row?.label || ''),
    Number(row?.predicted_score ?? row?.score ?? 0).toFixed(2)
  ].join('|')
}

function buildFeedbackSyncPayload(row, email = currentEmail()) {
  return {
    email,
    username: row?.username || user.value?.username || authForm.value.username || '',
    feedback_kind: row?.feedback_kind || row?.kind || 'scene',
    scene_type: row?.scene_type || row?.sceneType || 'sport',
    city: row?.city || weatherData.value?.city || city.value || '未知城市',
    weather_date: row?.weather_date || formatDate(new Date()),
    predicted_score: Number(row?.predicted_score ?? row?.score ?? 0),
    feedback_label: row?.feedback_label || row?.label || '一般',
    feedback_score: row?.feedback_score == null ? (row?.score == null ? null : Number(row.score)) : Number(row.feedback_score),
    feedback_reason: row?.feedback_reason || row?.reason || row?.feedback_label || row?.label || '',
    feedback_text: row?.feedback_text || row?.text || '',
    model_version: Number(row?.model_version || weatherData.value?.scoring?.model_version || 4),
    preferences_snapshot: row?.preferences_snapshot || normalizeScoringPreferences(scoringPrefs.value),
    scene_snapshot: row?.scene_snapshot || null,
    weather_snapshot: row?.weather_snapshot || null,
    created_at: row?.created_at || formatDateTime(new Date())
  }
}

async function syncLocalFeedbackToApi(options = {}) {
  const { email = currentEmail() } = options
  if (!REMOTE_API.feedback || !email) return 0
  const localRows = getLocalFeedbackRows(email)
  if (!localRows.length) return 0

  const syncState = readJSON(KEY_FEEDBACK_SYNC, {})
  const syncedKeys = new Set(syncState[email] || [])
  let uploaded = 0

  for (const row of [...localRows].reverse()) {
    const fingerprint = feedbackSyncFingerprint(row)
    if (syncedKeys.has(fingerprint)) continue
    try {
      await apiRequest('/api/feedback/submit', 'POST', buildFeedbackSyncPayload(row, email))
      syncedKeys.add(fingerprint)
      uploaded += 1
    } catch {
      break
    }
  }

  syncState[email] = [...syncedKeys].slice(-240)
  writeJSON(KEY_FEEDBACK_SYNC, syncState)
  return uploaded
}

function showNotice(message, type = 'info') {
  notice.value = message
  noticeType.value = type
  setTimeout(() => {
    if (notice.value === message) notice.value = ''
  }, 2400)
}

function applyPersonalizationToLocalWeather(data) {
  if (!data) return data
  const profile = normalizeScoringPreferences(scoringPrefs.value)
  const base = (data.rawScenes?.length ? data.rawScenes : data.scenes || []).map((item) => ({ ...item }))
  const rainy = isRainyWeather(String(data.weather || ''))
  const snowy = isSnowyWeather(String(data.weather || ''))
  const hot = Number(data.temperature || 0) > profile.comfortTemp.max
  const cold = Number(data.temperature || 0) < profile.comfortTemp.min
  const windy = Number(data.windScale || 0) >= 5
  const humid = Number(data.humidity || 0) >= 78
  const scenes = base.map((item) => {
    let score = Number(item.score || 0) * (0.9 + Number(profile.sceneWeights[item.key] || 1) * 0.1)
    if (rainy && ['sport', 'carWash', 'fishing'].includes(item.key)) score -= 12 * Number(profile.sensitivity.rain || 1)
    if (snowy && ['sport', 'fishing'].includes(item.key)) score -= 10 * Number(profile.sensitivity.cold || 1)
    if (hot && ['sport', 'dressing', 'fishing'].includes(item.key)) score -= 8 * Number(profile.sensitivity.heat || 1)
    if (cold && ['sport', 'dressing', 'fishing'].includes(item.key)) score -= 8 * Number(profile.sensitivity.cold || 1)
    if (windy && ['sport', 'fishing'].includes(item.key)) score -= 9 * Number(profile.sensitivity.wind || 1)
    if (humid && item.key === 'dressing') score -= 6 * Number(profile.sensitivity.humidity || 1)
    return { ...item, score: Math.max(0, Math.min(100, Math.round(score))), desc: `${item.desc}，结果会结合用户偏好动态修正` }
  }).sort((a, b) => Number(b.score || 0) - Number(a.score || 0))
  const sum = Object.values(profile.sceneWeights).reduce((acc, val) => acc + Number(val || 0), 0)
  const scoreOf = (key) => Number(scenes.find((item) => item.key === key)?.score || 0)
  const composite = Math.round((scoreOf('sport') * Number(profile.sceneWeights.sport) + scoreOf('carWash') * Number(profile.sceneWeights.carWash) + scoreOf('dressing') * Number(profile.sceneWeights.dressing) + scoreOf('fishing') * Number(profile.sceneWeights.fishing)) / Math.max(sum, 1))
  return { ...data, rawScenes: base, scenes, scoring: { ...(data.scoring || {}), compositeScore: composite, grade: scoreGrade(composite), profile } }
}

function mockWeather(name) {
  const seed = name.split('').reduce((sum, ch) => sum + ch.charCodeAt(0), 0)
  const weather = LOCAL_WEATHER_POOL[seed % LOCAL_WEATHER_POOL.length]
  const temp = 8 + (seed % 23)
  const hourly = {
    times: Array.from({ length: 24 }, (_, i) => `${String(i).padStart(2, '0')}:00`),
    temps: Array.from({ length: 24 }, (_, i) => temp + Math.round(Math.sin(i / 3) * 4)),
    rains: Array.from({ length: 24 }, (_, i) => Math.max(0, Math.min(100, (seed + i * 9) % 78)))
  }
  const daily = Array.from({ length: 7 }, (_, i) => {
    const d = new Date(Date.now() + i * 86400000)
    return { date: `${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`, tempMax: temp + 2 + (i % 3), tempMin: temp - 2 - (i % 2), textDay: LOCAL_WEATHER_POOL[(seed + i) % LOCAL_WEATHER_POOL.length], pop: (seed + i * 11) % 80, sunrise: `06:${String(10 + i).padStart(2, '0')}`, sunset: `18:${String(12 + i).padStart(2, '0')}`, uvIndex: 2 + ((seed + i) % 8), moonPhase: LOCAL_MOON_POOL[i % LOCAL_MOON_POOL.length] }
  })
  const compare = { realtime: { label: '当前', temperature: temp, weather }, yesterday: { label: '昨日同期', temperature: temp - 2, weather: daily[0].textDay }, historical: { label: '历史同期', temperature: temp - 1, weather: daily[1].textDay }, deltaYesterday: 2, deltaHistorical: 1 }
  const alerts = []
  if (temp >= 35) alerts.push({ level: 'warning', title: '高温提醒', detail: `${name} 当前气温偏高，外出请注意防暑降温。` })
  if (daily[0].pop >= 60 || isRainyWeather(weather)) alerts.push({ level: 'watch', title: '降雨提醒', detail: `未来降水概率 ${daily[0].pop}% ，出行建议携带雨具。` })
  if (!alerts.length) alerts.push({ level: 'info', title: '天气提示', detail: `${name} 当前天气整体平稳，适合按计划安排出行。` })
  const rawScenes = baseScenes(temp, weather)
  return applyPersonalizationToLocalWeather({
    city: name,
    weather,
    temperature: temp,
    feelsLike: temp - 1,
    humidity: 40 + (seed % 45),
    windDir: '东北风',
    windSpeed: 8 + (seed % 10),
    windScale: 1 + (seed % 6),
    aqi: 32 + (seed % 70),
    category: seed % 2 === 0 ? '优' : '良',
    hourly,
    daily,
    compare,
    astro: { sunrise: daily[0].sunrise, sunset: daily[0].sunset, uvIndex: daily[0].uvIndex, moonPhase: daily[0].moonPhase },
    alerts,
    travelTimeline: buildTravelTimeline(hourly),
    rawScenes,
    scenes: rawScenes.map((item) => ({ ...item })),
    summaryText: `${name} 今日 ${weather}，气温 ${temp}℃，体感约 ${temp - 1}℃。`,
    dataSource: 'local_demo',
    dataSourceLabel: '本地演示数据',
    warehouse: { observedAt: formatDateTime(new Date()), storedAt: formatDateTime(new Date()), hourlyBaseTime: formatDateTime(new Date()), hourlyCount: 24, dailyBaseDate: formatDate(new Date()), dailyCount: 7 }
  })
}

function enrichPayload(payload, fallbackCity) {
  const fallback = mockWeather(payload.city || fallbackCity)
  const merged = {
    ...fallback,
    ...payload,
    daily: (payload.daily?.length ? payload.daily : fallback.daily).map((item, i) => ({ ...(fallback.daily[i] || fallback.daily[0]), ...item })),
    hourly: payload.hourly?.times?.length ? payload.hourly : fallback.hourly,
    compare: payload.compare || fallback.compare,
    astro: payload.astro || fallback.astro,
    alerts: payload.alerts?.length ? payload.alerts : fallback.alerts,
    travelTimeline: payload.travelTimeline?.length ? payload.travelTimeline : buildTravelTimeline(payload.hourly?.times?.length ? payload.hourly : fallback.hourly),
    rawScenes: payload.scenes?.length ? payload.scenes.map((item) => ({ ...item })) : fallback.rawScenes,
    scenes: payload.scenes?.length ? payload.scenes.map((item) => ({ ...item })) : fallback.scenes,
    summaryText: payload.summaryText || fallback.summaryText,
    dataSource: payload.dataSource || fallback.dataSource,
    dataSourceLabel: payload.dataSourceLabel || fallback.dataSourceLabel,
    warehouse: payload.warehouse || fallback.warehouse
  }
  return payload.scoring?.profile ? merged : applyPersonalizationToLocalWeather(merged)
}

function previewCurrentWeather() {
  if (!weatherData.value) return
  weatherData.value = applyPersonalizationToLocalWeather({ ...weatherData.value })
  selectedSceneKey.value = weatherData.value.scenes?.[0]?.key || 'sport'
  feedbackForm.value.sceneType = selectedSceneKey.value
  scoreExplain.value = buildLocalScoreExplain(selectedSceneKey.value, weatherData.value)
  bestHours.value = buildLocalBestHours(weatherData.value)
  nextTick(() => {
    if (currentTab.value === 'dashboard') drawDashboardCharts()
    if (currentTab.value === 'scene') {
      drawSceneChart()
      drawScoreExplainChart()
      drawBestHoursChart()
    }
  })
}

function pushLog(row, createdAt = null) {
  localLogs.value.unshift({ city: row.city, weather: row.weather, temperature: Number(row.temperature || 0), humidity: Number(row.humidity || 0), wind_scale: Number(row.windScale || row.wind_scale || 0), user_email: currentEmail(), created_at: createdAt || formatDateTime(new Date()) })
  localLogs.value = localLogs.value.slice(0, 600)
  writeJSON(KEY_LOGS, localLogs.value)
}

function seedLogs() {
  if (localLogs.value.length) return
  localLogs.value = Array.from({ length: 18 }, (_, i) => {
    const w = mockWeather(quickCities[i % quickCities.length])
    return { city: w.city, weather: w.weather, temperature: w.temperature + (i % 3) - 1, humidity: w.humidity, wind_scale: w.windScale, user_email: '', created_at: formatDateTime(new Date(Date.now() - i * 43200000)) }
  })
  writeJSON(KEY_LOGS, localLogs.value)
}

function saveSubscriptions() {
  const all = readJSON(KEY_SUBSCRIPTIONS, {})
  all[currentEmail() || '__guest__'] = subscriptions.value
  writeJSON(KEY_SUBSCRIPTIONS, all)
}

function applyPreset(key) {
  const preset = presets.find((item) => item.key === key)
  if (!preset) return
  activePreset.value = key
  if (preset.prefs) scoringPrefs.value = normalizeScoringPreferences(preset.prefs)
  previewCurrentWeather()
}

async function loadScoringPreferences() {
  const email = currentEmail()
  if (!email) {
    scoringPrefs.value = defaultScoringPreferences()
    return
  }
  if (!REMOTE_API.scoring) {
    scoringPrefs.value = normalizeScoringPreferences(readJSON(KEY_SCORING_PREFS, {})[email] || defaultScoringPreferences())
    return
  }
  loadingScorePrefs.value = true
  try {
    const payload = await apiRequest(`/api/scoring/preferences?email=${encodeURIComponent(email)}`)
    scoringPrefs.value = normalizeScoringPreferences(payload.preferences)
    const all = readJSON(KEY_SCORING_PREFS, {})
    all[email] = scoringPrefs.value
    writeJSON(KEY_SCORING_PREFS, all)
  } catch {
    scoringPrefs.value = normalizeScoringPreferences(readJSON(KEY_SCORING_PREFS, {})[email] || defaultScoringPreferences())
  } finally {
    loadingScorePrefs.value = false
  }
}

async function saveScoringPreferences() {
  const email = currentEmail()
  savingScorePrefs.value = true
  const normalized = normalizeScoringPreferences(scoringPrefs.value)
  if (!REMOTE_API.scoring) {
    const all = readJSON(KEY_SCORING_PREFS, {})
    all[email || '__guest__'] = normalized
    writeJSON(KEY_SCORING_PREFS, all)
    scoringPrefs.value = normalized
    savingScorePrefs.value = false
    showNotice(email ? '评分偏好已保存到本地' : '当前为游客模式，偏好已保存到本地', 'info')
    await fetchWeather()
    return
  }
  try {
    if (!email) throw new Error('guest')
    const payload = await apiRequest('/api/scoring/preferences', 'PUT', { email, preferences: normalized })
    scoringPrefs.value = normalizeScoringPreferences(payload.preferences)
    showNotice('评分偏好已同步保存', 'success')
  } catch {
    const all = readJSON(KEY_SCORING_PREFS, {})
    all[email || '__guest__'] = normalized
    writeJSON(KEY_SCORING_PREFS, all)
    scoringPrefs.value = normalized
    showNotice(email ? '在线保存失败，已切换为本地保存' : '当前为游客模式，偏好已保存到本地', 'info')
  } finally {
    savingScorePrefs.value = false
  }
  await fetchWeather()
}

function saveCityProfile() {
  const target = (profileCity.value.trim() || weatherData.value?.city || city.value.trim()).trim()
  if (!target) return showNotice('请先填写要保存的城市名称', 'error')
  const all = readJSON(KEY_CITY_PROFILES, {})
  const owner = currentEmail() || '__guest__'
  all[owner] = { ...(all[owner] || {}), [target]: normalizeScoringPreferences(scoringPrefs.value) }
  writeJSON(KEY_CITY_PROFILES, all)
  profileCity.value = target
  showNotice(`已为 ${target} 保存当前偏好配置`, 'success')
}

function applyCityProfile(cityName) {
  const prefs = readJSON(KEY_CITY_PROFILES, {})[currentEmail() || '__guest__']?.[cityName]
  if (!prefs) return showNotice('未找到该城市的偏好配置', 'error')
  scoringPrefs.value = normalizeScoringPreferences(prefs)
  activePreset.value = 'custom'
  previewCurrentWeather()
  showNotice(`已应用 ${cityName} 的偏好配置`, 'success')
}

function removeCityProfile(cityName) {
  const owner = currentEmail() || '__guest__'
  const all = readJSON(KEY_CITY_PROFILES, {})
  if (!all[owner]?.[cityName]) return
  const next = { ...(all[owner] || {}) }
  delete next[cityName]
  all[owner] = next
  writeJSON(KEY_CITY_PROFILES, all)
  showNotice(`已删除 ${cityName} 的偏好配置`, 'info')
}

async function fetchScoreExplain(options = {}) {
  const { silent = false, redraw = true, sceneKey = selectedSceneKey.value } = options
  if (!weatherData.value) {
    scoreExplain.value = null
    return
  }
  loadingScoreExplain.value = true
  if (!REMOTE_API.scoring) {
    scoreExplain.value = weatherData.value?.scoring?.scene_details?.[sceneKey] || buildLocalScoreExplain(sceneKey)
    loadingScoreExplain.value = false
    if (!silent) showNotice('评分解释已切换到本地演示数据', 'info')
    if (redraw) {
      await nextTick()
      if (currentTab.value === 'scene') drawScoreExplainChart()
    }
    return
  }
  try {
    const params = new URLSearchParams({ location: weatherData.value.city || city.value || '北京', scene: sceneKey || 'sport' })
    const email = currentEmail()
    if (email) params.append('user_email', email)
    const payload = await apiRequest(`/api/score/explain?${params.toString()}`)
    scoreExplain.value = payload.scene || null
  } catch {
    scoreExplain.value = weatherData.value?.scoring?.scene_details?.[sceneKey] || buildLocalScoreExplain(sceneKey)
    if (!silent) showNotice('评分解释已切换到本地演示数据', 'info')
  } finally {
    loadingScoreExplain.value = false
    if (redraw) {
      await nextTick()
      if (currentTab.value === 'scene') drawScoreExplainChart()
    }
  }
}

async function fetchBestHours(options = {}) {
  const { silent = false, redraw = true } = options
  if (!weatherData.value) {
    bestHours.value = null
    return
  }
  loadingBestHours.value = true
  if (!REMOTE_API.scoring) {
    bestHours.value = weatherData.value?.bestHours || buildLocalBestHours(weatherData.value)
    loadingBestHours.value = false
    if (!silent) showNotice('最佳时间段推荐已切换到本地演示数据', 'info')
    if (redraw) {
      await nextTick()
      if (currentTab.value === 'scene') drawBestHoursChart()
    }
    return
  }
  try {
    const params = new URLSearchParams({ location: weatherData.value.city || city.value || '北京' })
    const email = currentEmail()
    if (email) params.append('user_email', email)
    const payload = await apiRequest(`/api/score/best-hours?${params.toString()}`)
    bestHours.value = payload.bestHours || null
  } catch {
    bestHours.value = weatherData.value?.bestHours || buildLocalBestHours(weatherData.value)
    if (!silent) showNotice('最佳时间段推荐已切换到本地演示数据', 'info')
  } finally {
    loadingBestHours.value = false
    if (!bestHours.value) bestHours.value = buildLocalBestHours(weatherData.value)
    if (redraw) {
      await nextTick()
      if (currentTab.value === 'scene') drawBestHoursChart()
    }
  }
}

async function loadFeedbackHistory(options = {}) {
  const { silent = true } = options
  const email = currentEmail()
  if (!email) {
    feedbackRows.value = []
    feedbackSummary.value = {}
    feedbackProfile.value = null
    return
  }
  if (!REMOTE_API.feedback) {
    feedbackRows.value = getLocalFeedbackRows(email)
    feedbackSummary.value = summarizeFeedbackRows(feedbackRows.value)
    feedbackProfile.value = buildLocalFeedbackProfile(feedbackRows.value)
    if (!silent) showNotice('反馈记录已切换到本地模式', 'info')
    return
  }
  loadingFeedbackHistory.value = true
  try {
    await syncLocalFeedbackToApi({ email })
    const payload = await apiRequest(`/api/feedback/history?email=${encodeURIComponent(email)}&limit=80`)
    feedbackRows.value = payload.rows || []
    feedbackSummary.value = payload.summary || {}
    feedbackProfile.value = payload.profile || null
  } catch {
    feedbackRows.value = getLocalFeedbackRows(email)
    feedbackSummary.value = summarizeFeedbackRows(feedbackRows.value)
    feedbackProfile.value = buildLocalFeedbackProfile(feedbackRows.value)
    if (!silent) showNotice('反馈记录已切换到本地模式', 'info')
  } finally {
    loadingFeedbackHistory.value = false
  }
}

async function fetchFeedbackAnalytics(options = {}) {
  const { silent = true, redraw = true } = options
  const email = currentEmail()
  if (!email) {
    feedbackAnalytics.value = buildLocalFeedbackAnalytics([])
    return
  }
  if (!REMOTE_API.feedback) {
    feedbackAnalytics.value = buildLocalFeedbackAnalytics(getLocalFeedbackRows(email), Math.max(30, Number(insightsDays.value || 90)))
    if (!silent) showNotice('反馈统计已切换到本地分析模式', 'info')
    if (redraw) {
      await nextTick()
      if (currentTab.value === 'user') drawFeedbackAnalyticsCharts()
    }
    return
  }
  loadingFeedbackAnalytics.value = true
  try {
    await syncLocalFeedbackToApi({ email })
    const payload = await apiRequest(`/api/feedback/analytics?email=${encodeURIComponent(email)}&days=${Math.max(30, Number(insightsDays.value || 90))}`)
    feedbackAnalytics.value = payload
  } catch {
    feedbackAnalytics.value = buildLocalFeedbackAnalytics(getLocalFeedbackRows(email), Math.max(30, Number(insightsDays.value || 90)))
    if (!silent) showNotice('反馈统计已切换到本地分析模式', 'info')
  } finally {
    loadingFeedbackAnalytics.value = false
    if (redraw) {
      await nextTick()
      if (currentTab.value === 'user') drawFeedbackAnalyticsCharts()
    }
  }
}

async function submitFeedback() {
  const email = currentEmail()
  if (!email) return showNotice('请先登录后再提交评分反馈', 'error')
  const detail = selectedScoreExplain.value || buildLocalScoreExplain(feedbackForm.value.sceneType)
  const dailyReview = feedbackForm.value.kind === 'daily_review'
  const sceneSnapshot = dailyReview
    ? {
        compositeScore: Number(weatherData.value?.scoring?.corrected_score || weatherData.value?.scoring?.compositeScore || 0),
        scenes: (weatherData.value?.scenes || []).map((item) => ({ key: item.key, name: item.name, score: Number(item.score || 0) }))
      }
    : (detail ? { key: detail.key, name: detail.name, score: detail.score, summary: detail.summary } : null)
  const payload = {
    email,
    username: user.value?.username || authForm.value.username || '',
    feedback_kind: feedbackForm.value.kind,
    scene_type: dailyReview ? 'daily_overall' : feedbackForm.value.sceneType,
    city: weatherData.value?.city || city.value || '未知城市',
    weather_date: formatDate(new Date()),
    predicted_score: dailyReview
      ? Number(weatherData.value?.scoring?.corrected_score || weatherData.value?.scoring?.compositeScore || 0)
      : Number(detail?.score || selectedScene.value?.score || 0),
    feedback_label: feedbackForm.value.label,
    feedback_score: Number(feedbackForm.value.score || 0),
    feedback_reason: feedbackForm.value.reason,
    feedback_text: feedbackForm.value.text.trim(),
    model_version: Number(weatherData.value?.scoring?.model_version || 4),
    preferences_snapshot: normalizeScoringPreferences(scoringPrefs.value),
    scene_snapshot: sceneSnapshot,
    weather_snapshot: {
      city: weatherData.value?.city || city.value || '未知城市',
      weather: weatherData.value?.weather || '',
      temperature: Number(weatherData.value?.temperature || 0),
      humidity: Number(weatherData.value?.humidity || 0),
      windScale: Number(weatherData.value?.windScale || 0),
      aqi: Number(weatherData.value?.aqi || 0),
      precipitation_prob: Number(weatherData.value?.daily?.[0]?.pop || 0)
    }
  }

  submittingFeedback.value = true
  if (!REMOTE_API.feedback) {
    saveLocalFeedbackRow(email, {
      ...payload,
      created_at: formatDateTime(new Date()),
      predicted_score: payload.predicted_score,
      scene_type: payload.scene_type
    })
    showNotice('反馈已保存到本地，系统会继续用于个性化学习', 'success')
    submittingFeedback.value = false
    feedbackForm.value.text = ''
    feedbackForm.value.score = 3
    await loadFeedbackHistory()
    await fetchFeedbackAnalytics({ silent: true, redraw: currentTab.value === 'user' })
    await fetchPersonalizedMetrics({ silent: true })
    await fetchRuntimeStatus({ silent: true })
    if (dataMode.value === 'api') {
      await fetchWeather()
    } else {
      scoreExplain.value = buildLocalScoreExplain(selectedSceneKey.value, weatherData.value)
      bestHours.value = buildLocalBestHours(weatherData.value)
      await nextTick()
      if (currentTab.value === 'scene') {
        drawScoreExplainChart()
        drawBestHoursChart()
      }
    }
    return
  }
  try {
    await apiRequest('/api/feedback/submit', 'POST', payload)
    showNotice('反馈提交成功，系统将用于后续个性化学习', 'success')
  } catch {
    saveLocalFeedbackRow(email, {
      ...payload,
      created_at: formatDateTime(new Date()),
      predicted_score: payload.predicted_score,
      scene_type: payload.scene_type
    })
    showNotice('在线提交失败，已转为本地记录反馈', 'info')
  } finally {
    submittingFeedback.value = false
    feedbackForm.value.text = ''
    feedbackForm.value.score = 3
    await loadFeedbackHistory()
    await fetchFeedbackAnalytics({ silent: true, redraw: currentTab.value === 'user' })
    await fetchPersonalizedMetrics({ silent: true })
    await fetchRuntimeStatus({ silent: true })
    if (dataMode.value === 'api') {
      await fetchWeather()
    } else {
      scoreExplain.value = buildLocalScoreExplain(selectedSceneKey.value, weatherData.value)
      bestHours.value = buildLocalBestHours(weatherData.value)
      await nextTick()
      if (currentTab.value === 'scene') {
        drawScoreExplainChart()
        drawBestHoursChart()
      }
    }
  }
}

async function fetchForecastEval(options = {}) {
  const { silent = true, redraw = true } = options
  loadingForecastEval.value = true
  try {
    const params = new URLSearchParams({ days: String(insightsDays.value) })
    const email = currentEmail()
    if (email) params.append('email', email)
    forecastEval.value = await apiRequest(`/api/forecast/eval?${params.toString()}`)
  } catch {
    forecastEval.value = buildLocalForecastEval(Number(insightsDays.value))
    if (!silent) showNotice('预报评估接口不可用，已切换为本地演示结果', 'info')
  } finally {
    loadingForecastEval.value = false
    if (redraw) {
      await nextTick()
      if (currentTab.value === 'insights') drawForecastEvalCharts()
    }
  }
}

async function fetchForecastCorrection(options = {}) {
  const { silent = true } = options
  loadingForecastCorrection.value = true
  try {
    const params = new URLSearchParams({ city: weatherData.value?.city || city.value || '北京' })
    const email = currentEmail()
    if (email) params.append('user_email', email)
    forecastCorrection.value = await apiRequest(`/api/forecast/corrected?${params.toString()}`)
  } catch {
    forecastCorrection.value = buildLocalForecastCorrection(weatherData.value)
    if (!silent) showNotice('预报校正接口不可用，已切换为本地演示结果', 'info')
  } finally {
    loadingForecastCorrection.value = false
  }
}

async function trainForecastCorrectionModel() {
  trainingForecastModel.value = true
  try {
    await apiRequest('/api/model/forecast/train', 'POST')
    showNotice('预报校正模型训练任务已触发', 'success')
  } catch {
    showNotice('当前环境未开放在线训练，已保留现有演示结果', 'info')
  } finally {
    trainingForecastModel.value = false
    await fetchForecastCorrection({ silent: true })
    await fetchRuntimeStatus({ silent: true })
  }
}

async function refreshAlertIntelligence(options = {}) {
  const { silent = true, forceRefresh = false } = options
  loadingAlertIntel.value = true
  try {
    if (forceRefresh) {
      await apiRequest('/api/crawl/alerts/refresh', 'POST')
    }
    const [alertPayload, statPayload] = await Promise.all([
      apiRequest('/api/crawl/alerts?limit=12'),
      apiRequest('/api/crawl/alerts/stats?days=7')
    ])
    alertIntelRows.value = alertPayload.rows || []
    alertIntelStats.value = statPayload
  } catch {
    const local = buildLocalAlertIntelligence()
    alertIntelRows.value = local.rows
    alertIntelStats.value = local.stats
    if (!silent) showNotice('预警情报已切换到本地演示数据', 'info')
  } finally {
    loadingAlertIntel.value = false
  }
}

async function fetchPersonalizedMetrics(options = {}) {
  const { silent = true } = options
  const email = currentEmail()
  if (!email) {
    personalizedMetrics.value = buildLocalPersonalizedMetrics()
    return
  }
  loadingPersonalizedMetrics.value = true
  try {
    const localFeedbackCount = getLocalFeedbackRows(email).length
    if (REMOTE_API.feedback && localFeedbackCount) await syncLocalFeedbackToApi({ email })
    let payload = await apiRequest(`/api/model/personalized/metrics?email=${encodeURIComponent(email)}`)
    if (!payload?.available && Number(payload?.sampleCount || 0) === 0 && localFeedbackCount >= 5) {
      const synced = await syncLocalFeedbackToApi({ email })
      if (synced) payload = await apiRequest(`/api/model/personalized/metrics?email=${encodeURIComponent(email)}`)
    }
    personalizedMetrics.value = payload
  } catch {
    personalizedMetrics.value = buildLocalPersonalizedMetrics()
    if (!silent) showNotice('个性化模型接口不可用，已切换到本地演示结果', 'info')
  } finally {
    loadingPersonalizedMetrics.value = false
  }
}

async function trainPersonalizedModel() {
  const email = currentEmail()
  if (!email) return showNotice('请先登录后再训练个性化模型', 'error')
  trainingPersonalizedModel.value = true
  try {
    await apiRequest(`/api/model/personalized/train?email=${encodeURIComponent(email)}`, 'POST')
    showNotice('个性化模型训练任务已触发', 'success')
  } catch {
    showNotice('当前环境未开放在线训练，已保留现有个性化结果', 'info')
  } finally {
    trainingPersonalizedModel.value = false
    await fetchPersonalizedMetrics({ silent: true })
    await fetchRuntimeStatus({ silent: true })
    if (dataMode.value === 'api') await fetchWeather()
  }
}

async function fetchAnomalyData(options = {}) {
  const { silent = true } = options
  loadingAnomaly.value = true
  try {
    const targetCity = weatherData.value?.city || insightCompareCityA.value || city.value || '北京'
    anomalyData.value = await apiRequest(`/api/anomaly/weather?city=${encodeURIComponent(targetCity)}&days=${Math.max(30, Number(insightsDays.value || 30))}`)
  } catch {
    anomalyData.value = buildLocalAnomalyData(Math.max(30, Number(insightsDays.value || 30)), weatherData.value?.city || city.value)
    if (!silent) showNotice('异常检测接口不可用，已切换到本地演示结果', 'info')
  } finally {
    loadingAnomaly.value = false
  }
}

async function fetchRuntimeStatus(options = {}) {
  const { silent = true } = options
  loadingRuntimeStatus.value = true
  try {
    const [jobs, models] = await Promise.all([apiRequest('/api/jobs/status'), apiRequest('/api/models/status')])
    jobsStatus.value = jobs
    modelsStatus.value = models
  } catch {
    const local = buildLocalModelCenter()
    jobsStatus.value = local.jobs
    modelsStatus.value = local.models
    if (!silent) showNotice('运行状态接口不可用，已切换到本地模型中心数据', 'info')
  } finally {
    loadingRuntimeStatus.value = false
  }
}

async function fetchCollectorStatus(options = {}) {
  const { silent = true, cityName = weatherData.value?.city || city.value.trim() || '北京' } = options
  loadingCollectorStatus.value = true
  if (!REMOTE_API.collector) {
    collectorStatus.value = buildLocalCollectorStatus(cityName)
    loadingCollectorStatus.value = false
    if (!silent) showNotice('采集状态接口不可用，已切换到本地演示状态', 'info')
    return
  }
  try {
    const payload = await apiRequest(`/api/collector/weather/status?city=${encodeURIComponent(cityName)}`)
    collectorStatus.value = payload.status
  } catch {
    collectorStatus.value = buildLocalCollectorStatus(cityName)
    if (!silent) showNotice('采集状态接口不可用，已切换到本地演示状态', 'info')
  } finally {
    loadingCollectorStatus.value = false
  }
}

async function fetchCollectorOverview(options = {}) {
  const { silent = true } = options
  loadingCollectorOverview.value = true
  if (!REMOTE_API.collector) {
    collectorOverview.value = buildLocalCollectorOverview()
    loadingCollectorOverview.value = false
    if (!silent) showNotice('采集总览已切换到本地演示数据', 'info')
    return
  }
  try {
    collectorOverview.value = await apiRequest('/api/collector/weather/overview')
  } catch {
    collectorOverview.value = buildLocalCollectorOverview()
    if (!silent) showNotice('采集总览已切换到本地演示数据', 'info')
  } finally {
    loadingCollectorOverview.value = false
  }
}

async function refreshCollectedWeather(scope = 'single') {
  const targetCity = weatherData.value?.city || city.value.trim() || '北京'
  refreshingCollector.value = true
  if (!REMOTE_API.collector) {
    collectorStatus.value = buildLocalCollectorStatus(targetCity)
    collectorOverview.value = buildLocalCollectorOverview()
    refreshingCollector.value = false
    if (scope === 'major') {
      showNotice('主要城市天气采集仓已刷新', 'success')
      await nextTick()
      if (currentTab.value === 'dashboard') drawDashboardCharts()
      if (currentTab.value === 'map') await drawMapChart()
    } else {
      showNotice(`${targetCity} 的采集快照已更新`, 'success')
      await fetchWeather()
    }
    return
  }
  try {
    const body = scope === 'major'
      ? { scope: 'major', user_email: currentEmail() || '' }
      : { city: targetCity, user_email: currentEmail() || '' }
    await apiRequest('/api/collector/weather/refresh', 'POST', body)
    await fetchCollectorStatus({ silent: true, cityName: targetCity })
    await fetchCollectorOverview({ silent: true })
    await fetchRuntimeStatus({ silent: true })
    if (scope === 'major') {
      showNotice('主要城市天气采集仓已刷新', 'success')
      await nextTick()
      if (currentTab.value === 'dashboard') drawDashboardCharts()
      if (currentTab.value === 'map') await drawMapChart()
    } else {
      showNotice(`${targetCity} 的采集快照已更新`, 'success')
      await fetchWeather()
    }
  } catch {
    collectorStatus.value = buildLocalCollectorStatus(targetCity)
    collectorOverview.value = buildLocalCollectorOverview()
    showNotice('采集刷新失败，已保留当前展示数据', 'info')
  } finally {
    refreshingCollector.value = false
  }
}

async function fetchHistoryLibraryOverview(options = {}) {
  const { silent = true } = options
  loadingHistoryLibrary.value = true
  if (!REMOTE_API.history) {
    historyLibraryOverview.value = buildLocalHistoryLibraryOverview(Math.max(30, Number(insightsDays.value || 30)))
    loadingHistoryLibrary.value = false
    if (!silent) showNotice('历史天气库总览接口不可用，已切换到本地演示结果', 'info')
    return
  }
  try {
    const params = new URLSearchParams({ days: String(Math.max(30, Number(insightsDays.value || 30))) })
    const targetCity = city.value.trim()
    if (targetCity) params.append('city', targetCity)
    historyLibraryOverview.value = await apiRequest(`/api/history/library/overview?${params.toString()}`)
  } catch {
    historyLibraryOverview.value = buildLocalHistoryLibraryOverview(Math.max(30, Number(insightsDays.value || 30)))
    if (!silent) showNotice('历史天气库总览接口不可用，已切换到本地演示结果', 'info')
  } finally {
    loadingHistoryLibrary.value = false
  }
}

async function fetchHistoryLibrary(options = {}) {
  const { silent = true } = options
  await fetchHistoryLibraryOverview({ silent })
  await fetchHistoryCityAnalysis({ silent })
}

async function fetchHistoryCityAnalysis(options = {}) {
  const { silent = true } = options
  loadingHistoryLibrary.value = true
  if (!REMOTE_API.history) {
    historyCityAnalysis.value = buildLocalHistoryCityAnalysis(city.value.trim() || weatherData.value?.city || '北京', Math.max(30, Number(insightsDays.value || 30)))
    loadingHistoryLibrary.value = false
    if (!silent) showNotice('历史城市分析已切换到本地演示数据', 'info')
    return
  }
  try {
    const targetCity = city.value.trim() || weatherData.value?.city || '北京'
    historyCityAnalysis.value = await apiRequest(`/api/history/city_analysis?city=${encodeURIComponent(targetCity)}&days=${Math.max(30, Number(insightsDays.value || 30))}`)
  } catch {
    historyCityAnalysis.value = buildLocalHistoryCityAnalysis(city.value.trim() || weatherData.value?.city || '北京', Math.max(30, Number(insightsDays.value || 30)))
    if (!silent) showNotice('历史城市分析已切换到本地演示数据', 'info')
  } finally {
    loadingHistoryLibrary.value = false
  }
}

async function syncHistoryLibrary() {
  syncingHistoryLibrary.value = true
  if (!REMOTE_API.history) {
    historyLibraryOverview.value = buildLocalHistoryLibraryOverview(Math.max(30, Number(insightsDays.value || 30)))
    historyCityAnalysis.value = buildLocalHistoryCityAnalysis(city.value.trim() || weatherData.value?.city || '北京', Math.max(30, Number(insightsDays.value || 30)))
    syncingHistoryLibrary.value = false
    showNotice('历史天气库已切换到本地演示模式', 'info')
    return
  }
  try {
    const body = {
      city: city.value.trim() || weatherData.value?.city || '',
      days: Math.max(180, Number(insightsDays.value || 30))
    }
    const payload = await apiRequest('/api/history/library/sync', 'POST', body)
    historyLibraryOverview.value = payload.overview || null
    historyCityAnalysis.value = payload.cityAnalysis || null
    if (!historyCityAnalysis.value) await fetchHistoryCityAnalysis({ silent: true })
    showNotice('历史天气库已完成同步', 'success')
  } catch {
    historyLibraryOverview.value = buildLocalHistoryLibraryOverview(Math.max(30, Number(insightsDays.value || 30)))
    historyCityAnalysis.value = buildLocalHistoryCityAnalysis(city.value.trim() || weatherData.value?.city || '北京', Math.max(30, Number(insightsDays.value || 30)))
    showNotice('在线同步失败，已切换到本地演示历史库', 'info')
  } finally {
    syncingHistoryLibrary.value = false
  }
}

async function apiRequest(path, method = 'GET', body = null) {
  const options = { method, headers: {} }
  if (body) {
    options.headers['Content-Type'] = 'application/json'
    options.body = JSON.stringify(body)
  }
  const res = await fetch(`${API_BASE}${path}`, options)
  const text = await res.text()
  const payload = text ? JSON.parse(text) : { code: res.ok ? 200 : res.status }
  if (!res.ok || (typeof payload.code === 'number' && payload.code >= 400)) throw new Error(payload.msg || `请求失败(${res.status})`)
  return payload
}

function drawChart(id, option) {
  if (!window.echarts) return
  const dom = document.getElementById(id)
  if (!dom) return
  const old = window.echarts.getInstanceByDom(dom)
  if (old) old.dispose()
  window.echarts.init(dom).setOption(option)
}

function resizeCharts() {
  if (!window.echarts) return
  ;['temp24hChart', 'rain24hChart', 'comfortGauge', 'collectorWeatherPie', 'collectorWindHumidityChart', 'forecastTempChart', 'forecastRainChart', 'sceneRadar', 'scoreExplainChart', 'bestHoursChart', 'insightWeatherPie', 'insightCityBar', 'insightHourHeat', 'insightCompareTemp', 'insightCompareGap', 'forecastEvalHorizonChart', 'forecastEvalCityChart', 'feedbackStatsChart', 'feedbackEffectChart', 'historyTrendChart', 'weatherMap'].forEach((id) => {
    const dom = document.getElementById(id)
    if (!dom) return
    const chart = window.echarts.getInstanceByDom(dom)
    if (chart) chart.resize()
  })
}

function drawDashboardCharts() {
  if (!weatherData.value?.hourly) return
  const h = weatherData.value.hourly
  drawChart('temp24hChart', { tooltip: { trigger: 'axis' }, grid: { top: 28, right: 16, bottom: 24, left: 36 }, xAxis: { type: 'category', data: h.times }, yAxis: { type: 'value', splitLine: { lineStyle: { color: 'rgba(50,90,130,.12)' } } }, series: [{ type: 'line', data: h.temps, smooth: true, symbol: 'none', lineStyle: { color: '#2684ff', width: 3 }, areaStyle: { color: 'rgba(38,132,255,.15)' } }] })
  drawChart('rain24hChart', { tooltip: { trigger: 'axis' }, grid: { top: 28, right: 16, bottom: 24, left: 36 }, xAxis: { type: 'category', data: h.times }, yAxis: { type: 'value', min: 0, max: 100, splitLine: { lineStyle: { color: 'rgba(50,90,130,.12)' } } }, series: [{ type: 'bar', data: h.rains, itemStyle: { color: '#1f9d72', borderRadius: [6, 6, 0, 0] } }] })
  drawChart('comfortGauge', {
    series: [{
      type: 'gauge',
      startAngle: 210,
      endAngle: -30,
      min: 0,
      max: 100,
      pointer: { show: false },
      axisTick: { show: false },
      splitLine: { show: false },
      axisLabel: { show: false },
      progress: { show: true, width: 18, roundCap: true, itemStyle: { color: '#ef7d2d' } },
      axisLine: { lineStyle: { width: 18, color: [[1, '#edf3fb']] } },
      title: { offsetCenter: [0, '42%'], fontSize: 12, color: '#5b7690' },
      detail: { formatter: (v) => `${Math.round(v)} 分`, fontSize: 26, color: '#1d3852', offsetCenter: [0, '10%'] },
      data: [{ value: weatherData.value.scoring?.compositeScore || 0, name: '综合评分' }]
    }]
  })
  const collector = activeCollectorOverview.value
  if (collector) {
    const tags = collector.weatherTags || {}
    drawChart('collectorWeatherPie', {
      series: [{
        type: 'pie',
        radius: ['46%', '72%'],
        data: [
          { name: '晴', value: tags.sunny || 0 },
          { name: '阴/云', value: tags.cloudy || 0 },
          { name: '雨', value: tags.rainy || 0 },
          { name: '雪', value: tags.snowy || 0 },
          { name: '其他', value: tags.other || 0 }
        ]
      }]
    })
  }
}

function drawForecastCharts() {
  if (!weatherData.value?.daily?.length) return
  const d = weatherData.value.daily
  const labels = d.map((item, i) => (i === 0 ? '今天' : item.date))
  drawChart('forecastTempChart', { tooltip: { trigger: 'axis' }, legend: { data: ['最高温', '最低温'], top: 0 }, grid: { top: 42, right: 16, bottom: 24, left: 36 }, xAxis: { type: 'category', data: labels }, yAxis: { type: 'value', splitLine: { lineStyle: { color: 'rgba(50,90,130,.12)' } } }, series: [{ type: 'line', name: '最高温', data: d.map((item) => item.tempMax), smooth: true, lineStyle: { color: '#ef7d2d', width: 3 } }, { type: 'line', name: '最低温', data: d.map((item) => item.tempMin), smooth: true, lineStyle: { color: '#2684ff', width: 3 } }] })
  drawChart('forecastRainChart', { tooltip: { trigger: 'axis' }, grid: { top: 28, right: 16, bottom: 24, left: 36 }, xAxis: { type: 'category', data: labels }, yAxis: { type: 'value', min: 0, max: 100, splitLine: { lineStyle: { color: 'rgba(50,90,130,.12)' } } }, series: [{ type: 'bar', data: d.map((item) => item.pop), itemStyle: { color: '#44b8ff', borderRadius: [6, 6, 0, 0] } }] })
}

function drawSceneChart() {
  if (!weatherData.value?.scenes?.length) return
  drawChart('sceneRadar', { radar: { indicator: weatherData.value.scenes.map((item) => ({ name: item.name, max: 100 })) }, series: [{ type: 'radar', data: [{ value: weatherData.value.scenes.map((item) => item.score), areaStyle: { color: 'rgba(38,132,255,.18)' }, lineStyle: { color: '#2684ff', width: 2 } }] }] })
}

function drawScoreExplainChart() {
  const detail = selectedScoreExplain.value
  if (!detail?.factor_contributions?.length) return
  const items = [...detail.factor_contributions].sort((a, b) => Number(a.contribution || 0) - Number(b.contribution || 0))
  drawChart('scoreExplainChart', {
    tooltip: { trigger: 'axis', axisPointer: { type: 'shadow' } },
    grid: { top: 24, right: 16, bottom: 24, left: 80 },
    xAxis: { type: 'value', splitLine: { lineStyle: { color: 'rgba(50,90,130,.12)' } } },
    yAxis: { type: 'category', data: items.map((item) => item.label) },
    series: [{
      type: 'bar',
      data: items.map((item) => ({ value: Number(item.contribution || 0), itemStyle: { color: Number(item.contribution || 0) >= 0 ? '#22c55e' : '#ef7d2d', borderRadius: 8 } })),
      label: { show: true, position: 'right', formatter: ({ value }) => `${Number(value || 0) > 0 ? '+' : ''}${Number(value || 0).toFixed(1)}` }
    }]
  })
}

function drawBestHoursChart() {
  const detail = selectedBestHourDetail.value
  if (!detail?.hourly_scores?.length) return
  const scores = detail.hourly_scores
  const markAreas = []
  if (detail.best_window?.hours?.length) {
    markAreas.push([
      { xAxis: detail.best_window.hours[0], itemStyle: { color: 'rgba(34,197,94,.12)' }, label: { show: true, formatter: '推荐时段' } },
      { xAxis: detail.best_window.hours[detail.best_window.hours.length - 1] }
    ])
  }
  if (detail.avoid_window?.hours?.length) {
    markAreas.push([
      { xAxis: detail.avoid_window.hours[0], itemStyle: { color: 'rgba(239,125,45,.12)' }, label: { show: true, formatter: '谨慎时段' } },
      { xAxis: detail.avoid_window.hours[detail.avoid_window.hours.length - 1] }
    ])
  }
  drawChart('bestHoursChart', {
    tooltip: { trigger: 'axis' },
    grid: { top: 32, right: 16, bottom: 24, left: 36 },
    xAxis: { type: 'category', data: scores.map((item) => item.time) },
    yAxis: { type: 'value', min: 0, max: 100, splitLine: { lineStyle: { color: 'rgba(50,90,130,.12)' } } },
    series: [{
      type: 'line',
      data: scores.map((item) => Number(item.score || 0)),
      smooth: true,
      symbol: 'none',
      lineStyle: { color: detail.color || '#2684ff', width: 3 },
      areaStyle: { color: 'rgba(38,132,255,.12)' },
      markArea: markAreas.length ? { silent: true, data: markAreas } : undefined
    }]
  })
}

function drawHistoryChart() {
  if (!historyTrend.value.length) return
  drawChart('historyTrendChart', { tooltip: { trigger: 'axis' }, legend: { data: ['平均温度', '平均湿度'], top: 0 }, grid: { top: 42, right: 16, bottom: 24, left: 36 }, xAxis: { type: 'category', data: historyTrend.value.map((item) => item.date.slice(5)) }, yAxis: [{ type: 'value' }, { type: 'value', min: 0, max: 100 }], series: [{ type: 'line', name: '平均温度', data: historyTrend.value.map((item) => item.avgTemp), smooth: true, lineStyle: { color: '#ef7d2d', width: 3 } }, { type: 'line', name: '平均湿度', yAxisIndex: 1, data: historyTrend.value.map((item) => item.avgHumidity), smooth: true, lineStyle: { color: '#1f9d72', width: 3 } }] })
}

function drawInsightsCharts() {
  if (!overview.value) return
  const t = overview.value.weatherTags || {}
  const c = overview.value.topCity?.length ? overview.value.topCity : [{ city: '暂无城市', count: 0 }]
  const heat = overview.value.hourCounter || [0, 0, 0, 0, 0, 0, 0, 0]
  drawChart('insightWeatherPie', { series: [{ type: 'pie', radius: ['45%', '72%'], data: [{ name: '晴', value: t.sunny || 0 }, { name: '阴/云', value: t.cloudy || 0 }, { name: '雨', value: t.rainy || 0 }, { name: '雪', value: t.snowy || 0 }, { name: '其他', value: t.other || 0 }] }] })
  drawChart('insightCityBar', { grid: { top: 24, right: 16, bottom: 24, left: 36 }, xAxis: { type: 'category', data: c.map((item) => item.city) }, yAxis: { type: 'value', splitLine: { lineStyle: { color: 'rgba(50,90,130,.12)' } } }, series: [{ type: 'bar', data: c.map((item) => item.count), itemStyle: { color: '#2684ff', borderRadius: [6, 6, 0, 0] } }] })
  drawChart('insightHourHeat', { grid: { top: 24, right: 16, bottom: 24, left: 36 }, xAxis: { type: 'category', data: ['00-03', '03-06', '06-09', '09-12', '12-15', '15-18', '18-21', '21-24'] }, yAxis: { type: 'value', splitLine: { lineStyle: { color: 'rgba(50,90,130,.12)' } } }, series: [{ type: 'bar', data: heat, itemStyle: { color: '#44b8ff', borderRadius: [6, 6, 0, 0] } }] })
  drawInsightCompareCharts()
  drawForecastEvalCharts()
}

function drawInsightCompareCharts() {
  const comparison = insightComparison.value
  if (!comparison?.current?.cityA?.series?.length || !comparison?.current?.cityB?.series?.length) return

  const labels = comparison.current.cityA.series.map((item) => String(item.date || '').slice(5))
  drawChart('insightCompareTemp', {
    tooltip: { trigger: 'axis' },
    legend: { top: 0, data: [comparison.current.cityA.name, comparison.current.cityB.name, `${comparison.current.cityA.name} 历史同期`, `${comparison.current.cityB.name} 历史同期`] },
    grid: { top: 44, right: 16, bottom: 24, left: 36 },
    xAxis: { type: 'category', data: labels },
    yAxis: { type: 'value', splitLine: { lineStyle: { color: 'rgba(50,90,130,.12)' } } },
    series: [
      { type: 'line', name: comparison.current.cityA.name, data: comparison.current.cityA.series.map((item) => item.avgTemp), smooth: true, symbol: 'none', lineStyle: { color: '#ef7d2d', width: 3 } },
      { type: 'line', name: comparison.current.cityB.name, data: comparison.current.cityB.series.map((item) => item.avgTemp), smooth: true, symbol: 'none', lineStyle: { color: '#2684ff', width: 3 } },
      { type: 'line', name: `${comparison.current.cityA.name} 历史同期`, data: comparison.samePeriod.cityA.series.map((item) => item.avgTemp), smooth: true, symbol: 'none', lineStyle: { color: '#ef7d2d', width: 2, type: 'dashed' } },
      { type: 'line', name: `${comparison.current.cityB.name} 历史同期`, data: comparison.samePeriod.cityB.series.map((item) => item.avgTemp), smooth: true, symbol: 'none', lineStyle: { color: '#2684ff', width: 2, type: 'dashed' } }
    ]
  })

  drawChart('insightCompareGap', {
    tooltip: { trigger: 'axis' },
    legend: { top: 0, data: ['温差', '历史温差', '湿度差'] },
    grid: { top: 44, right: 16, bottom: 24, left: 36 },
    xAxis: { type: 'category', data: labels },
    yAxis: [
      { type: 'value', name: '温差(℃)', splitLine: { lineStyle: { color: 'rgba(50,90,130,.12)' } } },
      { type: 'value', name: '湿度差(%)', min: -40, max: 40 }
    ],
    series: [
      { type: 'bar', name: '温差', data: comparison.current.tempGapSeries || [], itemStyle: { color: '#8b5cf6', borderRadius: [6, 6, 0, 0] } },
      { type: 'line', name: '历史温差', data: comparison.samePeriod.tempGapSeries || [], smooth: true, symbol: 'none', lineStyle: { color: '#0ea5a3', width: 3 } },
      { type: 'line', name: '湿度差', yAxisIndex: 1, data: comparison.current.cityA.series.map((item, index) => Number((Number(item.avgHumidity || 0) - Number(comparison.current.cityB.series[index]?.avgHumidity || 0)).toFixed(1))), smooth: true, symbol: 'none', lineStyle: { color: '#22c55e', width: 2, type: 'dashed' } }
    ]
  })
}

function drawForecastEvalCharts() {
  if (!forecastEval.value?.horizonStats?.length) return
  const horizon = forecastEval.value.horizonStats
  drawChart('forecastEvalHorizonChart', {
    tooltip: { trigger: 'axis' },
    legend: { top: 0, data: ['温度 MAE', '温度 RMSE', '天气命中率'] },
    grid: { top: 44, right: 16, bottom: 24, left: 36 },
    xAxis: { type: 'category', data: horizon.map((item) => `${item.horizon} 天预测`) },
    yAxis: [
      { type: 'value', name: '误差(℃)', splitLine: { lineStyle: { color: 'rgba(50,90,130,.12)' } } },
      { type: 'value', name: '命中率(%)', min: 0, max: 100 }
    ],
    series: [
      { type: 'bar', name: '温度 MAE', data: horizon.map((item) => item.tempMAE), itemStyle: { color: '#2684ff', borderRadius: [6, 6, 0, 0] } },
      { type: 'bar', name: '温度 RMSE', data: horizon.map((item) => item.tempRMSE), itemStyle: { color: '#ef7d2d', borderRadius: [6, 6, 0, 0] } },
      { type: 'line', name: '天气命中率', yAxisIndex: 1, data: horizon.map((item) => item.weatherHitRate), smooth: true, symbol: 'none', lineStyle: { color: '#22c55e', width: 3 } }
    ]
  })

  const cities = forecastEval.value.cityStats || []
  drawChart('forecastEvalCityChart', {
    tooltip: { trigger: 'axis' },
    legend: { top: 0, data: ['温度 MAE', '天气命中率'] },
    grid: { top: 44, right: 16, bottom: 24, left: 36 },
    xAxis: { type: 'category', data: cities.map((item) => item.city) },
    yAxis: [
      { type: 'value', name: '误差(℃)', splitLine: { lineStyle: { color: 'rgba(50,90,130,.12)' } } },
      { type: 'value', name: '命中率(%)', min: 0, max: 100 }
    ],
    series: [
      { type: 'bar', name: '温度 MAE', data: cities.map((item) => item.tempMAE), itemStyle: { color: '#8b5cf6', borderRadius: [6, 6, 0, 0] } },
      { type: 'line', name: '天气命中率', yAxisIndex: 1, data: cities.map((item) => item.weatherHitRate), smooth: true, symbol: 'none', lineStyle: { color: '#0ea5a3', width: 3 } }
    ]
  })
}

function drawFeedbackAnalyticsCharts() {
  if (!feedbackAnalytics.value) return
  const labelStats = feedbackAnalytics.value.labelStats || []
  drawChart('feedbackStatsChart', {
    tooltip: { trigger: 'axis' },
    grid: { top: 24, right: 16, bottom: 24, left: 36 },
    xAxis: { type: 'category', data: labelStats.map((item) => item.label) },
    yAxis: { type: 'value', splitLine: { lineStyle: { color: 'rgba(50,90,130,.12)' } } },
    series: [{ type: 'bar', data: labelStats.map((item) => item.count), itemStyle: { color: '#2684ff', borderRadius: [6, 6, 0, 0] } }]
  })

  const modelStats = feedbackAnalytics.value.modelStats || []
  const trend = feedbackAnalytics.value.trend || []
  const labels = modelStats.length ? modelStats.map((item) => `v${item.modelVersion}`) : trend.map((item) => String(item.date).slice(5))
  const positiveRateSeries = modelStats.length ? modelStats.map((item) => item.positiveRate) : trend.map((item) => item.positiveRate)
  const negativeRateSeries = modelStats.length ? modelStats.map((item) => item.negativeRate) : trend.map((item) => item.negativeRate)
  drawChart('feedbackEffectChart', {
    tooltip: { trigger: 'axis' },
    legend: { top: 0, data: ['正向反馈率', '负向反馈率'] },
    grid: { top: 44, right: 16, bottom: 24, left: 36 },
    xAxis: { type: 'category', data: labels },
    yAxis: { type: 'value', min: 0, max: 100, splitLine: { lineStyle: { color: 'rgba(50,90,130,.12)' } } },
    series: [
      { type: 'line', name: '正向反馈率', data: positiveRateSeries, smooth: true, symbol: 'none', lineStyle: { color: '#22c55e', width: 3 } },
      { type: 'line', name: '负向反馈率', data: negativeRateSeries, smooth: true, symbol: 'none', lineStyle: { color: '#ef7d2d', width: 3 } }
    ]
  })
}

function normalizeMapRegionName(name) {
  let normalized = String(name || '').trim().replace(/\s+/g, '')
  const suffixes = ['特别行政区', '自治州', '自治县', '自治区', '地区', '林区', '新区', '市', '区', '县', '盟']
  let changed = true
  while (changed) {
    changed = false
    for (const suffix of suffixes) {
      if (normalized.endsWith(suffix) && normalized.length > suffix.length) {
        normalized = normalized.slice(0, -suffix.length)
        changed = true
        break
      }
    }
  }
  return normalized
}

function buildMapLookup(points) {
  const lookup = new Map()
  for (const point of points) {
    const merged = {
      ...mockWeather(point.name),
      ...point,
      temperature: Number(point.temperature ?? point.value?.[2] ?? 0),
      humidity: Number(point.humidity ?? mockWeather(point.name).humidity ?? 0),
      windScale: Number(point.windScale ?? mockWeather(point.name).windScale ?? 0),
      aqi: Number(point.aqi ?? mockWeather(point.name).aqi ?? 0),
      category: point.category || mockWeather(point.name).category || '未知',
      source: point.source || 'api'
    }
    lookup.set(point.name, merged)
    lookup.set(normalizeMapRegionName(point.name), merged)
  }
  return lookup
}

function buildMapCityData(areaName, lookup) {
  const keys = [String(areaName || '').trim(), normalizeMapRegionName(areaName)]
  for (const key of keys) {
    if (lookup.has(key)) {
      const hit = lookup.get(key)
      return {
        name: areaName,
        temperature: Number(hit.temperature ?? hit.value?.[2] ?? 0),
        weather: hit.weather || '未知',
        humidity: Number(hit.humidity ?? 0),
        windScale: Number(hit.windScale ?? 0),
        aqi: Number(hit.aqi ?? 0),
        category: hit.category || '未知',
        source: hit.source || 'api'
      }
    }
  }
  const fallback = mockWeather(normalizeMapRegionName(areaName) || String(areaName || '未知城市'))
  return {
    name: areaName,
    temperature: Number(fallback.temperature ?? 0),
    weather: fallback.weather || '未知',
    humidity: Number(fallback.humidity ?? 0),
    windScale: Number(fallback.windScale ?? 0),
    aqi: Number(fallback.aqi ?? 0),
    category: fallback.category || '未知',
    source: 'mock'
  }
}

function formatMapTooltip(data) {
  const temp = Number(data?.temperature ?? data?.value?.[2] ?? data?.value ?? 0)
  const humidity = Number(data?.humidity ?? 0)
  const windScale = Number(data?.windScale ?? 0)
  const aqi = Number(data?.aqi ?? 0)
  const sourceLabel = data?.source === 'api' ? '在线接口' : '本地回退'
  return [
    `<strong>${data?.name || '未知城市'}</strong>`,
    `温度：${temp}℃`,
    `天气：${data?.weather || '未知'}`,
    `湿度：${humidity}%`,
    `风力：${windScale} 级`,
    `AQI：${aqi}，${data?.category || '未知'}`,
    `数据源：${sourceLabel}`
  ].join('<br/>')
}

async function drawMapChart() {
  loadingMap.value = true
  const dom = document.getElementById('weatherMap')
  if (!window.echarts || !dom) return (loadingMap.value = false)
  const old = window.echarts.getInstanceByDom(dom)
  if (old) old.dispose()
  const chart = window.echarts.init(dom)
  chart.showLoading({ text: '地图加载中...' })
  try {
    let data = []
    try {
      const payload = await apiRequest('/api/map_data')
      data = (payload.data || []).map((item) => ({ ...item, temperature: Number(item.value?.[2] ?? 0) }))
      dataMode.value = 'api'
    } catch {
      const coords = {
        北京: [116.4, 39.9],
        上海: [121.47, 31.23],
        广州: [113.26, 23.12],
        深圳: [114.06, 22.54],
        成都: [104.06, 30.67],
        杭州: [120.15, 30.28]
      }
      data = Object.keys(coords).map((name) => {
        const sample = mockWeather(name)
        return {
          name,
          weather: sample.weather,
          temperature: sample.temperature,
          value: [coords[name][0], coords[name][1], sample.temperature]
        }
      })
      dataMode.value = 'local'
    }
    const lookup = buildMapLookup(data)
    try {
      const geo = await preloadMapGeo()
      window.echarts.registerMap('china-city', geo)
      const features = Array.isArray(geo?.features) ? geo.features : []
      const areaData = features.map((feature) => {
        const areaName = feature?.properties?.name || feature?.name || ''
        const cityData = buildMapCityData(areaName, lookup)
        return {
          name: areaName,
          value: cityData.temperature,
          temperature: cityData.temperature,
          weather: cityData.weather,
          humidity: cityData.humidity,
          windScale: cityData.windScale,
          aqi: cityData.aqi,
          category: cityData.category,
          source: cityData.source
        }
      })
      selectedMapPoint.value = areaData[0]
        ? {
            name: areaData[0].name,
            temperature: Number(areaData[0].temperature ?? 0),
            weather: areaData[0].weather || '未知'
          }
        : null
      const scatterData = data.map((item) => ({
        ...item,
        humidity: Number(item.humidity ?? 0),
        windScale: Number(item.windScale ?? 0),
        aqi: Number(item.aqi ?? 0),
        category: item.category || '未知',
        source: item.source || 'api'
      }))
      chart.setOption({
        tooltip: {
          trigger: 'item',
          formatter: (params) => formatMapTooltip(params.data || { name: params.name })
        },
        visualMap: {
          min: -10,
          max: 40,
          seriesIndex: [0],
          dimension: 0,
          calculable: true,
          orient: 'horizontal',
          left: 'center',
          bottom: 10,
          inRange: { color: ['#3b82f6', '#55c7ff', '#8bdab8', '#ffd166', '#f97316'] }
        },
        geo: {
          map: 'china-city',
          roam: true,
          zoom: 1.18,
          itemStyle: { areaColor: '#edf6ff', borderColor: '#8bb7dc', borderWidth: 0.6 },
          emphasis: { itemStyle: { areaColor: '#d8ecff' } }
        },
        series: [
          {
            type: 'map',
            map: 'china-city',
            geoIndex: 0,
            data: areaData,
            selectedMode: false,
            emphasis: {
              label: { show: false },
              itemStyle: { areaColor: '#cfe8ff' }
            }
          },
          {
            type: 'effectScatter',
            coordinateSystem: 'geo',
            data: scatterData,
            symbolSize: (value) => Math.max(12, Number(value[2] || 0) * 0.8 + 8),
            rippleEffect: { brushType: 'stroke' },
            itemStyle: { color: '#ef7d2d' }
          }
        ]
      })
    } catch {
      selectedMapPoint.value = data[0]
        ? { name: data[0].name, temperature: Number(data[0].value?.[2] ?? 0), weather: data[0].weather || '未知' }
        : null
      chart.setOption({ title: { text: '地图底图不可用，已切换为城市温度柱状图', left: 'center', top: 8, textStyle: { fontSize: 13, color: '#5c7690' } }, grid: { top: 40, right: 16, bottom: 24, left: 36 }, xAxis: { type: 'category', data: data.map((item) => item.name) }, yAxis: { type: 'value', splitLine: { lineStyle: { color: 'rgba(50,90,130,.12)' } } }, series: [{ type: 'bar', data: data.map((item) => Number(item.value?.[2] ?? 0)), itemStyle: { color: '#2684ff', borderRadius: [6, 6, 0, 0] } }] })
      showNotice('地图底图加载失败，已切换为城市温度柱状图', 'info')
    }
    chart.off('mouseover')
    chart.on('mouseover', (params) => {
      const payload = params.data
      if (!payload) return
      selectedMapPoint.value = {
        name: params.name,
        temperature: Number(payload.temperature ?? payload.value?.[2] ?? payload.value ?? 0),
        weather: payload.weather || '未知'
      }
    })
    chart.off('click')
    chart.on('click', (params) => {
      selectedMapPoint.value = {
        name: params.name,
        temperature: Number(params.data?.temperature ?? params.data?.value?.[2] ?? params.data?.value ?? 0),
        weather: params.data?.weather || '未知'
      }
    })
  } finally {
    chart.hideLoading()
    loadingMap.value = false
  }
}

async function fetchWeather() {
  loadingWeather.value = true
  if (!REMOTE_API.weatherPortal) {
    weatherData.value = mockWeather(city.value.trim() || '北京')
    city.value = weatherData.value.city
    profileCity.value = city.value
    selectedSceneKey.value = weatherData.value.scenes?.[0]?.key || 'sport'
    feedbackForm.value.sceneType = selectedSceneKey.value
    selectedBestHourScene.value = 'sport'
    dataMode.value = 'local'
    if (weatherData.value) pushLog(weatherData.value)
    await fetchScoreExplain({ silent: true, redraw: false, sceneKey: selectedSceneKey.value })
    await fetchBestHours({ silent: true, redraw: false })
    await fetchForecastCorrection({ silent: true })
    await fetchCollectorStatus({ silent: true, cityName: weatherData.value?.city || city.value.trim() || '北京' })
    await fetchCollectorOverview({ silent: true })
    await refreshAlertIntelligence({ silent: true })
    await fetchPersonalizedMetrics({ silent: true })
    await fetchAnomalyData({ silent: true })
    await fetchRuntimeStatus({ silent: true })
    await nextTick()
    if (currentTab.value === 'dashboard') drawDashboardCharts()
    if (currentTab.value === 'forecast') drawForecastCharts()
    if (currentTab.value === 'scene') {
      drawSceneChart()
      drawScoreExplainChart()
      drawBestHoursChart()
    }
    loadingWeather.value = false
    showNotice('当前使用本地演示天气数据', 'info')
    return
  }
  try {
    const params = new URLSearchParams({ location: city.value.trim() || '北京' })
    const email = currentEmail()
    if (email) params.append('user_email', email)
    const payload = await apiRequest(`/api/weather?${params.toString()}`)
    const profile = readJSON(KEY_CITY_PROFILES, {})[email || '__guest__']?.[payload.city || city.value]
    if (payload.scoring?.profile && !profile) scoringPrefs.value = normalizeScoringPreferences(payload.scoring.profile)
    if (profile) scoringPrefs.value = normalizeScoringPreferences(profile)
    weatherData.value = enrichPayload(payload, city.value.trim() || '北京')
    if (profile) weatherData.value = applyPersonalizationToLocalWeather({ ...weatherData.value })
    city.value = weatherData.value.city || city.value
    profileCity.value = city.value
    selectedSceneKey.value = weatherData.value.scenes?.[0]?.key || 'sport'
    feedbackForm.value.sceneType = selectedSceneKey.value
    selectedBestHourScene.value = selectedBestHourScene.value || 'sport'
    dataMode.value = 'api'
    showNotice(`已获取 ${city.value} 的天气数据`, 'success')
  } catch {
    weatherData.value = mockWeather(city.value.trim() || '北京')
    city.value = weatherData.value.city
    profileCity.value = city.value
    selectedSceneKey.value = weatherData.value.scenes?.[0]?.key || 'sport'
    feedbackForm.value.sceneType = selectedSceneKey.value
    selectedBestHourScene.value = 'sport'
    dataMode.value = 'local'
    showNotice('在线天气接口不可用，已切换为本地演示天气数据', 'info')
  } finally {
    if (weatherData.value) pushLog(weatherData.value)
    await fetchScoreExplain({ silent: true, redraw: false, sceneKey: selectedSceneKey.value })
    await fetchBestHours({ silent: true, redraw: false })
    await fetchForecastCorrection({ silent: true })
    await fetchCollectorStatus({ silent: true, cityName: weatherData.value?.city || city.value.trim() || '北京' })
    await fetchCollectorOverview({ silent: true })
    await refreshAlertIntelligence({ silent: true })
    await fetchPersonalizedMetrics({ silent: true })
    await fetchAnomalyData({ silent: true })
    await fetchRuntimeStatus({ silent: true })
    await nextTick()
    if (currentTab.value === 'dashboard') drawDashboardCharts()
    if (currentTab.value === 'forecast') drawForecastCharts()
    if (currentTab.value === 'scene') {
      drawSceneChart()
      drawScoreExplainChart()
      drawBestHoursChart()
    }
    loadingWeather.value = false
  }
}

async function fetchCompareCity() {
  if (!compareCity.value.trim()) return
  if (!weatherData.value) await fetchWeather()
  loadingCompare.value = true
  if (!REMOTE_API.weatherPortal) {
    const result = mockWeather(compareCity.value.trim())
    compareResult.value = { cityA: weatherData.value.city, cityATemp: weatherData.value.temperature, cityB: result.city, cityBTemp: result.temperature, diff: Number(result.temperature) - Number(weatherData.value.temperature) }
    loadingCompare.value = false
    return
  }
  try {
    const result = await apiRequest(`/api/weather?location=${encodeURIComponent(compareCity.value.trim())}`)
    compareResult.value = { cityA: weatherData.value.city, cityATemp: weatherData.value.temperature, cityB: result.city, cityBTemp: result.temperature, diff: Number(result.temperature) - Number(weatherData.value.temperature) }
  } catch {
    const result = mockWeather(compareCity.value.trim())
    compareResult.value = { cityA: weatherData.value.city, cityATemp: weatherData.value.temperature, cityB: result.city, cityBTemp: result.temperature, diff: Number(result.temperature) - Number(weatherData.value.temperature) }
  } finally {
    loadingCompare.value = false
  }
}

async function fetchInsightComparison(options = {}) {
  const { silent = false, redraw = true } = options
  const cityA = insightCompareCityA.value.trim() || city.value.trim() || '北京'
  const cityB = insightCompareCityB.value.trim() || compareCity.value.trim() || '上海'
  if (!cityA || !cityB) return
  if (cityA === cityB) {
    if (!silent) showNotice('对比城市不能相同，请重新选择', 'error')
    return
  }

  loadingInsightCompare.value = true
  if (!REMOTE_API.insights) {
    insightComparison.value = buildLocalInsightComparison(cityA, cityB, Number(insightsDays.value))
    loadingInsightCompare.value = false
    if (!silent) showNotice('城市对比接口不可用，已切换为本地演示结果', 'info')
    if (redraw) {
      await nextTick()
      if (currentTab.value === 'insights') drawInsightsCharts()
    }
    return
  }
  try {
    const params = new URLSearchParams({ city_a: cityA, city_b: cityB, days: String(insightsDays.value) })
    const email = currentEmail()
    if (email) params.append('email', email)
    insightComparison.value = await apiRequest(`/api/insights/city_compare?${params.toString()}`)
  } catch {
    insightComparison.value = buildLocalInsightComparison(cityA, cityB, Number(insightsDays.value))
    if (!silent) showNotice('城市对比接口不可用，已切换为本地演示结果', 'info')
  } finally {
    loadingInsightCompare.value = false
    if (redraw) {
      await nextTick()
      if (currentTab.value === 'insights') drawInsightsCharts()
    }
  }
}

async function fetchInsights() {
  loadingInsights.value = true
  if (!REMOTE_API.insights) {
    const threshold = Date.now() - Number(insightsDays.value) * 86400000
    const rows = localLogs.value.filter((item) => new Date(String(item.created_at).replace(' ', 'T')).getTime() >= threshold)
    const tags = { sunny: 0, cloudy: 0, rainy: 0, snowy: 0, other: 0 }
    const cities = {}
    const hourCounter = [0, 0, 0, 0, 0, 0, 0, 0]
    rows.forEach((item) => {
      const w = String(item.weather || '')
      if (isSnowyWeather(w)) tags.snowy += 1
      else if (isRainyWeather(w)) tags.rainy += 1
      else if (isCloudyWeather(w)) tags.cloudy += 1
      else if (isSunnyWeather(w)) tags.sunny += 1
      else tags.other += 1
      cities[item.city] = (cities[item.city] || 0) + 1
      const h = new Date(String(item.created_at).replace(' ', 'T')).getHours()
      if (Number.isFinite(h)) hourCounter[Math.floor(h / 3)] += 1
    })
    const focusCities = Object.keys(cities).slice(0, 3)
    overview.value = normalizeInsightsOverview({
      summary: { days: Number(insightsDays.value), queryCount: rows.length, cityCount: Object.keys(cities).length },
      weatherTags: tags,
      topCity: Object.entries(cities).map(([name, count]) => ({ city: name, count })).sort((a, b) => Number(b.count) - Number(a.count)).slice(0, 8),
      hourCounter,
      report: rows.length
        ? `近 ${insightsDays.value} 天共记录 ${rows.length} 次查询，重点城市包括 ${focusCities.length ? focusCities.join('、') : '暂无重点城市'}。`
        : `近 ${insightsDays.value} 天暂无可用统计数据。`
    }, Number(insightsDays.value))
    await fetchInsightComparison({ silent: true, redraw: false })
    await fetchForecastEval({ silent: true, redraw: false })
    await fetchAnomalyData({ silent: true })
    await fetchHistoryLibraryOverview({ silent: true })
    await fetchHistoryCityAnalysis({ silent: true })
    await nextTick()
    if (currentTab.value === 'insights') drawInsightsCharts()
    loadingInsights.value = false
    return
  }
  try {
    const params = new URLSearchParams({ days: String(insightsDays.value) })
    const email = currentEmail()
    if (email) params.append('email', email)
    const payload = await apiRequest(`/api/insights/overview?${params.toString()}`)
    overview.value = normalizeInsightsOverview(payload, Number(insightsDays.value))
  } catch {
    const threshold = Date.now() - Number(insightsDays.value) * 86400000
    const rows = localLogs.value.filter((item) => new Date(String(item.created_at).replace(' ', 'T')).getTime() >= threshold)
    const tags = { sunny: 0, cloudy: 0, rainy: 0, snowy: 0, other: 0 }
    const cities = {}
    const hourCounter = [0, 0, 0, 0, 0, 0, 0, 0]
    rows.forEach((item) => {
      const w = String(item.weather || '')
      if (isSnowyWeather(w)) tags.snowy += 1
      else if (isRainyWeather(w)) tags.rainy += 1
      else if (isCloudyWeather(w)) tags.cloudy += 1
      else if (isSunnyWeather(w)) tags.sunny += 1
      else tags.other += 1
      cities[item.city] = (cities[item.city] || 0) + 1
      const h = new Date(String(item.created_at).replace(' ', 'T')).getHours()
      if (Number.isFinite(h)) hourCounter[Math.floor(h / 3)] += 1
    })
    const focusCities = Object.keys(cities).slice(0, 3)
    overview.value = normalizeInsightsOverview({
      summary: { days: Number(insightsDays.value), queryCount: rows.length, cityCount: Object.keys(cities).length },
      weatherTags: tags,
      topCity: Object.entries(cities).map(([name, count]) => ({ city: name, count })).sort((a, b) => Number(b.count) - Number(a.count)).slice(0, 8),
      hourCounter,
      report: rows.length
        ? `近 ${insightsDays.value} 天共记录 ${rows.length} 次查询，重点城市包括 ${focusCities.length ? focusCities.join('、') : '暂无重点城市'}。`
        : `近 ${insightsDays.value} 天暂无可用统计数据。`
    }, Number(insightsDays.value))
  } finally {
    await fetchInsightComparison({ silent: true, redraw: false })
    await fetchForecastEval({ silent: true, redraw: false })
    await fetchAnomalyData({ silent: true })
    await fetchHistoryLibraryOverview({ silent: true })
    await fetchHistoryCityAnalysis({ silent: true })
    await nextTick()
    if (currentTab.value === 'insights') drawInsightsCharts()
    loadingInsights.value = false
  }
}

function localHistoryRows() {
  return localLogs.value.filter((row) => {
    const rowDate = String(row.created_at || '').slice(0, 10)
    if (historyFilters.value.city.trim() && !String(row.city || '').includes(historyFilters.value.city.trim())) return false
    if (historyFilters.value.date.trim() && rowDate !== historyFilters.value.date.trim()) return false
    if (!historyFilters.value.date.trim() && historyFilters.value.dateFrom.trim() && rowDate < historyFilters.value.dateFrom.trim()) return false
    if (!historyFilters.value.date.trim() && historyFilters.value.dateTo.trim() && rowDate > historyFilters.value.dateTo.trim()) return false
    return true
  }).slice(0, 120)
}

async function fetchHistory() {
  loadingHistory.value = true
  if (!REMOTE_API.history) {
    historyRows.value = localHistoryRows()
    historyTrend.value = buildTrend(historyRows.value)
    await nextTick()
    if (currentTab.value === 'user') drawHistoryChart()
    loadingHistory.value = false
    return
  }
  try {
    const params = new URLSearchParams({ limit: '120' })
    if (historyFilters.value.city.trim()) params.append('city', historyFilters.value.city.trim())
    if (historyFilters.value.date.trim()) params.append('date', historyFilters.value.date.trim())
    else {
      if (historyFilters.value.dateFrom.trim()) params.append('date_from', historyFilters.value.dateFrom.trim())
      if (historyFilters.value.dateTo.trim()) params.append('date_to', historyFilters.value.dateTo.trim())
    }
    const email = currentEmail()
    if (email) params.append('email', email)
    const payload = await apiRequest(`/api/history?${params.toString()}`)
    historyRows.value = payload.rows || []
    historyTrend.value = payload.trend || buildTrend(historyRows.value)
  } catch {
    historyRows.value = localHistoryRows()
    historyTrend.value = buildTrend(historyRows.value)
  } finally {
    await nextTick()
    if (currentTab.value === 'user') drawHistoryChart()
    loadingHistory.value = false
  }
}

function exportHistory(format) {
  if (!historyRows.value.length) return showNotice('暂无可导出的历史数据', 'error')
  let content = ''
  let name = ''
  if (format === 'json') {
    content = JSON.stringify(historyRows.value, null, 2)
    name = `weather-history-${formatDate(new Date())}.json`
  } else {
    const header = ['时间', '城市', '天气', '温度', '湿度', '风力']
    const rows = historyRows.value.map((row) =>
      [
        row.created_at,
        row.city,
        row.weather,
        `${row.temperature}℃`,
        `${row.humidity}%`,
        `${row.wind_scale}级`
      ]
        .map((cell) => `"${String(cell).replace(/"/g, '""')}"`)
        .join(',')
    )
    content = `\ufeff${header.join(',')}\n${rows.join('\n')}`
    name = `weather-history-${formatDate(new Date())}.csv`
  }
  const blob = new Blob([content], { type: format === 'json' ? 'application/json;charset=utf-8' : 'text/csv;charset=utf-8' })
  const url = URL.createObjectURL(blob)
  const link = document.createElement('a')
  link.href = url
  link.download = name
  document.body.appendChild(link)
  link.click()
  document.body.removeChild(link)
  URL.revokeObjectURL(url)
  showNotice(`已导出 ${name}`, 'success')
}

async function registerUser() {
  const payload = { username: authForm.value.username.trim(), email: authForm.value.email.trim().toLowerCase(), password: authForm.value.password.trim() }
  if (!payload.username || !payload.email || !payload.password) return showNotice('请完整填写注册信息', 'error')
  if (payload.password.length < 6) return showNotice('密码至少需要 6 位', 'error')
  if (!REMOTE_API.auth) {
    if (localUsers.value.find((item) => item.email === payload.email)) return showNotice('该邮箱已注册', 'error')
    localUsers.value.push(payload)
    writeJSON(KEY_USERS, localUsers.value)
    authMode.value = 'login'
    showNotice('注册成功，请登录继续使用', 'success')
    return
  }
  try {
    await apiRequest('/api/auth/register', 'POST', payload)
    authMode.value = 'login'
    return showNotice('注册成功，请登录继续使用', 'success')
  } catch {}
  if (localUsers.value.find((item) => item.email === payload.email)) return showNotice('该邮箱已注册', 'error')
  localUsers.value.push(payload)
  writeJSON(KEY_USERS, localUsers.value)
  authMode.value = 'login'
  showNotice('注册成功，请登录继续使用', 'success')
}

async function loginUser() {
  const payload = { email: authForm.value.email.trim().toLowerCase(), password: authForm.value.password.trim() }
  if (!payload.email || !payload.password) return showNotice('请输入邮箱和密码', 'error')
  if (!REMOTE_API.auth) {
    const hit = localUsers.value.find((item) => item.email === payload.email && item.password === payload.password)
    if (!hit) return showNotice('邮箱或密码不正确', 'error')
    user.value = { username: hit.username, email: hit.email }
    authForm.value.email = hit.email
    writeJSON(KEY_USER, user.value)
    await loadScoringPreferences()
    await loadFeedbackHistory()
    await fetchFeedbackAnalytics({ silent: true, redraw: false })
    await fetchPersonalizedMetrics({ silent: true })
    await fetchRuntimeStatus({ silent: true })
    if (weatherData.value) await fetchWeather()
    subscriptions.value = { morningBrief: true, rainAlert: true, sceneAlert: true, ...(readJSON(KEY_SUBSCRIPTIONS, {})[currentEmail() || '__guest__'] || {}) }
    showNotice(`欢迎回来，${hit.username}`, 'success')
    return
  }
  try {
    const res = await apiRequest('/api/auth/login', 'POST', payload)
    user.value = res.user
    authForm.value.email = res.user.email
    writeJSON(KEY_USER, user.value)
    await loadScoringPreferences()
    await loadFeedbackHistory()
    await fetchFeedbackAnalytics({ silent: true, redraw: false })
    await fetchPersonalizedMetrics({ silent: true })
    await fetchRuntimeStatus({ silent: true })
    if (weatherData.value) await fetchWeather()
    subscriptions.value = { morningBrief: true, rainAlert: true, sceneAlert: true, ...(readJSON(KEY_SUBSCRIPTIONS, {})[currentEmail() || '__guest__'] || {}) }
    return showNotice(`欢迎回来，${res.user.username}`, 'success')
  } catch {}
  const hit = localUsers.value.find((item) => item.email === payload.email && item.password === payload.password)
  if (!hit) return showNotice('邮箱或密码不正确', 'error')
  user.value = { username: hit.username, email: hit.email }
  authForm.value.email = hit.email
  writeJSON(KEY_USER, user.value)
  await loadScoringPreferences()
  await loadFeedbackHistory()
  await fetchFeedbackAnalytics({ silent: true, redraw: false })
  await fetchPersonalizedMetrics({ silent: true })
  await fetchRuntimeStatus({ silent: true })
  if (weatherData.value) await fetchWeather()
  subscriptions.value = { morningBrief: true, rainAlert: true, sceneAlert: true, ...(readJSON(KEY_SUBSCRIPTIONS, {})[currentEmail() || '__guest__'] || {}) }
  showNotice(`欢迎回来，${hit.username}`, 'success')
}

async function loginAsDemo() {
  const demo = { username: '演示用户', email: 'demo@example.com', password: 'demo1234' }
  if (!localUsers.value.find((item) => item.email === demo.email)) {
    localUsers.value.push(demo)
    writeJSON(KEY_USERS, localUsers.value)
  }
  user.value = { username: demo.username, email: demo.email }
  authForm.value.email = demo.email
  writeJSON(KEY_USER, user.value)
  await loadScoringPreferences()
  await loadFeedbackHistory()
  await fetchFeedbackAnalytics({ silent: true, redraw: false })
  await fetchPersonalizedMetrics({ silent: true })
  await fetchRuntimeStatus({ silent: true })
  if (weatherData.value) await fetchWeather()
  subscriptions.value = { morningBrief: true, rainAlert: true, sceneAlert: true, ...(readJSON(KEY_SUBSCRIPTIONS, {})[currentEmail() || '__guest__'] || {}) }
  showNotice('已切换到演示账号', 'success')
}

function logoutUser() {
  user.value = null
  localStorage.removeItem(KEY_USER)
  scoringPrefs.value = defaultScoringPreferences()
  feedbackRows.value = []
  feedbackSummary.value = {}
  feedbackProfile.value = null
  feedbackAnalytics.value = buildLocalFeedbackAnalytics([])
  personalizedMetrics.value = buildLocalPersonalizedMetrics()
  subscriptions.value = { morningBrief: true, rainAlert: true, sceneAlert: true, ...(readJSON(KEY_SUBSCRIPTIONS, {})['__guest__'] || {}) }
  showNotice('已退出登录', 'success')
}

watch(() => [scoringPrefs.value.comfortTemp.min, scoringPrefs.value.comfortTemp.max], ([minTemp, maxTemp]) => {
  const min = Math.round(clampNumber(minTemp, -5, 30))
  const max = Math.max(Math.round(clampNumber(maxTemp, 10, 40)), min + 3)
  scoringPrefs.value.comfortTemp.min = min
  scoringPrefs.value.comfortTemp.max = max
})

watch(subscriptions, saveSubscriptions, { deep: true })

watch(selectedSceneKey, async (sceneKey) => {
  feedbackForm.value.sceneType = sceneKey || 'sport'
  await fetchScoreExplain({ silent: true, redraw: currentTab.value === 'scene', sceneKey })
})

watch(currentTab, async (tab) => {
  await nextTick()
  if (tab === 'dashboard') drawDashboardCharts()
  if (tab === 'forecast') drawForecastCharts()
  if (tab === 'scene') {
    drawSceneChart()
    drawScoreExplainChart()
    drawBestHoursChart()
  }
  if (tab === 'map') drawMapChart()
  if (tab === 'insights') drawInsightsCharts()
  if (tab === 'user') {
    drawHistoryChart()
    drawFeedbackAnalyticsCharts()
  }
})

watch(selectedBestHourScene, async () => {
  await nextTick()
  if (currentTab.value === 'scene') drawBestHoursChart()
})

watch(() => feedbackForm.value.kind, (kind) => {
  if (kind === 'daily_review') {
    feedbackForm.value.label = DAILY_FEEDBACK_LABELS.includes(feedbackForm.value.label) ? feedbackForm.value.label : '舒适'
    feedbackForm.value.reason = DAILY_FEEDBACK_REASONS.includes(feedbackForm.value.reason) ? feedbackForm.value.reason : '整体舒适'
  } else {
    feedbackForm.value.label = FEEDBACK_LABELS.includes(feedbackForm.value.label) ? feedbackForm.value.label : '推荐准确'
  }
})

watch(insightsDays, () => {
  if (currentTab.value === 'insights') fetchInsights()
  if (currentEmail()) fetchFeedbackAnalytics({ silent: true, redraw: currentTab.value === 'user' })
})

onMounted(async () => {
  seedLogs()
  window.addEventListener('resize', resizeCharts)
  preloadMapGeo().catch(() => null)
  await loadScoringPreferences()
  await loadFeedbackHistory()
  await fetchFeedbackAnalytics({ silent: true, redraw: false })
  await fetchWeather()
  await fetchInsights()
  await fetchHistory()
})

onBeforeUnmount(() => {
  window.removeEventListener('resize', resizeCharts)
})
</script>

<template>
  <div class="bg"></div>
  <div class="grid"></div>
  <div class="app" :class="tone">
    <header class="panel topbar">
      <div>
        <h1>天气数据可视化分析系统</h1>
      </div>
      <div class="chips">
        <span class="chip strong">{{ dataMode === 'api' ? '在线模式' : '离线演示' }}</span>
        <span class="chip">{{ weatherData?.dataSourceLabel || '在线聚合' }}</span>
        <span class="chip">{{ user ? `已登录：${user.username}` : '未登录' }}</span>
        <span class="chip">{{ weatherData?.city || city }} / {{ weatherData?.weather || '等待查询' }}</span>
      </div>
    </header>

    <nav class="tabs">
      <button v-for="tab in tabs" :key="tab.key" class="tab" :class="{ active: currentTab === tab.key }" @click="currentTab = tab.key">
        {{ tab.label }}
      </button>
    </nav>

    <section class="panel search-panel">
      <div class="search-row">
        <input v-model="city" class="input" placeholder="输入城市，如：北京、上海、广州" @keyup.enter="fetchWeather">
        <button class="btn" :disabled="loadingWeather" @click="fetchWeather">{{ loadingWeather ? '刷新中...' : '获取天气' }}</button>
      </div>
      <div class="quick-cities">
        <button v-for="item in quickCities" :key="item" class="quick-pill" @click="city = item; fetchWeather()">{{ item }}</button>
      </div>
    </section>

    <section v-if="warningBanner" class="alert-banner" :class="`banner-${warningBanner.level}`">
      <strong>{{ warningBanner.title }}</strong>
      <span>{{ warningBanner.detail }}</span>
    </section>

    <p v-if="notice" class="notice" :class="`notice-${noticeType}`">{{ notice }}</p>

    <main class="content">
      <section v-show="currentTab === 'dashboard'" class="view-shell">
        <div class="hero">
          <article class="panel hero-main">
            <div class="hero-head">
              <div>
                <h2>{{ weatherData?.temperature }}°C</h2>
                <p class="hero-meta">{{ weatherIcon(weatherData?.weather) }} {{ weatherData?.weather }} / 体感 {{ weatherData?.feelsLike }}°C</p>
              </div>
              <div class="score-box">
                <strong>{{ weatherData?.scoring?.compositeScore || 0 }}</strong>
                <span>综合评分 {{ weatherData?.scoring?.grade || '--' }}</span>
              </div>
            </div>
            <p class="summary-text">{{ weatherData?.summaryText }}</p>
          </article>
          <article class="panel metric"><p>湿度</p><h3>{{ weatherData?.humidity }}%</h3></article>
          <article class="panel metric"><p>风力</p><h3>{{ weatherData?.windSpeed }} km/h</h3><span>{{ weatherData?.windDir }} / {{ weatherData?.windScale }} 级</span></article>
          <article class="panel metric"><p>AQI</p><h3>{{ weatherData?.aqi }}</h3><span>{{ weatherData?.category }}</span></article>
        </div>

        <div class="cards three">
          <article v-for="card in compareCards" :key="card.key" class="panel mini-card">
            <p>{{ card.title }}</p>
            <h3>{{ card.temperature }}°C</h3>
            <span>{{ card.weather }}</span>
            <small v-if="card.key !== 'realtime'">与实时温差 {{ Number(card.delta) > 0 ? '+' : '' }}{{ card.delta }}°C</small>
          </article>
        </div>

        <article class="panel">
          <div class="section-head">
            <h3>采集仓城市看板</h3>
            <span v-if="loadingCollectorOverview" class="tag">统计中</span>
          </div>
          <div class="compare-kpis">
            <div class="compare-kpi">
              <p>已覆盖城市</p>
              <strong>{{ activeCollectorOverview.summary?.cityCount || 0 }}</strong>
              <span>当前快照 {{ activeCollectorOverview.summary?.currentCount || 0 }} 条</span>
            </div>
            <div class="compare-kpi highlight">
              <p>最新快照时间</p>
              <strong>{{ activeCollectorOverview.summary?.latestObservedAt ? String(activeCollectorOverview.summary.latestObservedAt).replace('T', ' ').slice(5, 16) : '--' }}</strong>
              <span>小时 {{ activeCollectorOverview.summary?.hourlyCount || 0 }} / 日 {{ activeCollectorOverview.summary?.dailyCount || 0 }}</span>
            </div>
            <div class="compare-kpi">
              <p>当前查询城市</p>
              <strong>{{ weatherData?.city || city }}</strong>
              <span>{{ weatherData?.dataSourceLabel || '在线聚合' }}</span>
            </div>
          </div>
          <div class="cards three">
            <article class="panel"><h3>天气类型分布</h3><div id="collectorWeatherPie" class="chart"></div></article>
            <article class="panel"><h3>风力与湿度</h3><div id="collectorWindHumidityChart" class="chart"></div></article>
            <article class="panel">
              <h3>高温 / 低温城市</h3>
              <div class="digest-list">
                <div v-for="item in activeCollectorOverview.topHot || []" :key="`hot-${item.city}`" class="digest-item">
                  <strong>{{ item.city }}</strong>
                  <span>{{ item.temperature }}°C / {{ item.weather_text }}</span>
                </div>
                <div v-for="item in activeCollectorOverview.topCold || []" :key="`cold-${item.city}`" class="digest-item">
                  <strong>{{ item.city }}</strong>
                  <span>{{ item.temperature }}°C / {{ item.weather_text }}</span>
                </div>
              </div>
            </article>
          </div>
        </article>

        <div class="cards three">
          <article class="panel"><h3>24小时温度趋势</h3><div id="temp24hChart" class="chart"></div></article>
          <article class="panel"><h3>24小时降水概率</h3><div id="rain24hChart" class="chart"></div></article>
          <article class="panel"><h3>个性化舒适指数</h3><div id="comfortGauge" class="chart"></div></article>
        </div>

        <div class="cards two">
          <article class="panel">
            <div class="section-head"><h3>48小时出行时间轴</h3></div>
            <div class="timeline" v-if="weatherData?.travelTimeline?.length">
              <div
                v-for="item in weatherData.travelTimeline.slice(0, 8)"
                :key="item.time"
                class="timeline-item"
                :class="{ good: item.tag === '最舒适时段', bad: item.tag === '需注意时段' }"
              >
                <b>{{ item.time }}</b>
                <span>{{ item.temp }}°C / 降水 {{ item.rain }}%</span>
                <small>{{ item.tip }}</small>
              </div>
            </div>
            <p v-else class="empty-text">暂无数据</p>
          </article>
          <article class="panel">
            <div class="section-head"><h3>今日概览</h3></div>
            <p class="summary-text">{{ weatherData?.summaryText }}</p>
            <div class="tips">
              <span class="tip">日出 {{ weatherData?.astro?.sunrise || '--:--' }}</span>
              <span class="tip">紫外线 {{ weatherData?.astro?.uvIndex ?? '--' }}</span>
              <span class="tip">月相 {{ weatherData?.astro?.moonPhase || '未知' }}</span>
            </div>
          </article>
        </div>

        <div class="cards two">
          <article class="panel">
            <div class="section-head"><h3>双城温度对比</h3></div>
            <div class="search-row compact">
              <input v-model="compareCity" class="input" placeholder="输入对比城市" @keyup.enter="fetchCompareCity">
              <button class="btn" :disabled="loadingCompare" @click="fetchCompareCity">{{ loadingCompare ? '对比中...' : '开始对比' }}</button>
            </div>
            <div v-if="compareResult" class="compare-box">
              <div><p>{{ compareResult.cityA }}</p><strong>{{ compareResult.cityATemp }}°C</strong></div>
              <div class="diff"><span>温差</span><h4>{{ Number(compareResult.diff) > 0 ? '+' : '' }}{{ compareResult.diff }}°C</h4></div>
              <div><p>{{ compareResult.cityB }}</p><strong>{{ compareResult.cityBTemp }}°C</strong></div>
            </div>
          </article>
          <article class="panel">
            <div class="section-head"><h3>天气订阅摘要</h3></div>
            <div v-if="subscriptionDigest.length" class="digest-list">
              <div v-for="item in subscriptionDigest" :key="item" class="digest-item">{{ item }}</div>
            </div>
            <p v-else class="empty-text">暂无内容</p>
          </article>
        </div>
      </section>

      <section v-show="currentTab === 'forecast'" class="view-shell">
        <div class="daily-grid">
          <article v-for="(day, index) in weatherData?.daily || []" :key="`${day.date}-${index}`" class="panel daily-card">
            <p>{{ index === 0 ? '今天' : day.date }}</p>
            <strong>{{ weatherIcon(day.textDay) }}</strong>
            <h4>{{ day.textDay }}</h4>
            <span>{{ day.tempMin }}° / {{ day.tempMax }}°</span>
            <small>降水 {{ day.pop }}%</small>
            <small>日出 {{ day.sunrise }}</small>
          </article>
        </div>
        <div class="cards two">
          <article class="panel"><h3>7日温度区间</h3><div id="forecastTempChart" class="chart"></div></article>
          <article class="panel"><h3>7日降水趋势</h3><div id="forecastRainChart" class="chart"></div></article>
        </div>
        <ForecastCorrectionPanel
          :loading="loadingForecastCorrection || trainingForecastModel"
          :data="forecastCorrection"
          @refresh="fetchForecastCorrection({ silent: false })"
          @train="trainForecastCorrectionModel"
        />
        <AlertIntelligencePanel
          :loading="loadingAlertIntel"
          :alerts="alertIntelRows"
          :stats="alertIntelStats"
          @refresh="refreshAlertIntelligence({ silent: false, forceRefresh: true })"
        />
      </section>

      <section v-show="currentTab === 'scene'" class="view-shell">
        <div class="cards three">
          <button
            v-for="scene in sceneRanking"
            :key="scene.key"
            class="panel scene-card"
            :class="{ active: selectedSceneKey === scene.key }"
            @click="selectedSceneKey = scene.key"
          >
            <p>{{ scene.name }}</p>
            <h3>{{ scene.score }}</h3>
            <span>{{ scene.level || scene.tag }}</span>
          </button>
        </div>
        <div class="cards two">
          <article class="panel">
            <div class="section-head"><h3>{{ selectedScene?.name || '场景评分' }}</h3></div>
            <div id="sceneRadar" class="chart"></div>
          </article>
          <article class="panel">
            <div class="section-head"><h3>评分解释</h3><span v-if="loadingScoreExplain" class="tag">加载中</span></div>
            <div id="scoreExplainChart" class="chart"></div>
            <p class="summary-text">{{ selectedScoreExplain?.summary || '' }}</p>
            <div v-if="selectedScoreExplain?.penalty_reasons?.length" class="digest-list">
              <div v-for="item in selectedScoreExplain.penalty_reasons" :key="item.factor + item.reason" class="digest-item">{{ item.reason }}</div>
            </div>
          </article>
        </div>
        <div class="cards two">
          <article class="panel">
            <div class="section-head"><h3>最佳时间段推荐</h3><span v-if="loadingBestHours" class="tag">计算中</span></div>
            <div class="quick-cities">
              <button
                v-for="item in BEST_HOUR_SCENES"
                :key="item.key"
                class="quick-pill"
                :class="{ active: selectedBestHourScene === item.key }"
                @click="selectedBestHourScene = item.key"
              >
                {{ item.label }}
              </button>
            </div>
            <div id="bestHoursChart" class="chart"></div>
            <div v-if="selectedBestHourDetail" class="compare-kpis">
              <div class="compare-kpi highlight">
                <p>最佳时间窗</p>
                <strong>{{ selectedBestHourDetail.best_window?.start || '--:--' }} - {{ selectedBestHourDetail.best_window?.end || '--:--' }}</strong>
                <span>{{ selectedBestHourDetail.best_window?.reason }}</span>
              </div>
              <div class="compare-kpi">
                <p>避开时段</p>
                <strong>{{ selectedBestHourDetail.avoid_window?.start || '--:--' }} - {{ selectedBestHourDetail.avoid_window?.end || '--:--' }}</strong>
                <span>{{ selectedBestHourDetail.avoid_window?.reason }}</span>
              </div>
            </div>
          </article>
          <PersonalizedModelPanel
            :loading="loadingPersonalizedMetrics || trainingPersonalizedModel"
            :scene="selectedPersonalizedScene"
            :metrics="personalizedMetrics"
            @train="trainPersonalizedModel"
          />
        </div>
      </section>

      <section v-show="currentTab === 'map'" class="view-shell">
        <div class="cards two">
          <article class="panel wide-panel">
            <div class="section-head"><h3>全国城市天气地图</h3><span v-if="loadingMap" class="tag">加载中</span></div>
            <div id="weatherMap" class="chart map-chart"></div>
          </article>
          <article class="panel">
            <div class="section-head"><h3>地图交互详情</h3></div>
            <div class="compare-kpis">
              <div class="compare-kpi highlight">
                <p>城市</p>
                <strong>{{ selectedMapPoint?.name || weatherData?.city || city }}</strong>
                <span>{{ selectedMapPoint?.weather || weatherData?.weather || '--' }}</span>
              </div>
              <div class="compare-kpi">
                <p>温度</p>
                <strong>{{ selectedMapPoint?.temperature ?? weatherData?.temperature ?? '--' }}°C</strong>
                <span>悬停城市后自动更新</span>
              </div>
            </div>
          </article>
        </div>
      </section>

      <section v-show="currentTab === 'insights'" class="view-shell">
        <div class="search-row compact">
          <select v-model="insightsDays" class="input" @change="fetchInsights()">
            <option v-for="day in INSIGHT_WINDOWS" :key="day" :value="day">最近 {{ day }} 天</option>
          </select>
          <input v-model="insightCompareCityA" class="input" placeholder="城市 A" @keyup.enter="fetchInsightComparison">
          <input v-model="insightCompareCityB" class="input" placeholder="城市 B" @keyup.enter="fetchInsightComparison">
          <button class="btn" :disabled="loadingInsightCompare" @click="fetchInsightComparison">{{ loadingInsightCompare ? '对比中...' : '历史对比' }}</button>
        </div>

        <div class="compare-kpis">
          <div class="compare-kpi"><p>查询记录</p><strong>{{ overview?.summary?.queryCount || 0 }}</strong></div>
          <div class="compare-kpi"><p>覆盖城市</p><strong>{{ overview?.summary?.cityCount || 0 }}</strong></div>
          <div class="compare-kpi highlight"><p>统计窗口</p><strong>{{ insightsDays }} 天</strong></div>
        </div>

        <div class="cards three">
          <article class="panel"><h3>天气类型分布</h3><div id="insightWeatherPie" class="chart"></div></article>
          <article class="panel"><h3>热门城市</h3><div id="insightCityBar" class="chart"></div></article>
          <article class="panel"><h3>查询热力</h3><div id="insightHourHeat" class="chart"></div></article>
        </div>

        <div class="cards two">
          <article class="panel"><h3>双城市温度对比</h3><div id="insightCompareTemp" class="chart"></div></article>
          <article class="panel"><h3>历史同期差异</h3><div id="insightCompareGap" class="chart"></div></article>
        </div>

        <div class="cards two">
          <article class="panel"><h3>预报准确性评估</h3><div id="forecastEvalHorizonChart" class="chart"></div></article>
          <article class="panel"><h3>城市误差对比</h3><div id="forecastEvalCityChart" class="chart"></div></article>
        </div>

        <article class="panel"><h3>历史趋势</h3><div id="historyTrendChart" class="chart"></div></article>

        <HistoryLibraryPanel
          :loading="loadingHistoryLibrary"
          :syncing="syncingHistoryLibrary"
          :overview="historyLibraryOverview"
          :city-analysis="historyCityAnalysis"
          :city="weatherData?.city || city"
          :days="Number(insightsDays)"
          @refresh="fetchHistoryLibrary({ silent: false })"
          @sync="syncHistoryLibrary()"
        />

        <AnomalyAnalysisPanel
          :loading="loadingAnomaly"
          :data="anomalyData"
          @refresh="fetchAnomalyData({ silent: false })"
        />
      </section>

      <section v-show="currentTab === 'user'" class="view-shell">
        <div class="cards two">
          <article class="panel">
            <div class="section-head"><h3>账号</h3></div>
            <template v-if="!user">
              <div class="tabs compact-tabs">
                <button class="tab" :class="{ active: authMode === 'login' }" @click="authMode = 'login'">登录</button>
                <button class="tab" :class="{ active: authMode === 'register' }" @click="authMode = 'register'">注册</button>
              </div>
              <input v-if="authMode === 'register'" v-model="authForm.username" class="input" placeholder="用户名">
              <input v-model="authForm.email" class="input" placeholder="邮箱">
              <input v-model="authForm.password" class="input" type="password" placeholder="密码">
              <div class="actions">
                <button v-if="authMode === 'login'" class="btn" @click="loginUser">登录</button>
                <button v-else class="btn" @click="registerUser">注册</button>
                <button class="ghost-btn" @click="loginAsDemo">演示账号</button>
              </div>
            </template>
            <template v-else>
              <div class="compare-kpis">
                <div class="compare-kpi highlight"><p>用户名</p><strong>{{ user.username }}</strong><span>{{ user.email }}</span></div>
                <div class="compare-kpi"><p>反馈条数</p><strong>{{ feedbackRows.length }}</strong><span>{{ feedbackNarrative }}</span></div>
              </div>
              <div class="actions">
                <button class="btn danger" @click="logoutUser">退出登录</button>
              </div>
            </template>
          </article>

          <article class="panel">
            <div class="section-head"><h3>个性化评分设置</h3></div>
            <div class="quick-cities">
              <button v-for="preset in presets" :key="preset.key" class="quick-pill" :class="{ active: activePreset === preset.key }" @click="applyPreset(preset.key)">{{ preset.label }}</button>
            </div>
            <div class="profile-list compact-list">
              <div class="profile-pill">运动权重 {{ scoringPrefs.sceneWeights.sport.toFixed(1) }}</div>
              <div class="profile-pill">洗车权重 {{ scoringPrefs.sceneWeights.carWash.toFixed(1) }}</div>
              <div class="profile-pill">穿衣权重 {{ scoringPrefs.sceneWeights.dressing.toFixed(1) }}</div>
              <div class="profile-pill">垂钓权重 {{ scoringPrefs.sceneWeights.fishing.toFixed(1) }}</div>
              <div class="profile-pill">舒适温区 {{ scoringPrefs.comfortTemp.min }} - {{ scoringPrefs.comfortTemp.max }}°C</div>
            </div>
            <div class="actions">
              <button class="btn" :disabled="savingScorePrefs || loadingScorePrefs" @click="saveScoringPreferences">{{ savingScorePrefs ? '保存中...' : '保存评分设置' }}</button>
              <button class="ghost-btn" @click="saveCityProfile">保存到当前城市</button>
            </div>
          </article>
        </div>

        <div class="cards two">
          <article class="panel">
            <div class="section-head"><h3>反馈闭环</h3></div>
            <div class="profile-list compact-list">
              <div class="profile-pill" v-for="[label, count] in feedbackSummaryList" :key="label">{{ label }}：{{ count }}</div>
            </div>
            <div class="search-row compact">
              <select v-model="feedbackForm.kind" class="input">
                <option v-for="item in FEEDBACK_KIND_OPTIONS" :key="item.value" :value="item.value">{{ item.label }}</option>
              </select>
              <select v-if="feedbackForm.kind === 'scene'" v-model="feedbackForm.sceneType" class="input">
                <option v-for="scene in weatherData?.scenes || []" :key="scene.key" :value="scene.key">{{ scene.name }}</option>
              </select>
              <select v-model="feedbackForm.label" class="input">
                <option v-for="label in activeFeedbackLabels" :key="label" :value="label">{{ label }}</option>
              </select>
              <select v-model="feedbackForm.score" class="input">
                <option v-for="score in [1,2,3,4,5]" :key="score" :value="score">{{ score }} 分</option>
              </select>
            </div>
            <select v-model="feedbackForm.reason" class="input">
              <option v-for="reason in (feedbackForm.kind === 'daily_review' ? DAILY_FEEDBACK_REASONS : FEEDBACK_LABELS)" :key="reason" :value="reason">{{ reason }}</option>
            </select>
            <textarea v-model="feedbackForm.text" class="input feedback-textarea" placeholder="补充反馈，可选"></textarea>
            <div class="actions">
              <button class="btn" :disabled="submittingFeedback || !currentEmail()" @click="submitFeedback">{{ submittingFeedback ? '提交中...' : '提交反馈' }}</button>
            </div>
          </article>

          <article class="panel">
            <div class="section-head"><h3>反馈统计</h3></div>
            <div class="cards two inner-grid">
              <div id="feedbackStatsChart" class="chart"></div>
              <div id="feedbackEffectChart" class="chart"></div>
            </div>
            <p class="summary-text">{{ feedbackNarrative }}</p>
          </article>
        </div>

        <ModelCenterPanel :loading="loadingRuntimeStatus" :jobs-status="jobsStatus" :models-status="modelsStatus" />
      </section>
    </main>
  </div>
</template>
<style>
:root { --ink: #16334c; --muted: #5f7a94; --line: rgba(28, 70, 107, 0.12); --surface: rgba(255,255,255,0.9); --accent: #2684ff; --accent-soft: rgba(38,132,255,0.12); --danger: #d95b52; }
* { box-sizing: border-box; }
body { margin: 0; color: var(--ink); font-family: 'Microsoft YaHei', 'PingFang SC', sans-serif; }
.bg, .grid { position: fixed; inset: 0; }
.bg { z-index: -2; background: radial-gradient(circle at 10% 0%, rgba(90,175,255,.3), transparent 35%), radial-gradient(circle at 88% 100%, rgba(89,206,170,.24), transparent 30%), linear-gradient(160deg, #f4fbff 0%, #e8f4ff 52%, #fbfdff 100%); }
.grid { z-index: -1; background-image: linear-gradient(rgba(38,132,255,.05) 1px, transparent 1px), linear-gradient(90deg, rgba(38,132,255,.05) 1px, transparent 1px); background-size: 34px 34px; }
.app { width: min(1440px, calc(100vw - 24px)); margin: 12px auto 28px; }
.app.tone-sun { --accent: #ef7d2d; --accent-soft: rgba(239,125,45,.12); }
.app.tone-rain { --accent: #2684ff; --accent-soft: rgba(38,132,255,.12); }
.app.tone-snow { --accent: #5ca9c7; --accent-soft: rgba(92,169,199,.12); }
.app.tone-cloud { --accent: #2f93a7; --accent-soft: rgba(47,147,167,.12); }
.panel { padding: 18px; border: 1px solid var(--line); border-radius: 22px; background: var(--surface); backdrop-filter: blur(12px); box-shadow: 0 18px 40px rgba(27,77,113,.08); transition: transform .2s ease, box-shadow .2s ease; }
.panel:hover { transform: translateY(-2px); box-shadow: 0 22px 42px rgba(27,77,113,.1); }
.topbar { display: flex; justify-content: space-between; gap: 16px; align-items: flex-start; }
.topbar h1 { margin: 6px 0 8px; font-size: 32px; line-height: 1.1; }
.summary-text, .hero-meta, .metric span, .mini-card span, .mini-card small, .empty-text, .digest-item, .timeline-item span, .timeline-item small, .daily-card span, .daily-card small { color: var(--muted); line-height: 1.7; }
.chips { display: flex; gap: 8px; flex-wrap: wrap; justify-content: flex-end; }
.chip { display: inline-flex; align-items: center; min-height: 36px; padding: 0 14px; border-radius: 999px; border: 1px solid var(--line); background: rgba(255,255,255,.78); font-size: 12px; font-weight: 700; }
.chip.strong, .tag { color: var(--accent); background: var(--accent-soft); border-color: transparent; }
.tabs { margin-top: 12px; display: grid; grid-template-columns: repeat(6, minmax(0, 1fr)); gap: 10px; }
.tab { border: 1px solid var(--line); border-radius: 16px; background: rgba(255,255,255,.96); color: #355471; padding: 12px 10px; font-size: 14px; font-weight: 700; cursor: pointer; }
.tab.active { color: #fff; border-color: transparent; background: linear-gradient(135deg, var(--accent), #58b2ff); }
.search-panel { margin-top: 12px; display: grid; gap: 12px; }
.search-row { display: grid; grid-template-columns: 1fr 160px; gap: 10px; }
.search-row.compact { grid-template-columns: 1fr 170px; }
.quick-cities { display: flex; gap: 8px; flex-wrap: wrap; }
.quick-pill { border: 1px solid var(--line); background: rgba(255,255,255,.8); color: #45627d; border-radius: 999px; padding: 8px 12px; font-size: 12px; font-weight: 700; cursor: pointer; }
.quick-pill.active { color: #fff; background: linear-gradient(135deg, var(--accent), #58b2ff); border-color: transparent; }
.input { width: 100%; min-height: 46px; border-radius: 16px; border: 1px solid var(--line); background: rgba(255,255,255,.96); padding: 0 14px; font-size: 14px; color: var(--ink); }
.btn { min-height: 46px; border: none; border-radius: 16px; padding: 0 16px; color: #fff; font-size: 14px; font-weight: 700; cursor: pointer; background: linear-gradient(135deg, var(--accent), #58b2ff); }
.btn:disabled { opacity: .65; cursor: not-allowed; }
.btn.ghost { color: #355471; background: #eaf4ff; }
.btn.danger { background: linear-gradient(135deg, var(--danger), #ef8a80); }
.alert-banner, .notice { margin-top: 12px; border-radius: 16px; padding: 12px 14px; }
.banner-info, .notice-info { background: #dff0ff; color: #23506f; }
.banner-watch { background: #fff3dd; color: #7d4a0d; }
.banner-warning, .notice-error { background: #ffe5e1; color: #8d2f29; }
.notice-success { background: #dbf4eb; color: #0f6049; }
.content { margin-top: 12px; }
.view-shell { animation: fadeUp .35s ease; }
.hero, .cards, .daily-grid, .scene-grid, .map-grid, .user-grid { display: grid; gap: 12px; }
.hero { grid-template-columns: 1.5fr repeat(3, minmax(0, 1fr)); }
.hero-main h2 { margin: 8px 0 4px; font-size: 62px; line-height: 1; }
.hero-head { display: flex; justify-content: space-between; gap: 12px; }
.score-box { min-width: 120px; display: grid; place-items: center; padding: 14px; border-radius: 22px; background: rgba(255,255,255,.78); border: 1px solid rgba(38,132,255,.14); }
.score-box strong { font-size: 34px; line-height: 1; }
.score-box span, .metric p, .mini-card p, .compare-box p { color: var(--muted); font-size: 13px; }
.metric h3, .mini-card h3 { margin: 8px 0 4px; font-size: 34px; }
.cards { margin-top: 12px; }
.cards.two { grid-template-columns: repeat(2, minmax(0, 1fr)); }
.cards.three { grid-template-columns: repeat(3, minmax(0, 1fr)); }
.chart { height: 290px; }
.map-chart { height: 620px; }
.history-chart { height: 320px; }
.section-head { display: flex; align-items: center; justify-content: space-between; gap: 10px; margin-bottom: 10px; }
.section-head h3, .panel h3 { margin: 0; font-size: 20px; }
.tag { display: inline-flex; align-items: center; min-height: 30px; padding: 0 12px; border-radius: 999px; font-size: 12px; font-weight: 700; }
.timeline { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 10px; }
.timeline-item, .preset-item, .recommend-item, .scene-card, .profile-pill { border: 1px solid var(--line); border-radius: 16px; background: rgba(255,255,255,.8); padding: 12px; }
.timeline-item.good { background: rgba(232,248,241,.9); }
.timeline-item.bad { background: rgba(255,245,230,.9); }
.timeline-item b, .timeline-item span, .timeline-item small { display: block; }
.tips, .info-list, .preset-list, .recommend-list, .digest-list, .profile-list { display: grid; gap: 10px; }
.tips { grid-template-columns: repeat(3, minmax(0, 1fr)); margin-top: 12px; }
.tip { display: inline-flex; align-items: center; min-height: 40px; padding: 0 12px; border-radius: 14px; background: rgba(255,255,255,.82); border: 1px solid var(--line); font-size: 12px; font-weight: 700; color: #355471; }
.compare-box { margin-top: 16px; display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 12px; align-items: center; }
.compare-box strong, .compare-box h4 { font-size: 28px; margin: 6px 0 0; display: block; }
.compare-box .diff { text-align: center; }
.compare-toolbar { display: grid; grid-template-columns: 1fr 1fr 160px; gap: 10px; margin-bottom: 10px; }
.compare-kpis { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 12px; margin: 14px 0 8px; }
.compare-kpi { padding: 14px; border-radius: 18px; border: 1px solid var(--line); background: rgba(255,255,255,.82); }
.compare-kpi p, .compare-kpi span { margin: 0; color: var(--muted); }
.compare-kpi strong { display: block; margin: 8px 0 6px; font-size: 30px; line-height: 1; }
.compare-kpi.highlight { background: linear-gradient(135deg, rgba(38,132,255,.12), rgba(88,178,255,.08)); border-color: rgba(38,132,255,.22); }
.daily-grid { grid-template-columns: repeat(7, minmax(0, 1fr)); }
.daily-card { text-align: center; }
.daily-card strong { display: block; font-size: 26px; margin: 8px 0 6px; }
.daily-card p, .daily-card h4, .daily-card span, .daily-card small { margin: 0; display: block; }
.info-list span { min-height: 44px; display: flex; align-items: center; padding: 0 12px; border-radius: 14px; background: rgba(255,255,255,.82); border: 1px solid var(--line); }
.preset-list, .recommend-list, .scene-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }
.preset-item, .recommend-item, .scene-card { text-align: left; cursor: pointer; }
.preset-item.active, .recommend-item.active, .scene-card.active { background: rgba(234,244,255,.9); border-color: rgba(38,132,255,.26); }
.preset-item strong, .recommend-item strong, .scene-top strong { display: block; font-size: 16px; }
.preset-item span, .recommend-item p, .scene-card p { color: var(--muted); font-size: 12px; line-height: 1.7; }
.recommend-item, .scene-top { display: flex; align-items: center; justify-content: space-between; gap: 10px; }
.scene-switcher { margin-bottom: 12px; }
.map-grid { grid-template-columns: minmax(0, 1.6fr) minmax(300px, .6fr); }
.map-side { min-height: 620px; }
.map-detail { min-height: 460px; display: grid; place-content: center; text-align: center; gap: 8px; }
.map-detail h2 { margin: 0; font-size: 40px; }
.map-detail strong { font-size: 50px; }
.toolbar { display: flex; align-items: center; justify-content: space-between; gap: 10px; margin-bottom: 12px; }
.toolbar label { display: inline-flex; align-items: center; gap: 8px; font-weight: 700; color: #355471; }
.toolbar select { min-height: 42px; border-radius: 14px; border: 1px solid var(--line); padding: 0 12px; background: rgba(255,255,255,.9); }
.user-grid { grid-template-columns: 340px 1fr; }
.auth-card { display: grid; gap: 10px; align-content: start; }
.switch { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 10px; }
.check { display: flex; align-items: center; gap: 10px; min-height: 44px; padding: 0 12px; border-radius: 14px; background: rgba(255,255,255,.82); border: 1px solid var(--line); color: #355471; font-size: 13px; font-weight: 700; }
.score-card, .history-card { grid-column: 1 / -1; }
.score-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 12px; margin: 12px 0; }
.score-grid label { display: block; padding: 12px; border-radius: 16px; background: rgba(255,255,255,.82); border: 1px solid var(--line); color: #355471; font-size: 13px; font-weight: 700; }
.score-grid input[type='range'] { width: 100%; margin-top: 8px; }
.actions { display: flex; gap: 10px; flex-wrap: wrap; }
.profile-list { margin-top: 12px; grid-template-columns: repeat(auto-fill, minmax(180px, 1fr)); }
.profile-pill { display: flex; align-items: center; justify-content: space-between; gap: 8px; min-height: 44px; }
.profile-pill button { border: none; background: transparent; color: #355471; font-weight: 700; cursor: pointer; }
.compact-list { grid-template-columns: repeat(auto-fill, minmax(220px, 1fr)); }
.feedback-pill { justify-content: flex-start; }
.feedback-form { display: grid; grid-template-columns: 1fr 1fr 160px; gap: 10px; margin: 12px 0; }
.feedback-textarea { min-height: 108px; padding: 12px 14px; resize: vertical; }
.remove { color: #a94b44; cursor: pointer; font-size: 18px; line-height: 1; }
.history-filter { display: grid; grid-template-columns: 1.1fr repeat(3, 170px) 150px; gap: 10px; margin-bottom: 10px; }
.table-wrap { overflow: auto; border: 1px solid var(--line); border-radius: 16px; background: rgba(255,255,255,.84); }
table { width: 100%; border-collapse: collapse; }
th, td { padding: 10px 12px; border-bottom: 1px solid rgba(28,70,107,.08); font-size: 12px; text-align: left; white-space: nowrap; }
th { background: #f3f8ff; color: #31516d; }
.empty { text-align: center; color: var(--muted); padding: 18px 12px; }
.digest-item { padding: 12px 14px; border-radius: 14px; background: rgba(255,255,255,.82); border: 1px solid var(--line); }
@keyframes fadeUp { from { opacity: 0; transform: translateY(8px); } to { opacity: 1; transform: translateY(0); } }
@media (max-width: 1320px) {
  .tabs { grid-template-columns: repeat(3, minmax(0, 1fr)); }
  .hero, .cards.three, .daily-grid, .map-grid, .user-grid, .history-filter, .score-grid, .feedback-form { grid-template-columns: 1fr; }
  .cards.two, .timeline, .preset-list, .recommend-list, .scene-grid, .tips, .compare-kpis { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .compare-toolbar { grid-template-columns: 1fr 1fr; }
}
@media (max-width: 900px) {
  .app { width: calc(100vw - 16px); margin: 8px auto 20px; }
  .topbar, .search-row, .search-row.compact, .cards.two, .cards.three, .timeline, .preset-list, .recommend-list, .scene-grid, .tips, .profile-list, .compare-toolbar, .compare-kpis { display: grid; grid-template-columns: 1fr; }
  .map-chart { height: 460px; }
  .hero-main h2 { font-size: 52px; }
}
</style>








