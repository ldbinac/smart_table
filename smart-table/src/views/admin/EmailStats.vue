<template>
  <div class="email-stats-page">
    <div class="page-header">
      <h1 class="page-title">{{ t('admin.emailStats.title') }}</h1>
      <p class="page-description">{{ t('admin.emailStats.desc') }}</p>
    </div>

    <div v-loading="loading" class="page-content">
      <!-- 概览卡片 -->
      <el-row :gutter="16" class="stats-overview">
        <el-col :span="6">
          <el-card>
            <div class="stat-item">
              <div class="stat-value">{{ stats.total_emails || 0 }}</div>
              <div class="stat-label">{{ t('admin.emailStats.statTotal') }}</div>
            </div>
          </el-card>
        </el-col>
        <el-col :span="6">
          <el-card>
            <div class="stat-item">
              <div class="stat-value success">{{ stats.sent_count || 0 }}</div>
              <div class="stat-label">{{ t('admin.emailStats.statSent') }}</div>
            </div>
          </el-card>
        </el-col>
        <el-col :span="6">
          <el-card>
            <div class="stat-item">
              <div class="stat-value danger">{{ stats.failed_count || 0 }}</div>
              <div class="stat-label">{{ t('admin.emailStats.statFailed') }}</div>
            </div>
          </el-card>
        </el-col>
        <el-col :span="6">
          <el-card>
            <div class="stat-item">
              <div class="stat-value">{{ stats.success_rate || 0 }}%</div>
              <div class="stat-label">{{ t('admin.emailStats.statSuccessRate') }}</div>
            </div>
          </el-card>
        </el-col>
      </el-row>

      <!-- 图表区域 -->
      <el-row :gutter="16" class="charts-row">
        <el-col :span="12">
          <el-card>
            <template #header>
              <div class="card-header">
                <span>{{ t('admin.emailStats.typeDistribution') }}</span>
              </div>
            </template>
            <div ref="typeChartRef" class="chart-container"></div>
          </el-card>
        </el-col>
        <el-col :span="12">
          <el-card>
            <template #header>
              <div class="card-header">
                <span>{{ t('admin.emailStats.statusDistribution') }}</span>
              </div>
            </template>
            <div ref="statusChartRef" class="chart-container"></div>
          </el-card>
        </el-col>
      </el-row>

      <!-- 模板统计表格 -->
      <el-card class="template-stats-card">
        <template #header>
          <div class="card-header">
            <span>{{ t('admin.emailStats.templateStatsTitle') }}</span>
          </div>
        </template>
        <el-table :data="stats.template_stats || []" stripe style="width: 100%">
          <el-table-column prop="template_key" :label="t('admin.emailStats.colTemplateKey')" min-width="150">
            <template #default="{ row }">
              {{ getTemplateName(row.template_key) }}
            </template>
          </el-table-column>
          <el-table-column prop="total" :label="t('admin.emailStats.colTotal')" width="120" align="center" />
          <el-table-column prop="sent" :label="t('admin.emailStats.colSent')" width="100" align="center">
            <template #default="{ row }">
              <span style="color: #67c23a">{{ row.sent }}</span>
            </template>
          </el-table-column>
          <el-table-column prop="failed" :label="t('admin.emailStats.colFailed')" width="100" align="center">
            <template #default="{ row }">
              <span style="color: #f56c6c">{{ row.failed }}</span>
            </template>
          </el-table-column>
          <el-table-column prop="success_rate" :label="t('admin.emailStats.colSuccessRate')" width="120" align="center">
            <template #default="{ row }">
              {{ row.success_rate }}%
            </template>
          </el-table-column>
        </el-table>
      </el-card>
    </div>
  </div>
</template>

<script setup lang="ts">
import { ref, onMounted, onUnmounted, nextTick } from 'vue'
import { useI18n } from 'vue-i18n'
import { ElMessage } from 'element-plus'
import * as echarts from 'echarts'
import { emailApiService } from '@/services/api/emailApiService'

defineOptions({ name: 'EmailStats' })

const { t } = useI18n()

interface TemplateStat {
  template_key: string
  total: number
  sent: number
  failed: number
  success_rate: number
}

interface EmailStats {
  total_emails: number
  sent_count: number
  failed_count: number
  pending_count: number
  retrying_count: number
  success_rate: number
  template_stats: TemplateStat[]
}

interface EmailTemplate {
  template_key: string
  name: string
}

const loading = ref(false)
const stats = ref<EmailStats>({
  total_emails: 0,
  sent_count: 0,
  failed_count: 0,
  pending_count: 0,
  retrying_count: 0,
  success_rate: 0,
  template_stats: []
})
const templates = ref<EmailTemplate[]>([])

const typeChartRef = ref<HTMLElement>()
const statusChartRef = ref<HTMLElement>()
let typeChart: echarts.ECharts | null = null
let statusChart: echarts.ECharts | null = null

const getTemplateName = (templateKey: string | undefined) => {
  if (!templateKey) return '-'
  const template = templates.value.find(t => t.template_key === templateKey)
  return template?.name || templateKey
}

