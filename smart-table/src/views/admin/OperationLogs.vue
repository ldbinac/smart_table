<template>
  <div class="operation-logs-page">
    <div class="page-header">
      <h1 class="page-title">{{ t('logs.title') }}</h1>
      <el-button type="success" @click="handleExport">
        <el-icon><Download /></el-icon>
        {{ t('logs.export') }}
      </el-button>
    </div>

    <div class="page-content">
      <el-card>
        <div class="filter-bar">
          <div class="filter-row">
            <el-input
              v-model="filters.user_id"
              :placeholder="t('logs.userIdPlaceholder')"
              clearable
              style="width: 200px"
              @clear="handleFilter" />

            <el-select
              v-model="filters.action"
              :placeholder="t('logs.action')"
              clearable
              style="width: 150px; margin-left: 12px"
              @change="handleFilter">
              <el-option v-for="option in actionOptions" :key="option.value" :label="option.label" :value="option.value" />
            </el-select>

            <el-select
              v-model="filters.entity_type"
              :placeholder="t('logs.target')"
              clearable
              style="width: 150px; margin-left: 12px"
              @change="handleFilter">
              <el-option v-for="option in entityOptions" :key="option.value" :label="option.label" :value="option.value" />
            </el-select>

            <el-date-picker
              v-model="dateRange"
              type="daterange"
              range-separator="~"
              :start-placeholder="t('logs.startDate')"
              :end-placeholder="t('logs.endDate')"
              style="margin-left: 12px"
              @change="handleFilter" />
          </div>
        </div>

        <div class="table-container">
          <el-table
            v-loading="loading"
            :data="logs"
            style="width: 100%"
            :default-sort="{ prop: 'created_at', order: 'descending' }"
            max-height="600px">
            <el-table-column :label="t('logs.userId')" width="180">
              <template #default="{ row }">
                {{ row.user?.name || row.user_id || '-' }}
              </template>
            </el-table-column>
            <el-table-column prop="action" :label="t('logs.action')" width="120">
              <template #default="{ row }">
                <el-tag :type="getActionTagType(row.action)">
                  {{ getActionLabel(row.action) }}
                </el-tag>
              </template>
            </el-table-column>
            <el-table-column prop="entity_type" :label="t('logs.target')" width="100">
              <template #default="{ row }">
                {{ getEntityTypeLabel(row.entity_type) }}
              </template>
            </el-table-column>
            <el-table-column :label="t('logs.entityId')" width="220">
              <template #default="{ row }">
                {{ row.entity_id || row.entity_key || '-' }}
              </template>
            </el-table-column>
            <el-table-column :label="t('logs.status')" width="90">
              <template #default="{ row }">
                <el-tag :type="row.status === 'failure' ? 'danger' : 'success'" size="small">
                  {{ row.status === 'failure' ? t('logs.failed') : t('logs.success') }}
                </el-tag>
              </template>
            </el-table-column>
            <el-table-column prop="ip_address" :label="t('logs.ip')" width="150" />
            <el-table-column
              prop="created_at"
              :label="t('logs.time')"
              width="180"
              sortable>
              <template #default="{ row }">
                {{ formatDate(row.created_at) }}
              </template>
            </el-table-column>
            <el-table-column :label="t('logs.actions')" width="100" fixed="right">
              <template #default="{ row }">
                <el-button
                  link
                  type="primary"
                  size="small"
                  @click="showDetail(row)">
                  {{ t('logs.detail') }}
                </el-button>
              </template>
            </el-table-column>
          </el-table>
        </div>

        <div class="pagination-container">
          <el-pagination
            v-model:current-page="currentPage"
            v-model:page-size="pageSize"
            :total="total"
            :page-sizes="[10, 20, 50, 100]"
            layout="total, sizes, prev, pager, next, jumper"
            @size-change="handleSizeChange"
            @current-change="handlePageChange" />
        </div>
      </el-card>
    </div>

    <!-- 日志详情对话框 -->
    <el-dialog destroy-on-close v-model="detailVisible" :title="t('logs.detailTitle')" width="800px" append-to-body>
      <el-descriptions :column="2" border v-if="selectedLog">
        <el-descriptions-item :label="t('logs.userId')">{{
          selectedLog.user_id
        }}</el-descriptions-item>
        <el-descriptions-item :label="t('logs.action')">
          <el-tag :type="getActionTagType(selectedLog.action)">
            {{ getActionLabel(selectedLog.action) }}
          </el-tag>
        </el-descriptions-item>
        <el-descriptions-item :label="t('logs.target')">
          {{ getEntityTypeLabel(selectedLog.entity_type) }}
        </el-descriptions-item>
        <el-descriptions-item :label="t('logs.entityId')">{{
          selectedLog.entity_id || '-'
        }}</el-descriptions-item>
        <el-descriptions-item :label="t('logs.entityKey')">{{
          selectedLog.entity_key || '-'
        }}</el-descriptions-item>
        <el-descriptions-item :label="t('logs.status')">{{
          selectedLog.status === 'failure' ? t('logs.failed') : t('logs.success')
        }}</el-descriptions-item>
        <el-descriptions-item :label="t('logs.ip')">{{
          selectedLog.ip_address
        }}</el-descriptions-item>
        <el-descriptions-item :label="t('logs.time')">
          {{ formatDate(selectedLog.created_at) }}
        </el-descriptions-item>
        <el-descriptions-item label="User Agent" :span="2">
          {{ selectedLog.user_agent }}
        </el-descriptions-item>
        <el-descriptions-item :label="t('logs.oldValue')" :span="2">
          <pre v-if="selectedLog.old_value" class="json-viewer">{{
            JSON.stringify(selectedLog.old_value, null, 2)
          }}</pre>
          <span v-else class="text-muted">{{ t('logs.none') }}</span>
        </el-descriptions-item>
        <el-descriptions-item :label="t('logs.newValue')" :span="2">
          <pre v-if="selectedLog.new_value" class="json-viewer">{{
            JSON.stringify(selectedLog.new_value, null, 2)
          }}</pre>
          <span v-else class="text-muted">{{ t('logs.none') }}</span>
        </el-descriptions-item>
      </el-descriptions>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
