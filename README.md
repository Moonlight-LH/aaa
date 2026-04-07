# 天气数据可视化分析系统
毕业设计增强版，技术栈为 `Flask + SQLite + Vue 3 + ECharts`。

## 快速开始
```bash
# 后端
pip install -r requirements.txt
python app.py

# 前端
cd weather-web
npm install
npm run dev
```

默认后端地址：`http://127.0.0.1:5000`

## 项目结构
```text
weather/
├─ app.py                        # 后端启动入口
├─ backend/
│  ├─ server.py                  # Flask 接口、天气聚合、历史统计
│  └─ scoring.py                 # 场景评分与个性化参数模型
├─ weather_app.db                # SQLite 数据库
├─ weather-web/
│  └─ src/
│     ├─ App.vue                 # 前端壳组件
│     └─ views/WeatherDashboard.vue
└─ docs/
   ├─ architecture.md
   ├─ api.md
   └─ scoring.md
```

## 当前亮点
- 顶部预警横幅：高温、降雨、大风、空气质量异常会直接提醒
- 实况对比：支持“实况 vs 昨日同期 vs 历史同期”
- 场景推荐：根据实时天气和个性化权重给出 TOP 3 场景
- 48 小时出行时间轴：按小时标注“最舒适时段 / 需注意时段”
- 地图交互增强：地图节点可点击，展示城市温度详情
- 历史查询增强：支持日期范围查询、趋势图、CSV / JSON 导出
- 多城市个性化方案：同一用户可保存不同城市的评分配置
- 订阅提醒演示：支持明早简报、降雨提醒、场景提醒

## 详细文档
- [架构说明](./docs/architecture.md)
- [接口说明](./docs/api.md)
- [评分模型说明](./docs/scoring.md)