const fetchTemplates = async () => {
  try {
    const response = await emailApiService.getTemplates()
    templates.value = response.data || []
  } catch (error) {
    console.error('获取模板列表失败:', error)
  }
}

const fetchStats = async () => {
  loading.value = true
  try {
    const data = await emailApiService.getStats()

    if (data) {
      // 转换后端数据结构到前端数据结构
      const statsData = (data as any).data || data;
      stats.value = {
        total_emails: statsData.total || 0,
        sent_count: statsData.sent || 0,
        failed_count: statsData.failed || 0,
        pending_count: statsData.pending || 0,
        retrying_count: statsData.retrying || 0,
        success_rate: statsData.success_rate || 0,
        // 将 by_template 对象转换为数组
        template_stats: statsData.by_template ? Object.entries(statsData.by_template).map(([key, value]: [string, any]) => ({
          template_key: key,
          total: value.total || 0,
          sent: value.sent || 0,
          failed: value.failed || 0,
          success_rate: value.total > 0 ? Math.round((value.sent / value.total) * 100) : 0
        })) : []
      }
    }

    await nextTick()
    initCharts()
  } catch (error) {
    console.error('获取邮件统计失败:', error)
    ElMessage.error(t('admin.emailStats.fetchFailed'))
  } finally {
    loading.value = false
  }
}

const initCharts = () => {
  // 邮件类型分布图
  if (typeChartRef.value) {
    if (typeChart) {
      typeChart.dispose()
    }
    typeChart = echarts.init(typeChartRef.value)
    
    const typeData = stats.value.template_stats?.map(stat => ({
      name: getTemplateName(stat.template_key),
      value: stat.total
    })) || []
    
    typeChart.setOption({
      tooltip: {
        trigger: 'item',
        formatter: '{b}: {c} ({d}%)'
      },
      legend: {
        orient: 'vertical',
        left: 'left',
        top: 'center'
      },
      series: [{
        type: 'pie',
        radius: ['40%', '70%'],
        avoidLabelOverlap: false,
        itemStyle: {
          borderRadius: 10,
          borderColor: '#fff',
          borderWidth: 2
        },
        label: {
          show: false,
          position: 'center'
        },
        emphasis: {
          label: {
            show: true,
            fontSize: 18,
            fontWeight: 'bold'
          }
        },
        labelLine: {
          show: false
        },
        data: typeData
      }]
    })
  }
  
  // 发送状态分布图
  if (statusChartRef.value) {
    if (statusChart) {
      statusChart.dispose()
    }
    statusChart = echarts.init(statusChartRef.value)
    
    statusChart.setOption({
      tooltip: {
        trigger: 'item',
        formatter: '{b}: {c} ({d}%)'
      },
      legend: {
        orient: 'vertical',
        left: 'left',
        top: 'center'
      },
      series: [{
        type: 'pie',
        radius: '70%',
        data: [
          { value: stats.value.sent_count, name: t('admin.statusSent'), itemStyle: { color: '#67c23a' } },
          { value: stats.value.failed_count, name: t('admin.statusFailed'), itemStyle: { color: '#f56c6c' } },
          { value: stats.value.pending_count, name: t('admin.statusPending'), itemStyle: { color: '#909399' } },
          { value: stats.value.retrying_count, name: t('admin.statusRetrying'), itemStyle: { color: '#e6a23c' } }
        ].filter(item => item.value > 0),
        emphasis: {
          itemStyle: {
            shadowBlur: 10,
            shadowOffsetX: 0,
            shadowColor: 'rgba(0, 0, 0, 0.5)'
          }
        }
      }]
    })
  }
}

// 监听窗口大小变化
const handleResize = () => {
  typeChart?.resize()
  statusChart?.resize()
}

onMounted(() => {
  fetchTemplates()
  fetchStats()
  window.addEventListener('resize', handleResize)
})

onUnmounted(() => {
  window.removeEventListener('resize', handleResize)
})
</script>

<style scoped lang="scss">
.email-stats-page {
  padding: 24px;
  height: calc(100vh - 48px);
  overflow-y: auto;

  .page-header {
    margin-bottom: 24px;

    .page-title {
      font-size: 24px;
      font-weight: 600;
      margin: 0 0 8px 0;
    }

    .page-description {
      color: #666;
      margin: 0;
    }
  }

  .stats-overview {
    margin-bottom: 24px;

    .stat-item {
      text-align: center;
      padding: 20px 0;

      .stat-value {
        font-size: 32px;
        font-weight: 600;
        color: #409eff;
        margin-bottom: 8px;

        &.success {
          color: #67c23a;
        }

        &.danger {
          color: #f56c6c;
        }
      }

      .stat-label {
        font-size: 14px;
        color: #666;
      }
    }
  }

  .charts-row {
    margin-bottom: 24px;

    .chart-container {
      height: 300px;
    }
  }

  .card-header {
    font-weight: 600;
  }

  .template-stats-card {
    margin-top: 24px;
  }
}
</style>