import { ref, reactive, computed, onMounted } from "vue";
import { Download } from "@element-plus/icons-vue";
import { ElMessage } from "element-plus";
import { useAdminStore } from "@/stores/adminStore";
import { useI18n } from "vue-i18n";

const { t } = useI18n();
const adminStore = useAdminStore();

const logs = computed(() => adminStore.operationLogs);
const loading = computed(() => adminStore.logLoading);
const logPagination = computed(() => adminStore.logPagination);

const currentPage = ref(1);
const pageSize = ref(10);
const total = computed(() => logPagination.value.total);

const detailVisible = ref(false);
const selectedLog = ref<any>(null);

const filters = reactive({
  user_id: "",
  action: "",
  entity_type: "",
  start_date: "",
  end_date: "",
});

const dateRange = ref<[Date, Date] | null>(null);

const actionOptions = computed(() => [
  { value: "create", label: t("logs.create") },
  { value: "update", label: t("logs.update") },
  { value: "delete", label: t("logs.delete") },
  { value: "enable", label: t("logs.enable") },
  { value: "disable", label: t("logs.disable") },
  { value: "install", label: t("logs.install") },
  { value: "uninstall", label: t("logs.uninstall") },
  { value: "duplicate", label: t("logs.duplicate") },
  { value: "import", label: t("logs.import") },
  { value: "export", label: t("logs.exportAction") },
  { value: "config_change", label: t("logs.configChange") },
  { value: "reset_password", label: t("logs.resetPassword") },
  { value: "reset_secret", label: t("logs.resetSecret") },
  { value: "revoke_tokens", label: t("logs.revokeTokens") },
  { value: "transfer", label: t("logs.transfer") },
  { value: "restore", label: t("logs.restore") },
  { value: "suspend", label: t("logs.suspend") },
  { value: "activate", label: t("logs.activate") },
]);

const entityOptions = computed(() => [
  { value: "user", label: t("logs.entityUser") },
  { value: "base", label: t("logs.entityBase") },
  { value: "base_member", label: t("logs.entityBaseMember") },
  { value: "table", label: t("logs.entityTable") },
  { value: "table_folder", label: t("logs.entityTableFolder") },
  { value: "field", label: t("logs.entityField") },
  { value: "record", label: t("logs.entityRecord") },
  { value: "view", label: t("logs.entityView") },
  { value: "dashboard", label: t("logs.entityDashboard") },
  { value: "widget", label: t("logs.entityWidget") },
  { value: "document", label: t("logs.entityDocument") },
  { value: "document_version", label: t("logs.entityDocumentVersion") },
  { value: "share", label: t("logs.entityShare") },
  { value: "table_share", label: t("logs.entityTableShare") },
  { value: "form_share", label: t("logs.entityFormShare") },
  { value: "config", label: t("logs.entityConfig") },
  { value: "email_template", label: t("logs.entityEmailTemplate") },
  { value: "plugin", label: t("logs.entityPlugin") },
  { value: "oauth_app", label: t("logs.entityOauthApp") },
]);

