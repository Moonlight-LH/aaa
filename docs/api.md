# API 说明

## 健康检查
- `GET /api/health`

## 天气查询
- `GET /api/weather?location=北京&user_email=demo@example.com`
  返回内容包括：
  - 实时天气
  - 24 小时天气
  - 7 日天气
  - AQI
  - 场景评分与综合评分
  - 预警横幅 `alerts`
  - 天气总结 `summaryText`
  - 多源对比 `compare`
  - 天文信息 `astro`
  - 出行时间轴 `travelTimeline`

- `GET /api/map_data`
  返回主要城市地图温度点位数据。

- `GET /api/cities?keyword=北&limit=10`
  返回城市候选列表。

## 历史与统计
- `GET /api/history?city=北京&date=2026-03-25&email=demo@example.com`
- `GET /api/history?city=北京&date_from=2026-03-20&date_to=2026-03-25`
  返回：
  - 历史列表 `rows`
  - 日期趋势 `trend`

- `GET /api/insights/overview?days=30&email=demo@example.com`
  返回：
  - 概览统计 `summary`
  - 天气类型分布 `weatherTags`
  - 热门城市 `topCity`
  - 统计报告 `report`

## 认证
- `POST /api/auth/register`
- `POST /api/auth/login`
- `GET /api/auth/profile?email=demo@example.com`
- `PUT /api/auth/profile`

## 个性化评分
- `GET /api/scoring/preferences?email=demo@example.com`
- `PUT /api/scoring/preferences`

请求体示例：
```json
{
  "email": "demo@example.com",
  "preferences": {
    "sceneWeights": {
      "sport": 1.4,
      "carWash": 0.8,
      "dressing": 1.2,
      "fishing": 1.0
    },
    "sensitivity": {
      "rain": 1.6,
      "heat": 1.2,
      "cold": 1.0,
      "wind": 1.3,
      "humidity": 1.1
    },
    "comfortTemp": {
      "min": 17,
      "max": 26
    }
  }
}
```
