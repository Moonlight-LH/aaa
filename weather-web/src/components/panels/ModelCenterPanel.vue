<template>
  <article class="panel-card">
    <div class="head">
      <div>
        <h3>模型与任务中心</h3>
        <p>统一查看训练结果、模型版本和调度状态。</p>
      </div>
      <span class="badge">{{ loading ? '同步中' : '已同步' }}</span>
    </div>

    <div class="cards">
      <div class="card">
        <span>调度状态</span>
        <strong>{{ jobsStatus?.running ? '运行中' : '未运行' }}</strong>
      </div>
      <div class="card">
        <span>任务数</span>
        <strong>{{ jobsStatus?.jobs?.length || 0 }}</strong>
      </div>
      <div class="card">
        <span>模型数</span>
        <strong>{{ modelsStatus?.count || 0 }}</strong>
      </div>
    </div>

    <div class="list" v-if="modelsStatus?.models?.length">
      <div v-for="item in modelsStatus.models" :key="`${item.model_name}-${item.target_name}-${item.user_email}`" class="list-item">
        <strong>{{ item.model_name }} v{{ item.model_version }}</strong>
        <span>{{ item.target_name }} · {{ item.user_email || 'global' }} · 样本 {{ item.sample_count }}</span>
        <small>{{ item.trained_at }}</small>
      </div>
    </div>

    <div class="list" v-if="jobsStatus?.latestRuns?.length">
      <div v-for="item in jobsStatus.latestRuns" :key="`${item.job_name}-${item.finished_at}`" class="list-item">
        <strong>{{ item.job_name }}</strong>
        <span>{{ item.status }} · {{ item.finished_at }}</span>
        <small v-if="item.error_message">{{ item.error_message }}</small>
      </div>
    </div>
  </article>
</template>

<script setup>
defineProps({
  loading: { type: Boolean, default: false },
  jobsStatus: { type: Object, default: null },
  modelsStatus: { type: Object, default: null }
})
</script>

<style scoped>
.panel-card { padding: 18px; border-radius: 22px; border: 1px solid rgba(28,70,107,.12); background: rgba(255,255,255,.9); box-shadow: 0 18px 40px rgba(27,77,113,.08); }
.head { display: flex; align-items: flex-start; justify-content: space-between; gap: 12px; }
.head h3 { margin: 0; font-size: 20px; color: #16334c; }
.head p, .list-item span, .list-item small { color: #5f7a94; line-height: 1.7; }
.badge { display: inline-flex; align-items: center; min-height: 30px; padding: 0 12px; border-radius: 999px; font-size: 12px; font-weight: 700; color: #2684ff; background: rgba(38,132,255,.12); }
.cards { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 12px; margin: 14px 0; }
.card { padding: 14px; border-radius: 18px; border: 1px solid rgba(28,70,107,.12); background: rgba(255,255,255,.82); }
.card span { color: #5f7a94; }
.card strong { display: block; margin-top: 8px; font-size: 30px; color: #16334c; }
.list { display: grid; gap: 10px; margin-top: 12px; }
.list-item { padding: 12px 14px; border-radius: 14px; background: rgba(255,255,255,.82); border: 1px solid rgba(28,70,107,.12); }
</style>