const getActionLabel = (action: string): string => {
  return actionOptions.value.find((item) => item.value === action)?.label || action;
};

const getActionTagType = (
  action: string,
): "success" | "warning" | "info" | "danger" | undefined => {
  const typeMap: Record<
    string,
    "success" | "warning" | "info" | "danger" | undefined
  > = {
    create: "success",
    install: "success",
    enable: "success",
    activate: "success",
    import: "success",
    restore: "success",
    update: "warning",
    config_change: "warning",
    duplicate: "warning",
    reorder: "warning",
    suspend: "warning",
    delete: "danger",
    uninstall: "danger",
    disable: "danger",
    revoke_tokens: "danger",
    reset_password: "info",
    reset_secret: "info",
  };
  return typeMap[action] || undefined;
};

const getEntityTypeLabel = (entityType: string): string => {
  return entityOptions.value.find((item) => item.value === entityType)?.label || entityType;
};

import { formatDateTime } from "@/utils/timezone";

const formatDate = (dateString: string): string => {
  if (!dateString) return "";
  return formatDateTime(dateString, "YYYY-MM-DD HH:mm:ss");
};

const fetchLogs = async () => {
  try {
    await adminStore.fetchOperationLogs({
      page: currentPage.value,
      pageSize: pageSize.value,
      userId: filters.user_id,
      action: filters.action,
      entityType: filters.entity_type,
      startDate: filters.start_date,
      endDate: filters.end_date,
    });
  } catch (error) {
    ElMessage.error(t("logs.fetchFailed"));
  }
};

const handleFilter = () => {
  if (dateRange.value && dateRange.value.length === 2) {
    filters.start_date = dateRange.value[0].toISOString();
    filters.end_date = dateRange.value[1].toISOString();
  } else {
    filters.start_date = "";
    filters.end_date = "";
  }
  currentPage.value = 1;
  fetchLogs();
};

const handleSizeChange = (size: number) => {
  pageSize.value = size;
  currentPage.value = 1;
  fetchLogs();
};

const handlePageChange = (page: number) => {
  currentPage.value = page;
  fetchLogs();
};

const showDetail = (log: any) => {
  selectedLog.value = log;
  detailVisible.value = true;
};

const handleExport = async () => {
  try {
    await adminStore.exportOperationLogs({
      userId: filters.user_id,
      action: filters.action,
      entityType: filters.entity_type,
      startDate: filters.start_date,
      endDate: filters.end_date,
    });
    ElMessage.success(t('admin.logExportSuccess'));
  } catch (error) {
    ElMessage.error(t('admin.logExportFailed'));
  }
};

onMounted(() => {
  fetchLogs();
});
</script>

<style scoped lang="scss">
.operation-logs-page {
  padding: 24px;

  .page-header {
    display: flex;
    justify-content: space-between;
    align-items: center;
    margin-bottom: 24px;

    .page-title {
      font-size: 24px;
      font-weight: 600;
      margin: 0;
    }
  }

  .page-content {
    .el-card {
      border-radius: 8px;
    }

    .filter-bar {
      .filter-row {
        display: flex;
        flex-wrap: wrap;
        gap: 12px;
      }
    }

    .pagination-container {
      display: flex;
      justify-content: flex-end;
      margin-top: 24px;
    }

    .table-container {
      max-height: 600px;
      overflow-y: auto;

      &::-webkit-scrollbar {
        width: 8px;
      }

      &::-webkit-scrollbar-thumb {
        background-color: #c0c4cc;
        border-radius: 4px;

        &:hover {
          background-color: #909399;
        }
      }

      &::-webkit-scrollbar-track {
        background-color: #f5f7fa;
      }
    }
  }

  .json-viewer {
    background-color: #f5f7fa;
    padding: 12px;
    border-radius: 4px;
    max-height: 300px;
    overflow-y: auto;
    font-family: "Courier New", monospace;
    font-size: 12px;
    margin: 0;
  }

  .text-muted {
    color: #909399;
  }
}
</style>
