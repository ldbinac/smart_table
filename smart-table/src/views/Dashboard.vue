<script setup lang="ts">
import { ref, watch, onMounted, onUnmounted, computed, nextTick } from "vue";
import { useRoute, useRouter } from "vue-router";
import { useI18n } from "vue-i18n";
import { useBaseStore, useTableStore } from "@/stores";
import { useDocumentStore } from "@/stores/documentStore";
import { useMemberStore } from "@/stores/memberStore";
import {
  dashboardService,
  dashboardTemplateService,
  dashboardRealtimeService,
  type WidgetConfig,
} from "@/db/services";
import { dashboardApiService } from "@/services/api/dashboardApiService";
import type { DashboardTemplate } from "@/db/schema";
import { recordService } from "@/db/services/recordService";
import { fieldService } from "@/db/services/fieldService";
import { tableService } from "@/db/services/tableService";
import type {
  RecordEntity,
  FieldEntity,
  TableEntity,
  Dashboard,
} from "@/db/schema";
import * as echarts from "echarts";
import type { EChartsOption } from "echarts";
import {
  processChartData,
  getChartColors,
  formatLargeNumber,
} from "@/utils/dashboardDataProcessor";
import { DashboardLayoutEngine } from "@/utils/dashboardLayoutEngine";
import { escapeHtml } from "@/utils/helpers";
import { formatDateTime } from "@/utils/timezone";
// widgetRegistry 暂时未使用，但保留以备将来扩展
// import { widgetRegistry } from "@/utils/dashboardWidgetRegistry";
import { FieldType } from "@/types";
import { ElMessage } from "element-plus";
import BaseSidebar from "@/components/common/BaseSidebar.vue";
import DashboardTemplateDialog from "@/components/dialogs/DashboardTemplateDialog.vue";
import DashboardShareDialog from "@/components/dashboard/DashboardShareDialog.vue";
import ExcelImportCreateDialog from "@/components/dialogs/ExcelImportCreateDialog.vue";
// 插件体系：仪表盘自定义组件扩展点
import PluginDashboardWidget from "@/components/plugins/PluginDashboardWidget.vue";
import { pluginRegistry, loadPluginsForBase } from "@/plugins/registry";
import { useEntityOperations } from "@/composables/useEntityOperations";
import { freshColors } from "@/utils/helpers";

const baseStore = useBaseStore();
const tableStore = useTableStore();
const documentStore = useDocumentStore();
const memberStore = useMemberStore();
const route = useRoute();
const router = useRouter();
const { t } = useI18n();

// 权限控制
const canManage = computed(() => memberStore.canManage);
// 「设计」入口仅 Base 所有者可见可操作
const isBaseOwner = computed(() => memberStore.isOwner);

// 视图模式：选中仪表盘后默认进入数据预览，点击「设计」切换到设计配置
const viewMode = ref<"preview" | "design">("preview");
const isDesignMode = computed(() => viewMode.value === "design");

function enterDesignMode() {
  if (!isBaseOwner.value) return;
  viewMode.value = "design";
}

function enterPreviewMode() {
  // 退出设计前清空选中组件，隐藏配置面板
  selectedWidget.value = null;
  viewMode.value = "preview";
}

// 预览模式下点击组件不选中、不弹配置面板
function handleWidgetCardClick(widget: WidgetConfig) {
  if (!isDesignMode.value) return;
  selectedWidget.value = widget;
}

// 侧边栏引用
const sidebarRef = ref<InstanceType<typeof BaseSidebar> | null>(null);

// 初始化实体操作
const {
  renameTable,
  deleteTable,
  toggleStarTable,
  renameDashboard,
  deleteDashboard,
  toggleStarDashboard,
} = useEntityOperations();

// 仪表盘状态
const dashboards = ref<Dashboard[]>([]);
const currentDashboard = ref<Dashboard | null>(null);
const showDashboardManager = ref(false);
const isEditingDashboard = ref(false);
const isCreatingDashboard = ref(false);
const dashboardForm = ref({
  name: "",
  description: "",
});

// 创建数据表对话框状态
const createTableDialogVisible = ref(false);
const createTableForm = reactive({
  name: "",
  description: "",
});

// Excel导入创建对话框状态
const excelImportCreateDialogVisible = ref(false);

// 加载状态
const isLoading = ref(false);
const loadingText = ref(t('dashboard.loading'));
const skeletonCount = ref(6);

// 数据状态
const tables = ref<TableEntity[]>([]);
const fields = ref<FieldEntity[]>([]);
const records = ref<RecordEntity[]>([]);
const widgets = ref<WidgetConfig[]>([]);
const selectedWidget = ref<WidgetConfig | null>(null);
const chartRefs = ref<Map<string, echarts.ECharts>>(new Map());
const chartContainers = ref<Map<string, HTMLElement>>(new Map());

// 拖拽调整大小状态
const resizingWidget = ref<string | null>(null);
const resizeStart = ref({ x: 0, y: 0, w: 0, h: 0 });

// 拖拽移动状态
const draggingWidget = ref<string | null>(null);
const dragStart = ref({ x: 0, y: 0, widgetX: 0, widgetY: 0 });
const isDragging = ref(false);
const dragThreshold = 5; // 拖拽阈值，超过此距离才认为是拖拽

// 网格线显示状态
const showGridLines = ref(true);

// 布局引擎
const layoutEngine = ref<DashboardLayoutEngine | null>(null);
const layoutType = ref<"grid" | "free">("grid");
const gridColumns = ref<12 | 24>(12);

// 模板对话框状态
const showTemplateDialog = ref(false);

// 分享功能状态
const showShareDialog = ref(false);

// 组件类型定义 - 数据图表类
const chartWidgetTypes = [
  {
    value: "bar",
    label: t('dashboard.widgetBar'),
    icon: "Histogram",
    description: t('dashboard.widgetBarDesc'),
    category: "chart",
  },
  {
    value: "line",
    label: t('dashboard.widgetLine'),
    icon: "TrendCharts",
    description: t('dashboard.widgetLineDesc'),
    category: "chart",
  },
  {
    value: "area",
    label: t('dashboard.widgetArea'),
    icon: "Management",
    description: t('dashboard.widgetAreaDesc'),
    category: "chart",
  },
  {
    value: "pie",
    label: t('dashboard.widgetPie'),
    icon: "PieChart",
    description: t('dashboard.widgetPieDesc'),
    category: "chart",
  },
  {
    value: "scatter",
    label: t('dashboard.widgetScatter'),
    icon: "CircleCheck",
    description: t('dashboard.widgetScatterDesc'),
    category: "chart",
  },
  {
    value: "number",
    label: t('dashboard.widgetNumber'),
    icon: "DataAnalysis",
    description: t('dashboard.widgetNumberDesc'),
    category: "data",
  },
  {
    value: "table",
    label: t('dashboard.widgetTable'),
    icon: "Grid",
    description: t('dashboard.widgetTableDesc'),
    category: "data",
  },
];

// 大屏专用组件
const screenWidgetTypes = [
  {
    value: "clock",
    label: t('dashboard.widgetClock'),
    icon: "Clock",
    description: t('dashboard.widgetClockDesc'),
    category: "screen",
  },
  {
    value: "date",
    label: t('dashboard.widgetDate'),
    icon: "Calendar",
    description: t('dashboard.widgetDateDesc'),
    category: "screen",
  },
  {
    value: "marquee",
    label: t('dashboard.widgetMarquee'),
    icon: "ChatDotRound",
    description: t('dashboard.widgetMarqueeDesc'),
    category: "screen",
  },
  {
    value: "kpi",
    label: t('dashboard.widgetKpi'),
    icon: "TrendCharts",
    description: t('dashboard.widgetKpiDesc'),
    category: "screen",
  },
  {
    value: "realtime",
    label: t('dashboard.widgetRealtime'),
    icon: "VideoPlay",
    description: t('dashboard.widgetRealtimeDesc'),
    category: "screen",
  },
  {
    value: "text",
    label: t('dashboard.widgetText'),
    icon: "Edit",
    description: t('dashboard.widgetTextDesc'),
    category: "screen",
  },
];

// 所有组件类型
const widgetTypes = [...chartWidgetTypes, ...screenWidgetTypes];

// 插件自定义组件类型（动态来源于插件注册表的 dashboard-widget 扩展点）
const pluginWidgetTypes = computed(() =>
  pluginRegistry.dashboardWidgets.value.map(
    ({ plugin, extension }) => ({
      value: `plugin:${plugin.id}` as WidgetConfig["type"],
      label: extension.title,
      icon: extension.icon || "Grid",
      description: extension.description || "",
      pluginId: plugin.id,
      category: "plugin",
    }),
  ),
);

/** 判断组件类型是否为插件自定义组件 */
function isPluginWidget(type: WidgetConfig["type"]): boolean {
  return typeof type === "string" && type.startsWith("plugin:");
}

const aggregationTypes = [
  { value: "count", label: t('dashboard.aggCount'), description: t('dashboard.aggCountDesc') },
  {
    value: "countDistinct",
    label: t('dashboard.aggDistinctCount'),
    description: t('dashboard.aggDistinctCountDesc'),
  },
  { value: "sum", label: t('dashboard.aggSum'), description: t('dashboard.aggSumDesc') },
  { value: "avg", label: t('dashboard.aggAvg'), description: t('dashboard.aggAvgDesc') },
  { value: "max", label: t('dashboard.aggMax'), description: t('dashboard.aggMaxDesc') },
  { value: "min", label: t('dashboard.aggMin'), description: t('dashboard.aggMinDesc') },
];

// 计算属性
const canUseNumericAggregation = computed(() => {
  if (!selectedWidget.value?.fieldId) return false;
  const field = fields.value.find(
    (f) => f.id === selectedWidget.value!.fieldId,
  );
  if (!field) return false;
  const numericTypes: string[] = [
    FieldType.NUMBER,
    FieldType.RATING,
    FieldType.PROGRESS,
    FieldType.AUTO_NUMBER,
  ];
  return numericTypes.includes(field.type);
});

const filteredAggregationTypes = computed(() => {
  if (!selectedWidget.value?.fieldId)
    return aggregationTypes.filter((a) =>
      ["count", "countDistinct"].includes(a.value),
    );
  const field = fields.value.find(
    (f) => f.id === selectedWidget.value!.fieldId,
  );
  if (!field)
    return aggregationTypes.filter((a) =>
      ["count", "countDistinct"].includes(a.value),
    );

  const numericTypes: string[] = [
    FieldType.NUMBER,
    FieldType.RATING,
    FieldType.PROGRESS,
    FieldType.AUTO_NUMBER,
  ];
  if (numericTypes.includes(field.type)) {
    return aggregationTypes;
  }
  return aggregationTypes.filter((a) =>
    ["count", "countDistinct"].includes(a.value),
  );
});

// 加载仪表盘列表
async function loadDashboards() {
  const baseId = route.params.id as string;
  if (!baseId) {
    return;
  }

  isLoading.value = true;
  loadingText.value = t('dashboard.loadingBase');

  try {
    if (!baseStore.currentBase || baseStore.currentBase.id !== baseId) {
      await baseStore.fetchBase(baseId);
    }

    // 填充插件注册表（dashboard-widget 扩展点依赖 Base 级插件列表）
    void loadPluginsForBase(baseId);

    if (!baseStore.currentBase) {
      ElMessage.error(t('dashboard.loadingBaseFailed'));
      return;
    }

    loadingText.value = t('dashboard.loadingDashboards');
    dashboards.value = await dashboardService.getDashboardsByBase(baseId);

    const dashboardIdFromRoute = route.params.dashboardId as string;
    if (dashboardIdFromRoute) {
      const targetDashboard = dashboards.value.find(
        (d) => d.id === dashboardIdFromRoute,
      );
      if (targetDashboard) {
        await selectDashboard(targetDashboard);
        return;
      }
    }

    if (dashboards.value.length > 0 && !currentDashboard.value) {
      await selectDashboard(dashboards.value[0]);
    }
  } catch (error) {
    ElMessage.error(t('dashboard.loadDataFailed'));
  } finally {
    isLoading.value = false;
  }
}

// 选择仪表盘
async function selectDashboard(dashboard: Dashboard) {
  // 需求：选中仪表盘后立即呈现数据预览视图
  selectedWidget.value = null;
  viewMode.value = "preview";
  // 从后端获取最新的仪表盘详情（包含完整的组件信息）
  try {
    const freshDashboard = await dashboardApiService.getDashboard(dashboard.id);
    // 使用后端返回的最新数据
    const layout = freshDashboard.layout as Record<string, unknown> | undefined;
    currentDashboard.value = {
      ...dashboard,
      widgets: (freshDashboard.widgets as unknown[]) || [],
      layout: layout || {},
      layoutType: (layout?.type as "grid" | "free") || "grid",
      gridColumns: (layout?.config as Record<string, unknown>)?.gridColumns as number || 12,
    };
  } catch (error) {
    console.error(
      "[Dashboard] Failed to fetch fresh dashboard data, using cached:",
      error,
    );
    // 如果获取失败，使用缓存的数据
    currentDashboard.value = dashboard;
  }

  widgets.value = (currentDashboard.value.widgets || []) as WidgetConfig[];
  layoutType.value = currentDashboard.value.layoutType || "grid";
  gridColumns.value = (currentDashboard.value.gridColumns as 12 | 24) || 12;

  // 初始化布局引擎
  layoutEngine.value = new DashboardLayoutEngine({
    type: layoutType.value,
    columns: gridColumns.value,
    containerWidth:
      document.querySelector(".widgets-grid")?.clientWidth || 1200,
  });

  // 注册所有组件到布局引擎
  widgets.value.forEach((widget) => {
    layoutEngine.value?.registerWidget(widget);
  });

  const tableIds = [...new Set(widgets.value.map((w) => w.tableId))];
  for (const tableId of tableIds) {
    await loadTableData(tableId);
  }

  // 启动自动刷新
  setupAutoRefresh();

  nextTick(() => {
    widgets.value.forEach((widget) => renderWidget(widget));
  });
}

// 设置自动刷新
function setupAutoRefresh() {
  if (!currentDashboard.value?.refreshConfig?.enabled) return;

  const interval = currentDashboard.value.refreshConfig.interval;
  widgets.value.forEach((widget) => {
    if (widget.tableId) {
      dashboardRealtimeService.startAutoRefresh(
        widget.id,
        widget.tableId,
        interval,
        () => renderWidget(widget),
      );
    }
  });
}

// 停止自动刷新 - 保留供将来使用
// function stopAutoRefresh() {
//   widgets.value.forEach((widget) => {
//     dashboardRealtimeService.stopAutoRefresh(widget.id);
//   });
// }

// 切换布局类型 - 保留供将来使用
// async function switchLayoutType(type: 'grid' | 'free') {
//   layoutType.value = type;
//   if (layoutEngine.value) {
//     layoutEngine.value.updateConfig({ type });
//   }
//
//   if (currentDashboard.value) {
//     await dashboardService.updateDashboard(currentDashboard.value.id, {
//       layoutType: type,
//     });
//     ElMessage.success(`已切换到${type === 'grid' ? '网格' : '自由'}布局`);
//   }
// }

// 应用模板
async function applyTemplate(template: DashboardTemplate) {
  if (!currentDashboard.value) return;

  try {
    const updates = await dashboardTemplateService.applyTemplateToDashboard(
      template.id,
      currentDashboard.value,
    );

    await dashboardService.updateDashboard(currentDashboard.value.id, updates);

    // 重新加载仪表盘
    widgets.value = (updates.widgets || []) as WidgetConfig[];
    layoutType.value = updates.layoutType || "grid";

    // 重新初始化布局引擎
    layoutEngine.value = new DashboardLayoutEngine({
      type: layoutType.value,
      columns: updates.gridColumns || 12,
      containerWidth:
        document.querySelector(".widgets-grid")?.clientWidth || 1200,
    });

    widgets.value.forEach((widget) => {
      layoutEngine.value?.registerWidget(widget);
    });

    // 加载数据
    const tableIds = [...new Set(widgets.value.map((w) => w.tableId))];
    for (const tableId of tableIds) {
      await loadTableData(tableId);
    }

    nextTick(() => {
      widgets.value.forEach((widget) => renderWidget(widget));
    });

    ElMessage.success(t('dashboard.templateApplied'));
    showTemplateDialog.value = false;
  } catch (error) {
    ElMessage.error(t('dashboard.applyTemplateFailed'));
  }
}

// 创建仪表盘
async function createDashboard() {
  if (!baseStore.currentBase) {
    ElMessage.error(t('dashboard.noBaseSelected'));
    return;
  }

  if (!dashboardForm.value.name.trim()) {
    ElMessage.warning(t('dashboard.enterName'));
    return;
  }

  try {
    const dashboard = await dashboardService.createDashboard({
      baseId: baseStore.currentBase.id,
      name: dashboardForm.value.name.trim(),
      description: dashboardForm.value.description,
      widgets: [],
    });

    dashboards.value.push(dashboard);
    currentDashboard.value = dashboard;
    widgets.value = [];
    isEditingDashboard.value = false;
    isCreatingDashboard.value = false;
    dashboardForm.value = { name: "", description: "" };

    ElMessage.success(t('dashboard.created'));
  } catch (error) {
    ElMessage.error(t('dashboard.createFailed'));
  }
}

// 更新仪表盘
async function updateDashboard() {
  if (!currentDashboard.value) {
    ElMessage.error(t('dashboard.noDashboardSelected'));
    return;
  }

  if (!dashboardForm.value.name.trim()) {
    ElMessage.warning(t('dashboard.enterName'));
    return;
  }

  try {
    await dashboardService.updateDashboard(currentDashboard.value.id, {
      name: dashboardForm.value.name.trim(),
      description: dashboardForm.value.description,
    });

    currentDashboard.value.name = dashboardForm.value.name;
    currentDashboard.value.description = dashboardForm.value.description;

    await loadDashboards();

    isEditingDashboard.value = false;
    isCreatingDashboard.value = false;
    ElMessage.success(t('dashboard.updated'));
  } catch (error) {
    ElMessage.error(t('dashboard.updateFailed'));
  }
}

// 删除仪表盘 - 使用 useEntityOperations 中的函数
async function handleDeleteDashboard(dashboard: Dashboard) {
  await deleteDashboard(dashboard, async () => {
    // 删除成功后的回调：刷新列表并处理当前仪表盘
    await loadDashboards();

    // 刷新侧边栏的仪表盘列表
    sidebarRef.value?.refreshDashboards();

    // 如果删除的是当前仪表盘，切换到第一个可用的仪表盘
    const remainingDashboards = dashboards.value.filter(
      (d) => d.id !== dashboard.id,
    );
    if (remainingDashboards.length > 0 && !currentDashboard.value) {
      await selectDashboard(remainingDashboards[0]);
    } else if (!remainingDashboards.length) {
      currentDashboard.value = null;
      widgets.value = [];
    }
  });
}

// 复制仪表盘
async function duplicateDashboard(dashboard: Dashboard) {
  try {
    const duplicated = await dashboardService.duplicateDashboard(dashboard.id);

    // 刷新仪表盘列表
    await loadDashboards();

    // 刷新侧边栏的仪表盘列表
    sidebarRef.value?.refreshDashboards();

    // 选中新复制的仪表盘
    await selectDashboard(duplicated);

    ElMessage.success(t('dashboard.copied'));
  } catch (error) {
    console.error("复制仪表盘失败:", error);
    ElMessage.error(t('dashboard.copyFailed'));
  }
}

// 保存状态
const isSaving = ref(false);
const saveTimeout = ref<number | null>(null);
const hasUnsavedChanges = ref(false);

// 保存组件配置（带防抖）
async function saveWidgets(showMessage = true) {
  if (!currentDashboard.value) {
    if (showMessage) {
      ElMessage.warning(t('dashboard.createOrSelectFirst'));
    }
    return;
  }

  if (saveTimeout.value) {
    clearTimeout(saveTimeout.value);
    saveTimeout.value = null;
  }

  isSaving.value = true;
  hasUnsavedChanges.value = true;

  try {
    const plainWidgets = JSON.parse(JSON.stringify(widgets.value));
    await dashboardService.updateDashboardWidgets(
      currentDashboard.value.id,
      plainWidgets,
    );
    hasUnsavedChanges.value = false;
    if (showMessage) {
      ElMessage.success(t('common.saveSuccess'));
    }
  } catch (error) {
    if (showMessage) {
      ElMessage.error(t('dashboard.saveFailed'));
    }
  } finally {
    isSaving.value = false;
  }
}

// 防抖保存
function debouncedSaveWidgets(delay = 1000) {
  if (saveTimeout.value) {
    clearTimeout(saveTimeout.value);
  }
  hasUnsavedChanges.value = true;
  saveTimeout.value = window.setTimeout(() => {
    saveWidgets(false);
  }, delay);
}

// 组件配置更改时实时更新预览
function onWidgetConfigChange() {
  if (selectedWidget.value) {
    nextTick(() => {
      renderWidget(selectedWidget.value!);
    });
  }
  debouncedSaveWidgets();
}

// ==================== 分享功能 ====================

async function openShareDialog() {
  if (!currentDashboard.value) {
    ElMessage.warning(t('dashboard.selectFirst'));
    return;
  }

  showShareDialog.value = true;
}

function onShareCreated() {
  // 分享创建成功后的回调（如有需要可扩展）
}

// 预览功能：设计模式下点击「预览」切回主区域预览模式
function enterPreviewFromToolbar() {
  if (!currentDashboard.value) {
    ElMessage.warning(t('dashboard.selectFirst'));
    return;
  }
  enterPreviewMode();
}

const handleTableSelect = (tableId: string) => {
  const baseId = route.params.id as string;
  // 清除其他选中状态
  documentStore.clearCurrentDocumentId();
  router.push(`/base/${baseId}/table/${tableId}`);
};

const handleDashboardSelect = (dashboardId: string) => {
  const baseId = route.params.id as string;
  // 清除其他选中状态
  tableStore.currentTable = null;
  documentStore.clearCurrentDocumentId();
  router.push(`/base/${baseId}/dashboard/${dashboardId}`);
};

const handleDocumentSelect = (docId: string) => {
  const baseId = route.params.id as string;
  // 清除其他选中状态
  tableStore.currentTable = null;
  router.push(`/base/${baseId}/documents/${docId}`);
};

// 创建文档对话框状态
const createDocumentDialogVisible = ref(false);
const createDocumentForm = reactive({
  name: "",
});

const handleAddDocument = () => {
  if (!baseStore.currentBase) {
    ElMessage.warning(t("dashboard.selectBaseFirst"));
    return;
  }
  createDocumentDialogVisible.value = true;
  createDocumentForm.name = "";
};

const openCreateTableDialog = () => {
  if (!baseStore.currentBase) {
    ElMessage.warning(t("dashboard.selectBaseFirst"));
    return;
  }
  createTableDialogVisible.value = true;
  createTableForm.name = "";
  createTableForm.description = "";
};

// 关闭创建数据表对话框
const closeCreateTableDialog = () => {
  createTableDialogVisible.value = false;
};

// 处理创建数据表
async function handleCreateTable() {
  if (!baseStore.currentBase) {
    ElMessage.error(t("dashboard.selectBaseFirst"));
    return;
  }

  if (!createTableForm.name.trim()) {
    ElMessage.warning(t("dashboard.enterTableName"));
    return;
  }

  try {
    const table = await tableStore.createTable({
      baseId: baseStore.currentBase.id,
      name: createTableForm.name,
      description: createTableForm.description || undefined,
    });

    if (table) {
      ElMessage.success(t("dashboard.tableCreated"));
      closeCreateTableDialog();
      // 刷新表格列表
      await loadTables();
      // 自动跳转到新创建的数据表页面
      const baseId = baseStore.currentBase.id;
      router.push(`/base/${baseId}/table/${table.id}`);
    } else {
      ElMessage.error(tableStore.error || t("dashboard.createFailed"));
    }
  } catch (error) {
    console.error("[Dashboard] 创建数据表失败:", error);
    ElMessage.error(t("dashboard.createTableFailed"));
  }
}

// 打开Excel导入创建对话框
function openExcelImportCreateDialog() {
  if (!baseStore.currentBase) {
    ElMessage.warning(t("dashboard.selectBaseFirst"));
    return;
  }
  excelImportCreateDialogVisible.value = true;
}

// 处理Excel导入创建完成
async function handleExcelImportCreated(tableId: string) {
  // 刷新表格列表
  if (baseStore.currentBase) {
    await loadTables();
    console.log(`[Dashboard] Excel导入创建成功, tableId: ${tableId}`);
    // 自动跳转到新创建的数据表页面
    const baseId = baseStore.currentBase.id;
    router.push(`/base/${baseId}/table/${tableId}`);
  }
}

const openCreateDashboardDialog = () => {
  isEditingDashboard.value = true;
  isCreatingDashboard.value = true;
  dashboardForm.value = { name: "", description: "" };
};

// 编辑数据表对话框状态
const isEditingSidebarTable = ref(false);
// 编辑数据表表单数据
const sidebarTableForm = reactive({
  id: "",
  name: "",
  description: "",
});

// 打开编辑数据表对话框
function openEditSidebarTableDialog(table: {
  id: string;
  name: string;
  description?: string;
}) {
  sidebarTableForm.id = table.id;
  sidebarTableForm.name = table.name;
  sidebarTableForm.description = table.description || "";
  isEditingSidebarTable.value = true;
}

// 处理编辑数据表
async function handleEditSidebarTable() {
  if (!sidebarTableForm.name || sidebarTableForm.name.trim() === "") {
    ElMessage.error(t("dashboard.nameRequired"));
    return;
  }
  if (sidebarTableForm.name.length > 50) {
    ElMessage.error(t("dashboard.nameTooLong"));
    return;
  }

  try {
    // 使用通用操作模块
    await renameTable(
      {
        id: sidebarTableForm.id,
        name: sidebarTableForm.name,
        description: sidebarTableForm.description,
        isStarred: false,
      } as TableEntity,
      sidebarTableForm.name,
      sidebarTableForm.description,
    );
    isEditingSidebarTable.value = false;
    await loadTables();
    // 直接更新baseStore中的数据表信息
    if (baseStore.currentBase) {
      // 重新加载baseStore中的数据表列表
      tableStore.tables = await tableService.getTablesByBase(
        baseStore.currentBase.id,
      );
      // 如果当前选中的表是被修改的表，也更新currentTable
      if (tableStore.currentTable?.id === sidebarTableForm.id) {
        const updatedTable = await tableService.getTable(sidebarTableForm.id);
        if (updatedTable) {
          tableStore.currentTable = updatedTable;
        }
      }
    }
  } catch (error) {
    ElMessage.error(t("dashboard.updateFailed"));
  }
}

// 重命名数据表函数（调用编辑对话框）
const handleRenameTable = (table: {
  id: string;
  name: string;
  description?: string;
}) => {
  openEditSidebarTableDialog(table);
};

const handleDeleteTable = async (table: { id: string; name: string }) => {
  try {
    // 使用通用操作模块
    await deleteTable(table as TableEntity, async () => {
      await loadTables();
      // 直接更新baseStore中的数据表信息
      if (baseStore.currentBase) {
        // 重新加载baseStore中的数据表列表
        tableStore.tables = await tableService.getTablesByBase(
          baseStore.currentBase.id,
        );
      }
    });
  } catch (error: any) {
    // 错误已经在通用模块中处理
  }
};

const handleToggleStarTable = async (table: {
  id: string;
  isStarred: boolean;
}) => {
  try {
    // 使用通用操作模块
    await toggleStarTable(table as TableEntity);
    await loadTables();
    // 直接更新baseStore中的数据表信息
    if (baseStore.currentBase) {
      // 重新加载baseStore中的数据表列表
      tableStore.tables = await tableService.getTablesByBase(
        baseStore.currentBase.id,
      );
    }
  } catch (error) {
    // 错误已经在通用模块中处理
  }
};

// 编辑仪表盘对话框状态
const isEditingSidebarDashboard = ref(false);
// 编辑仪表盘表单数据
const sidebarDashboardForm = reactive({
  id: "",
  name: "",
  description: "",
});

// 打开编辑仪表盘对话框
function openEditSidebarDashboardDialog(dashboard: {
  id: string;
  name: string;
  description?: string;
}) {
  sidebarDashboardForm.id = dashboard.id;
  sidebarDashboardForm.name = dashboard.name;
  sidebarDashboardForm.description = dashboard.description || "";
  isEditingSidebarDashboard.value = true;
}

// 处理编辑仪表盘
async function handleEditSidebarDashboard() {
  if (!sidebarDashboardForm.name || sidebarDashboardForm.name.trim() === "") {
    ElMessage.error(t("dashboard.nameRequired"));
    return;
  }
  if (sidebarDashboardForm.name.length > 50) {
    ElMessage.error(t("dashboard.nameTooLong"));
    return;
  }

  try {
    // 使用通用操作模块
    await renameDashboard(
      {
        id: sidebarDashboardForm.id,
        name: sidebarDashboardForm.name,
        description: sidebarDashboardForm.description,
      } as Dashboard,
      sidebarDashboardForm.name,
      sidebarDashboardForm.description,
    );
    isEditingSidebarDashboard.value = false;
    // 重新加载仪表盘列表
    await loadDashboards();
    // 刷新左侧边栏
    if (sidebarRef.value) {
      await sidebarRef.value.refreshDashboards();
    }
  } catch (error) {
    // 错误已经在通用模块中处理
  }
}

// 重命名仪表盘函数（调用编辑对话框）
const handleRenameDashboard = (dashboard: {
  id: string;
  name: string;
  description?: string;
}) => {
  openEditSidebarDashboardDialog(dashboard);
};

const handleToggleStarDashboard = async (dashboard: {
  id: string;
  isStarred: boolean;
}) => {
  try {
    // 使用通用操作模块
    await toggleStarDashboard(dashboard as Dashboard);
    await loadDashboards();
    if (currentDashboard.value?.id === dashboard.id) {
      const updatedDashboard = await dashboardService.getDashboard(
        dashboard.id,
      );
      if (updatedDashboard) {
        currentDashboard.value = updatedDashboard;
      }
    }
  } catch (error) {
    // 错误已经在通用模块中处理
  }
};

const handleReorderDashboards = async (dashboardIds: string[]) => {
  try {
    const baseId = route.params.id as string;
    await dashboardService.reorderDashboards(baseId, dashboardIds);
    await loadDashboards();
  } catch (error) {
    ElMessage.error(t("dashboard.sortFailed"));
  }
};

async function loadTables() {
  if (!baseStore.currentBase) return;
  const loadedTables = await tableService.getTablesByBase(baseStore.currentBase.id);
  tables.value = loadedTables;

  // 同步到 tableStore，确保 BaseSidebar 能正确显示数据表列表
  if (tableStore.tables.length === 0 || tableStore.tables[0]?.baseId !== baseStore.currentBase.id) {
    await tableStore.loadTables(baseStore.currentBase.id);
  }
}

async function loadTableData(tableId: string) {
  const [tableFields, tableRecords] = await Promise.all([
    fieldService.getFieldsByTable(tableId),
    recordService.getRecordsByTable(tableId),
  ]);

  tableFields.forEach((field) => {
    if (!fields.value.find((f) => f.id === field.id)) {
      fields.value.push(field);
    }
  });

  tableRecords.forEach((record) => {
    if (!records.value.find((r) => r.id === record.id)) {
      records.value.push(record);
    }
  });
}

async function loadFields(tableId: string) {
  const tableFields = await fieldService.getFieldsByTable(tableId);
  tableFields.forEach((field) => {
    if (!fields.value.find((f) => f.id === field.id)) {
      fields.value.push(field);
    }
  });
}

async function loadRecords(tableId: string) {
  const tableRecords = await recordService.getRecordsByTable(tableId);
  tableRecords.forEach((record) => {
    if (!records.value.find((r) => r.id === record.id)) {
      records.value.push(record);
    }
  });
}

function handleTableChange(tableId: string) {
  loadFields(tableId);
  loadRecords(tableId);
}

function addWidget(type: WidgetConfig["type"]) {
  if (!currentDashboard.value) {
    ElMessage.warning(t("dashboard.createDashboardFirst"));
    return;
  }

  // 插件自定义组件：类型为 'plugin:<pluginId>'，配置中保存 pluginId
  if (isPluginWidget(type)) {
    const pluginId = String(type).slice("plugin:".length);
    const meta = pluginWidgetTypes.value.find((t) => t.value === type);
    const newWidget: WidgetConfig = {
      id: `widget-${Date.now()}`,
      type,
      title: meta?.label || t("dashboard.pluginWidget"),
      tableId: "",
      fieldId: "",
      aggregation: "count",
      position: { x: 0, y: 0, w: 6, h: 4 },
      config: { pluginId, showHeader: true },
    };
    widgets.value.push(newWidget);
    selectedWidget.value = newWidget;
    debouncedSaveWidgets();
    return;
  }

  // 大屏组件默认隐藏标题栏
  const screenWidgetTypes = [
    "clock",
    "date",
    "marquee",
    "kpi",
    "realtime",
    "text",
  ];
  const defaultShowHeader = !screenWidgetTypes.includes(type);

  const newWidget: WidgetConfig = {
    id: `widget-${Date.now()}`,
    type,
    title: widgetTypes.find((t) => t.value === type)?.label || t('dashboard.newChart'),
    tableId: tables.value[0]?.id || "",
    fieldId: "",
    aggregation: "count",
    position: { x: 0, y: 0, w: 6, h: 4 },
    config: {
      showLegend: true,
      showLabel: false,
      colors: [],
      showHeader: defaultShowHeader,
    },
  };

  widgets.value.push(newWidget);
  selectedWidget.value = newWidget;

  if (newWidget.tableId) {
    handleTableChange(newWidget.tableId);
  }

  debouncedSaveWidgets();
}

function removeWidget(widgetId: string) {
  const chart = chartRefs.value.get(widgetId);
  if (chart) {
    chart.dispose();
    chartRefs.value.delete(widgetId);
  }
  widgets.value = widgets.value.filter((w) => w.id !== widgetId);
  if (selectedWidget.value?.id === widgetId) {
    selectedWidget.value = null;
  }
  debouncedSaveWidgets();
}

function renderWidget(widget: WidgetConfig) {
  const container = chartContainers.value.get(widget.id);
  if (!container) return;

  // 插件自定义组件由 Vue 组件（PluginDashboardWidget）渲染，跳过 echarts
  if (isPluginWidget(widget.type)) return;

  // 大屏组件不需要数据源，直接渲染
  const screenWidgetTypes = [
    "clock",
    "date",
    "marquee",
    "kpi",
    "realtime",
    "text",
  ];
  if (screenWidgetTypes.includes(widget.type)) {
    renderScreenWidget(widget, container);
    return;
  }

  const widgetRecords = records.value.filter(
    (r) => r.tableId === widget.tableId,
  );
  const widgetFields = fields.value.filter((f) => f.tableId === widget.tableId);

  if (!widget.fieldId || widgetRecords.length === 0) {
    container.innerHTML = `
      <div class="widget-empty-state">
        <div class="empty-icon-wrapper">
          <el-icon :size="32"><DataAnalysis /></el-icon>
        </div>
        <span class="empty-text">${t('dashboard.configDataSource')}</span>
        <span class="empty-hint">${t('dashboard.selectTableFieldHint')}</span>
      </div>
    `;
    return;
  }

  const { labels, values } = processChartData(
    widgetRecords,
    widgetFields,
    widget.groupBy,
    widget.fieldId,
    widget.aggregation,
  );

  if (widget.type === "number") {
    const total = values.reduce((a, b) => a + b, 0);
    const formattedValue = formatLargeNumber(total);
    const color =
      widget.config?.valueColor || widget.config?.colors?.[0] || freshColors.primary;
    const textAlign = widget.config?.textAlign || "center";
    const alignFlex =
      textAlign === "left" ? "flex-start" : textAlign === "right" ? "flex-end" : "center";
    const showNumberLabel = widget.config?.showNumberLabel !== false;
    const numberLabel = widget.config?.numberLabel || widget.title;

    container.innerHTML = `
      <div class="number-card" style="--number-color: ${color}; text-align: ${textAlign}; align-items: ${alignFlex}">
        <div class="number-value" style="font-size: ${Number(widget.config?.valueFontSize) || 52}px">${formattedValue}</div>
        ${showNumberLabel ? `<div class="number-label">${escapeHtml(numberLabel)}</div>` : ""}
        ${values.length > 1 ? `<div class="number-detail">${t('dashboard.totalItems', { count: values.length })}</div>` : ""}
      </div>
    `;
    return;
  }

  if (widget.type === "table") {
    const colors = getChartColors(labels.length);
    container.innerHTML = `
      <div class="table-widget">
        <table class="data-table">
          <thead>
            <tr>
              <th>${widget.groupBy ? getFieldById(widget.groupBy)?.name || t('dashboard.groupBy') : t('dashboard.category')}</th>
              <th>${getAggregationLabel(widget.aggregation)}</th>
            </tr>
          </thead>
          <tbody>
            ${labels
              .map(
                (label, i) => `
              <tr>
                <td>
                  <span class="table-dot" style="background-color: ${colors[i]}"></span>
                  ${escapeHtml(String(label))}
                </td>
                <td class="value-cell">${formatLargeNumber(values[i])}</td>
              </tr>
            `,
              )
              .join("")}
          </tbody>
        </table>
      </div>
    `;
    return;
  }

  let chart = chartRefs.value.get(widget.id);
  if (!chart) {
    chart = echarts.init(container);
    chartRefs.value.set(widget.id, chart);
  }

  const colors = widget.config?.colors?.length
    ? widget.config.colors
    : getChartColors(labels.length);

  const option = getChartOption(widget, labels, values, colors);
  chart.setOption(option, true);
}

function getChartOption(
  widget: WidgetConfig,
  labels: string[],
  values: number[],
  colors: string[],
): EChartsOption {
  const baseOption: EChartsOption = {
    color: colors,
    tooltip: {
      trigger: widget.type === "pie" ? "item" : "axis",
      backgroundColor: "rgba(255, 255, 255, 0.95)",
      borderColor: freshColors.gray200,
      borderWidth: 1,
      padding: [12, 16],
      textStyle: {
        color: freshColors.gray700,
        fontSize: 13,
      },
      extraCssText:
        "box-shadow: 0 4px 12px rgba(0, 0, 0, 0.1); border-radius: 8px;",
      formatter: (params: any) => {
        if (Array.isArray(params)) {
          const p = params[0];
          return `<div style="font-weight: 600; margin-bottom: 4px;">${escapeHtml(p.name)}</div><div style="color: ${freshColors.primary}; font-weight: 500;">${formatLargeNumber(p.value)}</div>`;
        }
        return `<div style="font-weight: 600; margin-bottom: 4px;">${escapeHtml(params.name)}</div><div style="color: ${freshColors.primary}; font-weight: 500;">${formatLargeNumber(params.value)} (${params.percent}%)</div>`;
      },
    },
    grid: {
      left: "3%",
      right: "4%",
      bottom: "3%",
      top: widget.config?.showLegend ? "15%" : "10%",
      containLabel: true,
    },
  };

  switch (widget.type) {
    case "bar":
      return {
        ...baseOption,
        legend: widget.config?.showLegend
          ? {
              data: [widget.title],
              top: 0,
              textStyle: { color: freshColors.gray600, fontSize: 12 },
            }
          : undefined,
        xAxis: {
          type: "category",
          data: labels,
          axisLabel: {
            rotate: labels.length > 6 ? 45 : 0,
            interval: 0,
            color: freshColors.gray500,
            fontSize: 11,
          },
          axisLine: { lineStyle: { color: freshColors.gray200 } },
          axisTick: { show: false },
        },
        yAxis: {
          type: "value",
          axisLabel: {
            formatter: (value: number) => formatLargeNumber(value),
            color: freshColors.gray500,
            fontSize: 11,
          },
          axisLine: { show: false },
          axisTick: { show: false },
          splitLine: {
            lineStyle: { color: freshColors.gray100, type: "dashed" },
          },
        },
        series: [
          {
            name: widget.title,
            type: "bar",
            data: values,
            barWidth: "50%",
            itemStyle: {
              borderRadius: [6, 6, 0, 0],
            },
            label: widget.config?.showLabel
              ? {
                  show: true,
                  position: "top",
                  formatter: (p: any) => formatLargeNumber(p.value),
                  color: freshColors.gray600,
                  fontSize: 11,
                  fontWeight: 500,
                }
              : undefined,
          },
        ],
      };

    case "line":
    case "area":
      return {
        ...baseOption,
        legend: widget.config?.showLegend
          ? {
              data: [widget.title],
              top: 0,
              textStyle: { color: freshColors.gray600, fontSize: 12 },
            }
          : undefined,
        xAxis: {
          type: "category",
          data: labels,
          boundaryGap: widget.type === "area",
          axisLabel: {
            color: freshColors.gray500,
            fontSize: 11,
          },
          axisLine: { lineStyle: { color: freshColors.gray200 } },
          axisTick: { show: false },
        },
        yAxis: {
          type: "value",
          axisLabel: {
            formatter: (value: number) => formatLargeNumber(value),
            color: freshColors.gray500,
            fontSize: 11,
          },
          axisLine: { show: false },
          axisTick: { show: false },
          splitLine: {
            lineStyle: { color: freshColors.gray100, type: "dashed" },
          },
        },
        series: [
          {
            name: widget.title,
            type: "line",
            data: values,
            smooth: widget.config?.smooth ?? true,
            areaStyle:
              widget.type === "area"
                ? {
                    opacity: 0.15,
                    color: new (echarts as any).graphic.LinearGradient(
                      0,
                      0,
                      0,
                      1,
                      [
                        { offset: 0, color: colors[0] },
                        { offset: 1, color: "rgba(255,255,255,0)" },
                      ],
                    ),
                  }
                : undefined,
            symbol: "circle",
            symbolSize: 8,
            lineStyle: {
              width: 3,
              shadowColor: "rgba(0,0,0,0.1)",
              shadowBlur: 8,
              shadowOffsetY: 4,
            },
            itemStyle: {
              borderWidth: 2,
              borderColor: "#fff",
            },
          },
        ],
      };

    case "pie":
      return {
        ...baseOption,
        legend: widget.config?.showLegend
          ? {
              orient: "vertical",
              right: 10,
              top: "center",
              data: labels,
              textStyle: { color: freshColors.gray600, fontSize: 11 },
              itemWidth: 10,
              itemHeight: 10,
              itemGap: 12,
            }
          : undefined,
        series: [
          {
            type: "pie",
            radius: ["45%", "75%"],
            center: widget.config?.showLegend ? ["38%", "50%"] : ["50%", "50%"],
            data: labels.map((label, i) => ({
              name: label,
              value: values[i],
            })),
            emphasis: {
              itemStyle: {
                shadowBlur: 20,
                shadowOffsetX: 0,
                shadowColor: "rgba(0, 0, 0, 0.2)",
              },
              scale: true,
              scaleSize: 8,
            },
            itemStyle: {
              borderRadius: 6,
              borderColor: "#fff",
              borderWidth: 2,
            },
            label: widget.config?.showLabel
              ? {
                  show: true,
                  formatter: "{b}\n{c}",
                  color: freshColors.gray600,
                  fontSize: 11,
                }
              : {
                  show: false,
                },
          },
        ],
      };

    case "scatter":
      return {
        ...baseOption,
        xAxis: {
          type: "category",
          data: labels,
          axisLabel: { color: freshColors.gray500, fontSize: 11 },
          axisLine: { lineStyle: { color: freshColors.gray200 } },
          axisTick: { show: false },
        },
        yAxis: {
          type: "value",
          axisLabel: {
            formatter: (value: number) => formatLargeNumber(value),
            color: freshColors.gray500,
            fontSize: 11,
          },
          axisLine: { show: false },
          axisTick: { show: false },
          splitLine: {
            lineStyle: { color: freshColors.gray100, type: "dashed" },
          },
        },
        series: [
          {
            type: "scatter",
            data: values,
            symbolSize: (val: number) => Math.min(Math.max(val / 10, 10), 50),
            itemStyle: {
              shadowBlur: 10,
              shadowColor: "rgba(0,0,0,0.1)",
              shadowOffsetY: 4,
            },
          },
        ],
      };

    default:
      return baseOption;
  }
}

function getAggregationLabel(aggregation: string): string {
  return (
    aggregationTypes.find((a) => a.value === aggregation)?.label || aggregation
  );
}

function getFieldById(fieldId: string): FieldEntity | undefined {
  return fields.value.find((f) => f.id === fieldId);
}

// 判断是否为大屏组件
function isScreenWidget(type: string): boolean {
  return ["clock", "date", "marquee", "kpi", "realtime", "text"].includes(type);
}

// 统一渲染大屏组件
function renderScreenWidget(
  widget: WidgetConfig,
  container: HTMLElement,
  labels?: string[],
  values?: number[],
) {
  // 先清理旧的定时器和动画
  cleanupScreenWidget(container);

  switch (widget.type) {
    case "clock":
      renderClockWidget(widget, container);
      break;
    case "date":
      renderDateWidget(widget, container);
      break;
    case "marquee":
      renderMarqueeWidget(widget, container);
      break;
    case "kpi":
      // KPI 组件需要数据
      if (values && values.length > 0) {
        renderKpiWidget(widget, container, values);
      } else {
        renderKpiWidgetEmpty(widget, container);
      }
      break;
    case "realtime":
      // 实时数据组件需要数据
      if (labels && values && values.length > 0) {
        renderRealtimeWidget(widget, container, labels, values);
      } else {
        renderRealtimeWidgetEmpty(widget, container);
      }
      break;
    case "text":
      renderTextWidget(widget, container);
      break;
  }
}

// ==================== 大屏专用组件渲染函数 ====================

// 清理大屏组件的定时器和动画
function cleanupScreenWidget(container: HTMLElement) {
  // 清理时钟组件的定时器
  if ((container as any)._clockTimer) {
    clearInterval((container as any)._clockTimer);
    delete (container as any)._clockTimer;
  }
  // 清理实时数据组件的定时器
  if ((container as any)._realtimeTimer) {
    clearInterval((container as any)._realtimeTimer);
    delete (container as any)._realtimeTimer;
  }
}

// 时钟组件
function renderClockWidget(widget: WidgetConfig, container: HTMLElement) {
  const config = widget.config || {};
  const is24Hour = config.timeFormat !== "12h";
  const timeFontSize = config.timeFontSize || 32;
  const dateFontSize = config.dateFontSize || 14;
  // 背景色和文字颜色配置，默认透明背景和黑色文字
  const backgroundColor = config.backgroundColor || "transparent";
  const textColor = config.textColor || "#000000";

  const updateClock = () => {
    const now = new Date();
    const hours = is24Hour ? now.getHours() : now.getHours() % 12 || 12;
    const minutes = now.getMinutes().toString().padStart(2, "0");
    const seconds = now.getSeconds().toString().padStart(2, "0");
    const ampm = now.getHours() >= 12 ? "PM" : "AM";

    const timeStr = is24Hour
      ? `${hours.toString().padStart(2, "0")}:${minutes}:${seconds}`
      : `${hours}:${minutes}:${seconds} ${ampm}`;

    const dateStr = now.toLocaleDateString("zh-CN", {
      year: "numeric",
      month: "long",
      day: "numeric",
      weekday: config.showWeekday !== false ? "long" : undefined,
    });

    container.innerHTML = `
      <div class="screen-widget clock-widget" style="
        display: flex;
        flex-direction: column;
        align-items: center;
        justify-content: center;
        height: 100%;
        background: ${backgroundColor};
        border-radius: 12px;
        color: ${textColor};
        padding: 16px;
      ">
        <div style="font-size: ${timeFontSize}px; font-weight: bold; font-family: 'Courier New', monospace;">${timeStr}</div>
        ${config.showDate !== false ? `<div style="font-size: ${dateFontSize}px; margin-top: 8px; opacity: 0.8;">${dateStr}</div>` : ""}
      </div>
    `;
  };

  updateClock();
  const timer = setInterval(updateClock, 1000);

  // 保存 timer 以便后续清理
  (container as any)._clockTimer = timer;
}

// 日期组件
function renderDateWidget(widget: WidgetConfig, container: HTMLElement) {
  const config = widget.config || {};
  const now = new Date();
  const monthFontSize = config.monthFontSize || 16;
  // 背景色和文字颜色配置，默认透明背景和黑色文字
  const backgroundColor = config.backgroundColor || "transparent";
  const textColor = config.textColor || "#000000";

  const monthYear = now.toLocaleDateString("zh-CN", {
    year: "numeric",
    month: "long",
    day: "numeric",
  });
  const weekday = now.toLocaleDateString("zh-CN", { weekday: "long" });

  container.innerHTML = `
    <div class="screen-widget date-widget" style="
      display: flex;
      flex-direction: column;
      align-items: center;
      justify-content: center;
      height: 100%;
      background: ${backgroundColor};
      border-radius: 12px;
      color: ${textColor};
      padding: 16px;
    ">
      <div style="font-size: ${monthFontSize}px; margin-top: 4px;">${monthYear}
      ${config.showWeekday !== false ? `<span>${weekday}</span>` : ""}</div>
    </div>
  `;
}

// 跑马灯组件
function renderMarqueeWidget(widget: WidgetConfig, container: HTMLElement) {
  const config = widget.config || {};
  const content = escapeHtml(config.content || t('dashboard.marqueeDefault'));
  const speed = config.speed || 2;
  const fontSize = config.fontSize || 16;
  const direction = config.direction || "left";
  // 背景色和文字颜色配置，默认透明背景和黑色文字
  const backgroundColor = config.backgroundColor || "transparent";
  const textColor = config.textColor || "#000000";

  // 根据方向设置动画
  const animationStyle =
    direction === "left"
      ? `animation: marquee-left ${20 / speed}s linear infinite;`
      : `animation: marquee-right ${20 / speed}s linear infinite;`;

  container.innerHTML = `
    <div class="screen-widget marquee-widget" style="
      display: flex;
      align-items: center;
      height: 100%;
      background: ${backgroundColor};
      border-radius: 12px;
      color: ${textColor};
      overflow: hidden;
      padding: 0 16px;
    ">
      <div style="
        white-space: nowrap;
        ${animationStyle}
        font-size: ${fontSize}px;
      ">${content}</div>
    </div>
    <style>
      @keyframes marquee-left {
        0% { transform: translateX(100%); }
        100% { transform: translateX(-100%); }
      }
      @keyframes marquee-right {
        0% { transform: translateX(-100%); }
        100% { transform: translateX(100%); }
      }
    </style>
  `;
}

// KPI 指标组件
function renderKpiWidget(
  widget: WidgetConfig,
  container: HTMLElement,
  values: number[],
) {
  const config = widget.config || {};
  const total = values.reduce((a, b) => a + b, 0);
  const formattedValue = formatLargeNumber(total);
  const prefix = escapeHtml(config.prefix || "");
  const suffix = escapeHtml(config.suffix || "");

  // 计算趋势（如果有历史数据）
  let trendHtml = "";
  if (config.showTrend && values.length > 1) {
    const prevValue = values[values.length - 2] || 0;
    const currentValue = values[values.length - 1] || 0;
    const trend =
      prevValue > 0
        ? (((currentValue - prevValue) / prevValue) * 100).toFixed(1)
        : 0;
    const isUp = Number(trend) >= 0;
    trendHtml = `
      <div style="
        display: inline-flex;
        align-items: center;
        margin-left: 8px;
        font-size: 14px;
        color: ${isUp ? "#10B981" : "#EF4444"};
      ">
        <span>${isUp ? "↑" : "↓"} ${Math.abs(Number(trend))}%</span>
      </div>
    `;
  }

  // 目标值进度
  let progressHtml = "";
  if (config.showTarget && config.targetValue) {
    const progress = Math.min(100, (total / Number(config.targetValue)) * 100);
    progressHtml = `
      <div style="margin-top: 12px;">
        <div style="display: flex; justify-content: space-between; font-size: 12px; color: #6B7280; margin-bottom: 4px;">
          <span>{{ t('dashboard.progress') }}</span>
          <span>${progress.toFixed(1)}%</span>
        </div>
        <div style="height: 6px; background: #E5E7EB; border-radius: 3px; overflow: hidden;">
          <div style="width: ${progress}%; height: 100%; background: linear-gradient(90deg, #10B981, #34D399); border-radius: 3px; transition: width 0.5s;"></div>
        </div>
      </div>
    `;
  }

  container.innerHTML = `
    <div class="screen-widget kpi-widget" style="
      display: flex; 
      flex-direction: column; 
      justify-content: center; 
      height: 100%; 
      background: white;
      border-radius: 12px;
      padding: 20px;
      box-shadow: 0 4px 6px -1px rgba(0, 0, 0, 0.1);
    ">
      <div style="font-size: 14px; color: #6B7280; margin-bottom: 8px;">${escapeHtml(widget.title)}</div>
      <div style="font-size: 32px; font-weight: bold; color: #111827;">
        ${prefix}${formattedValue}${suffix}
        ${trendHtml}
      </div>
      ${progressHtml}
    </div>
  `;
}

// 实时数据流组件
function renderRealtimeWidget(
  widget: WidgetConfig,
  container: HTMLElement,
  labels: string[],
  values: number[],
) {
  const config = widget.config || {};
  const chartType = config.chartType || "line";

  // 使用 ECharts 渲染实时图表
  let chart = chartRefs.value.get(widget.id);
  if (!chart) {
    chart = echarts.init(container);
    chartRefs.value.set(widget.id, chart);
  }

  const colors = config.colors?.length
    ? config.colors
    : ["#3B82F6", "#10B981", "#F59E0B"];

  const option: EChartsOption = {
    color: colors,
    grid: {
      left: "3%",
      right: "4%",
      bottom: "3%",
      top: "15%",
      containLabel: true,
    },
    tooltip: {
      trigger: "axis",
      backgroundColor: "rgba(255, 255, 255, 0.95)",
      borderColor: freshColors.gray200,
      borderWidth: 1,
      textStyle: { color: freshColors.gray700, fontSize: 12 },
    },
    xAxis: {
      type: "category",
      data: labels,
      boundaryGap: chartType === "area",
      axisLabel: { color: freshColors.gray500, fontSize: 10 },
      axisLine: { lineStyle: { color: freshColors.gray200 } },
    },
    yAxis: {
      type: "value",
      axisLabel: {
        formatter: (value: number) => formatLargeNumber(value),
        color: freshColors.gray500,
        fontSize: 10,
      },
      splitLine: { lineStyle: { color: freshColors.gray100, type: "dashed" } },
    },
    series: [
      {
        name: widget.title,
        type: "line",
        data: values,
        smooth: config.smooth !== false,
        areaStyle:
          chartType === "area"
            ? {
                opacity: 0.3,
                color: new echarts.graphic.LinearGradient(0, 0, 0, 1, [
                  { offset: 0, color: colors[0] },
                  { offset: 1, color: "rgba(255,255,255,0)" },
                ]),
              }
            : undefined,
        symbol: "circle",
        symbolSize: 6,
        lineStyle: { width: 2 },
      },
    ],
    animation: true,
    animationDuration: 1000,
  };

  chart.setOption(option, true);
}

// 标题文字组件
function renderTextWidget(widget: WidgetConfig, container: HTMLElement) {
  const config = widget.config || {};
  const text = escapeHtml(config.text || widget.title || t('dashboard.titleText'));
  const subtitle = escapeHtml(config.subtitle || "");
  const fontSize = config.fontSize || 32;
  const subtitleFontSize = config.subtitleFontSize || 16;
  const fontWeight = config.fontWeight || "bold";
  const textAlign = config.textAlign || "center";
  // 背景色和文字颜色配置，默认透明背景和黑色文字
  const backgroundColor = config.backgroundColor || "transparent";
  const textColor = config.textColor || "#000000";
  const subtitleColor = config.subtitleColor || "rgba(0,0,0,0.6)";
  const letterSpacing = config.letterSpacing || 0;
  const lineHeight = config.lineHeight || 1.4;
  const textShadow = config.textShadow !== false;
  const textShadowColor = config.textShadowColor || "rgba(0,0,0,0.1)";
  const textShadowBlur = config.textShadowBlur || 2;

  // 文字阴影
  const shadowCss = textShadow
    ? `text-shadow: 1px 1px ${textShadowBlur}px ${textShadowColor};`
    : "";

  container.innerHTML = `
    <div class="screen-widget text-widget" style="
      display: flex;
      flex-direction: column;
      align-items: ${textAlign === "center" ? "center" : textAlign === "left" ? "flex-start" : "flex-end"};
      justify-content: center;
      height: 100%;
      background: ${backgroundColor};
      border-radius: 12px;
      color: ${textColor};
      padding: 24px;
      overflow: hidden;
      text-align: ${textAlign};
    ">
      <div style="
        font-size: ${fontSize}px;
        font-weight: ${fontWeight};
        line-height: ${lineHeight};
        letter-spacing: ${letterSpacing}px;
        ${shadowCss}
        word-break: break-word;
      ">${text}</div>
      ${
        subtitle
          ? `
        <div style="
          font-size: ${subtitleFontSize}px;
          color: ${subtitleColor};
          margin-top: 8px;
          line-height: ${lineHeight};
          letter-spacing: ${letterSpacing}px;
          ${shadowCss}
        ">${subtitle}</div>
      `
          : ""
      }
    </div>
  `;
}

// KPI 组件空状态渲染（无数据时）- 支持配置预览
function renderKpiWidgetEmpty(widget: WidgetConfig, container: HTMLElement) {
  const config = widget.config || {};
  const backgroundColor = config.backgroundColor || "white";
  const textColor = config.textColor || "#111827";
  const prefix = escapeHtml(config.prefix || "");
  const suffix = escapeHtml(config.suffix || "");
  const showTrend = config.showTrend;
  const showTarget = config.showTarget;
  const targetValue = config.targetValue || 100;

  // 模拟趋势数据
  const mockTrendValue = 12.5;
  const trendHtml = showTrend
    ? `
      <div style="
        display: inline-flex;
        align-items: center;
        margin-left: 8px;
        font-size: 14px;
        color: #10B981;
      ">
        <span>↑ ${mockTrendValue}%</span>
      </div>
    `
    : "";

  // 目标值进度
  const progressHtml = showTarget
    ? `
      <div style="margin-top: 12px;">
        <div style="display: flex; justify-content: space-between; font-size: 12px; color: #6B7280; margin-bottom: 4px;">
          <span>${t('dashboard.targetLabel')}: ${prefix}${targetValue.toLocaleString()}${suffix}</span>
          <span>75%</span>
        </div>
        <div style="height: 6px; background: #E5E7EB; border-radius: 3px; overflow: hidden;">
          <div style="width: 75%; height: 100%; background: linear-gradient(90deg, #10B981, #34D399); border-radius: 3px;"></div>
        </div>
      </div>
    `
    : "";

  container.innerHTML = `
    <div class="screen-widget kpi-widget" style="
      display: flex; 
      flex-direction: column; 
      justify-content: center; 
      height: 100%; 
      background: ${backgroundColor};
      border-radius: 12px;
      padding: 20px;
      box-shadow: 0 4px 6px -1px rgba(0, 0, 0, 0.1);
    ">
      <div style="font-size: 14px; color: #6B7280; margin-bottom: 8px;">${escapeHtml(widget.title)}</div>
      <div style="font-size: 32px; font-weight: bold; color: ${textColor};">
        ${prefix}75,000${suffix}
        ${trendHtml}
      </div>
      ${progressHtml}
      <div style="font-size: 11px; color: #9CA3AF; margin-top: 8px; text-align: center;">
        预览效果（请配置数据源）
      </div>
    </div>
  `;
}

// 实时数据组件空状态渲染（无数据时）- 支持配置预览
function renderRealtimeWidgetEmpty(
  widget: WidgetConfig,
  container: HTMLElement,
) {
  const config = widget.config || {};
  const chartType = config.chartType || "line";
  const smooth = config.smooth !== false;
  const maxDataPoints = config.maxDataPoints || 50;
  const colors = config.colors?.length ? config.colors : ["#3B82F6", "#10B981", "#F59E0B"];

  // 生成模拟数据
  const mockLabels = Array.from({ length: 20 }, (_, idx) => `${idx + 1}`);
  const mockValues = Array.from({ length: 20 }, () => Math.floor(Math.random() * 100) + 50);

  // 使用 ECharts 渲染预览图表
  let chart = chartRefs.value.get(widget.id);
  if (!chart) {
    chart = echarts.init(container);
    chartRefs.value.set(widget.id, chart);
  }

  const option: EChartsOption = {
    color: colors,
    grid: {
      left: "3%",
      right: "4%",
      bottom: "3%",
      top: "15%",
      containLabel: true,
    },
    tooltip: {
      trigger: "axis",
      backgroundColor: "rgba(255, 255, 255, 0.95)",
      borderColor: "#E5E7EB",
      borderWidth: 1,
      textStyle: { color: "#374151", fontSize: 12 },
    },
    title: {
      text: widget.title,
      left: "center",
      top: 5,
      textStyle: { color: "#6B7280", fontSize: 14, fontWeight: "normal" },
    },
    xAxis: {
      type: "category",
      data: mockLabels,
      boundaryGap: chartType === "area",
      axisLabel: { color: "#9CA3AF", fontSize: 10 },
      axisLine: { lineStyle: { color: "#E5E7EB" } },
    },
    yAxis: {
      type: "value",
      axisLabel: {
        formatter: (value: number) => formatLargeNumber(value),
        color: "#9CA3AF",
        fontSize: 10,
      },
      splitLine: { lineStyle: { color: "#F3F4F6", type: "dashed" } },
    },
    series: [
      {
        name: t('dashboard.previewData'),
        type: "line",
        data: mockValues,
        smooth: smooth,
        areaStyle:
          chartType === "area"
            ? {
                opacity: 0.3,
                color: new echarts.graphic.LinearGradient(0, 0, 0, 1, [
                  { offset: 0, color: colors[0] },
                  { offset: 1, color: "rgba(255,255,255,0)" },
                ]),
              }
            : undefined,
        lineStyle: { width: 2 },
        itemStyle: { borderWidth: 0 },
        emphasis: {
          focus: "series",
          itemStyle: { borderWidth: 2, borderColor: "#fff" },
        },
      },
    ],
  };

  chart.setOption(option);

  // 添加预览提示
  const previewTip = document.createElement("div");
  previewTip.style.cssText = `
    position: absolute;
    bottom: 8px;
    left: 50%;
    transform: translateX(-50%);
    font-size: 11px;
    color: #9CA3AF;
    background: rgba(255,255,255,0.9);
    padding: 2px 8px;
    border-radius: 4px;
  `;
  previewTip.textContent = `${t('dashboard.previewEffect')} · ${chartType === "area" ? t('dashboard.areaChart') : t('dashboard.lineChart')} · ${t('dashboard.maxPoints', { count: maxDataPoints })}`;
  
  container.style.position = "relative";
  if (!container.querySelector(".preview-tip")) {
    previewTip.className = "preview-tip";
    container.appendChild(previewTip);
  }
}

function getTableById(tableId: string): TableEntity | undefined {
  return tables.value.find((t) => t.id === tableId);
}

function startResize(event: MouseEvent, widget: WidgetConfig) {
  if (!isDesignMode.value) return;
  event.stopPropagation();
  resizingWidget.value = widget.id;
  resizeStart.value = {
    x: event.clientX,
    y: event.clientY,
    w: widget.position.w,
    h: widget.position.h,
  };

  document.addEventListener("mousemove", onResize);
  document.addEventListener("mouseup", stopResize);
}

function onResize(event: MouseEvent) {
  if (!resizingWidget.value) return;

  const widget = widgets.value.find((w) => w.id === resizingWidget.value);
  if (!widget) return;

  const dx = event.clientX - resizeStart.value.x;
  const dy = event.clientY - resizeStart.value.y;

  const dw = Math.round(dx / 50);
  const dh = Math.round(dy / 30);

  widget.position.w = Math.max(
    2,
    Math.min(gridColumns.value, resizeStart.value.w + dw),
  );
  widget.position.h = Math.max(2, Math.min(8, resizeStart.value.h + dh));

  nextTick(() => {
    renderWidget(widget);
  });
}

function stopResize() {
  if (resizingWidget.value) {
    debouncedSaveWidgets();
  }
  resizingWidget.value = null;
  document.removeEventListener("mousemove", onResize);
  document.removeEventListener("mouseup", stopResize);
}

// ==================== 组件样式计算 ====================

function getWidgetStyle(widget: WidgetConfig): Record<string, string | number> {
  if (layoutType.value === "free") {
    // 自由布局：使用绝对定位
    return {
      position: "absolute",
      left: `${widget.position.x || 0}px`,
      top: `${widget.position.y || 0}px`,
      width: `${(widget.position.w || 4) * 100}px`,
      height: `${(widget.position.h || 4) * 80}px`,
      zIndex: widget.position.z || 1,
    };
  } else {
    // 网格布局：使用 grid-area 指定位置
    const x = widget.position.x || 0;
    const y = widget.position.y || 0;
    const w = widget.position.w || 4;
    const h = widget.position.h || 4;
    return {
      gridColumn: `${x + 1} / span ${w}`,
      gridRow: `${y + 1} / span ${h}`,
    };
  }
}

// ==================== 拖拽移动功能 ====================

function startDrag(event: MouseEvent, widget: WidgetConfig) {
  if (!isDesignMode.value) return;
  event.stopPropagation();
  draggingWidget.value = widget.id;
  isDragging.value = false;
  dragStart.value = {
    x: event.clientX,
    y: event.clientY,
    widgetX: widget.position.x || 0,
    widgetY: widget.position.y || 0,
  };

  document.addEventListener("mousemove", onDrag);
  document.addEventListener("mouseup", stopDrag);
}

function onDrag(event: MouseEvent) {
  if (!draggingWidget.value) return;

  const widget = widgets.value.find((w) => w.id === draggingWidget.value);
  if (!widget) return;

  const dx = event.clientX - dragStart.value.x;
  const dy = event.clientY - dragStart.value.y;

  // 检查是否超过拖拽阈值
  if (!isDragging.value) {
    const distance = Math.sqrt(dx * dx + dy * dy);
    if (distance < dragThreshold) return;
    isDragging.value = true;
  }

  if (layoutType.value === "free") {
    // 自由布局：更新像素坐标
    widget.position.x = dragStart.value.widgetX + dx;
    widget.position.y = dragStart.value.widgetY + dy;
  } else {
    // 网格布局：计算网格坐标
    const gridContainer = document.querySelector(".widgets-grid");
    if (!gridContainer) return;

    const containerRect = gridContainer.getBoundingClientRect();
    const cellWidth = containerRect.width / gridColumns.value;
    const cellHeight = 80; // 与 grid-auto-rows 一致
    const gap = 16; // 与 gap 一致

    // 计算鼠标在容器中的相对位置
    const relativeX = event.clientX - containerRect.left;
    const relativeY = event.clientY - containerRect.top;

    // 计算网格坐标（考虑间距）
    const gridX = Math.round(relativeX / (cellWidth + gap));
    const gridY = Math.round(relativeY / (cellHeight + gap));

    // 限制在网格范围内
    const maxX = gridColumns.value - (widget.position.w || 4);
    widget.position.x = Math.max(0, Math.min(gridX, maxX));
    widget.position.y = Math.max(0, gridY);
  }
}

function stopDrag() {
  if (draggingWidget.value && isDragging.value) {
    debouncedSaveWidgets();
  }
  draggingWidget.value = null;
  isDragging.value = false;
  document.removeEventListener("mousemove", onDrag);
  document.removeEventListener("mouseup", stopDrag);
}

// 切换网格列数
async function switchGridColumns(columns: 12 | 24) {
  if (!currentDashboard.value) return;

  const oldColumns = gridColumns.value;
  const ratio = columns / oldColumns; // 转换比例：12->24=2, 24->12=0.5

  // 更新本地状态
  gridColumns.value = columns;

  // 转换所有组件的位置和尺寸以保持视觉一致性
  widgets.value = widgets.value.map((widget) => ({
    ...widget,
    position: {
      ...widget.position,
      x: Math.round((widget.position.x || 0) * ratio),
      w: Math.max(1, Math.round((widget.position.w || 4) * ratio)),
      y: widget.position.y || 0,
      h: widget.position.h || 4,
    },
  }));

  if (layoutEngine.value) {
    layoutEngine.value.updateConfig({ columns });
    // 重新注册所有组件到新布局引擎
    widgets.value.forEach((widget) => {
      layoutEngine.value?.registerWidget(widget);
    });
  }

  await dashboardService.updateDashboard(currentDashboard.value.id, {
    gridColumns: columns,
    widgets: widgets.value,
  });

  ElMessage.success(t('dashboard.switchedToGrid', { count: columns }));
}

watch(
  widgets,
  () => {
    nextTick(() => {
      widgets.value.forEach((widget) => renderWidget(widget));
    });
  },
  { deep: true },
);

watch(selectedWidget, (widget) => {
  if (widget) {
    handleTableChange(widget.tableId);
  }
});

// 监听选中组件的配置变化，实现大屏组件的实时预览
watch(
  () => selectedWidget.value?.config,
  (newConfig) => {
    if (!selectedWidget.value || !newConfig) return;

    // 只处理大屏组件的实时预览
    const screenWidgetTypes = [
      "clock",
      "date",
      "marquee",
      "kpi",
      "realtime",
      "text",
    ];
    if (screenWidgetTypes.includes(selectedWidget.value.type)) {
      // 使用 nextTick 确保 DOM 更新后再渲染
      nextTick(() => {
        renderWidget(selectedWidget.value!);
      });
    }
  },
  { deep: true },
);

// 监听选中组件的位置变化，实现组件大小和位置的实时更新
watch(
  () => selectedWidget.value?.position,
  (newPosition) => {
    if (!selectedWidget.value || !newPosition) return;

    // 实时更新组件显示
    nextTick(() => {
      renderWidget(selectedWidget.value!);
    });
  },
  { deep: true },
);

function handleResize() {
  chartRefs.value.forEach((chart) => chart.resize());
}

onMounted(async () => {
  // 先加载 base 信息和仪表盘列表
  await loadDashboards();

  // 再加载数据表列表（确保 baseStore.currentBase 已就绪）
  await loadTables();
  
  // 加载文档列表
  if (baseStore.currentBase) {
    await documentStore.fetchDocuments(baseStore.currentBase.id);
  }

  window.addEventListener("resize", handleResize);
});

watch(
  () => [route.params.id, route.params.dashboardId],
  ([newBaseId, newDashboardId], [oldBaseId, oldDashboardId]) => {
    if (newBaseId !== oldBaseId && newBaseId) {
      loadTables();
      loadDashboards();
      // 加载文档列表
      documentStore.fetchDocuments(newBaseId as string);
    } else if (newDashboardId !== oldDashboardId && newDashboardId) {
      const targetDashboard = dashboards.value.find(
        (d) => d.id === newDashboardId,
      );
      if (targetDashboard) {
        selectDashboard(targetDashboard);
      }
    }
  },
  { immediate: false },
);

onUnmounted(() => {
  window.removeEventListener("resize", handleResize);
  chartRefs.value.forEach((chart) => chart.dispose());

  if (saveTimeout.value) {
    clearTimeout(saveTimeout.value);
  }

  if (hasUnsavedChanges.value && currentDashboard.value) {
    const plainWidgets = JSON.parse(JSON.stringify(widgets.value));
    dashboardService.updateDashboardWidgets(
      currentDashboard.value.id,
      plainWidgets,
    );
  }
});
</script>

<template>
  <div class="dashboard-view">
    <!-- 骨架屏加载状态 -->
    <div v-if="isLoading" class="skeleton-overlay">
      <div class="skeleton-container">
        <div class="skeleton-header">
          <div class="skeleton-title"></div>
          <div class="skeleton-actions">
            <div class="skeleton-btn"></div>
            <div class="skeleton-btn"></div>
          </div>
        </div>
        <div class="skeleton-grid">
          <div v-for="i in skeletonCount" :key="i" class="skeleton-card">
            <div class="skeleton-card-header">
              <div class="skeleton-text"></div>
              <div class="skeleton-text short"></div>
            </div>
            <div class="skeleton-card-body">
              <div class="skeleton-chart"></div>
            </div>
          </div>
        </div>
      </div>
    </div>

    <!-- 侧边栏 -->
    <BaseSidebar
      ref="sidebarRef"
      :current-dashboard-id="currentDashboard?.id"
      :show-tables="true"
      :show-dashboards="true"
      :show-documents="true"
      :can-manage="canManage"
      @select-table="handleTableSelect"
      @select-dashboard="handleDashboardSelect"
      @select-document="handleDocumentSelect"
      @add-table="openCreateTableDialog"
      @add-dashboard="openCreateDashboardDialog"
      @add-document="handleAddDocument"
      @rename-table="handleRenameTable"
      @delete-table="handleDeleteTable"
      @toggle-star="handleToggleStarTable"
      @rename-dashboard="handleRenameDashboard"
      @delete-dashboard="handleDeleteDashboard"
      @toggle-star-dashboard="handleToggleStarDashboard"
      @reorder-dashboards="handleReorderDashboards"
      @manage-dashboards="showDashboardManager = true"
      @excel-import-create="openExcelImportCreateDialog" />

    <div class="dashboard-main">
      <!-- 顶部工具栏：预览/设计两种模式，切换带淡入淡出过渡 -->
      <div class="dashboard-toolbar">
        <transition name="mode-fade" mode="out-in">
        <!-- 预览模式：展示名称 + 「设计」入口（仅 Base 所有者可见） -->
        <div v-if="!isDesignMode" key="preview-toolbar" class="toolbar-row">
          <div class="toolbar-left">
            <div class="preview-dashboard-name">
              <div class="selector-icon">
                <el-icon><DataAnalysis /></el-icon>
              </div>
              <span class="dashboard-name">{{
                currentDashboard?.name || t('dashboard.selectDashboard')
              }}</span>
            </div>
            <el-tag size="small" type="info" effect="plain" class="mode-tag">
              {{ t('dashboard.previewMode') }}
            </el-tag>
          </div>

          <div class="toolbar-right">
            <el-tooltip
              v-if="currentDashboard && isBaseOwner"
              :content="t('dashboard.enterDesignTip')"
              placement="bottom">
              <el-button type="primary" @click="enterDesignMode">
                <el-icon><Edit /></el-icon>
                <span>{{ t('dashboard.design') }}</span>
              </el-button>
            </el-tooltip>
          </div>
        </div>

        <!-- 设计模式：完整编辑工具栏 -->
        <div v-else key="design-toolbar" class="toolbar-row">
        <div class="toolbar-left">
          <el-tag size="small" type="warning" effect="plain" class="mode-tag">
            {{ t('dashboard.designMode') }}
          </el-tag>
          <!-- <el-dropdown @command="showDashboardManager = true">
            <el-button text class="dashboard-selector">
              <div class="selector-icon">
                <el-icon><DataAnalysis /></el-icon>
              </div>
              <span class="dashboard-name">{{
                currentDashboard?.name || t('dashboard.selectDashboard')
              }}</span>
              <el-icon class="dropdown-icon"><ArrowDown /></el-icon>
            </el-button>
          </el-dropdown> 

          <el-divider direction="vertical" class="toolbar-divider" />
          -->
          <el-dropdown v-if="canManage" @command="addWidget" :max-height="400">
            <el-button size="default" type="primary">
              <el-icon><Plus /></el-icon>
              <span>{{ t('dashboard.addWidget') }}</span>
              <el-icon class="dropdown-icon"><ArrowDown /></el-icon>
            </el-button>
            <template #dropdown>
              <el-dropdown-menu class="widget-type-menu">
                <!-- 数据图表类 -->
                <el-dropdown-item disabled class="category-label">
                  <span class="category-title">{{ t('dashboard.chartCategory') }}</span>
                </el-dropdown-item>
                <el-dropdown-item
                  v-for="type in chartWidgetTypes"
                  :key="type.value"
                  :command="type.value">
                  <div class="widget-type-item">
                    <div
                      class="widget-type-icon"
                      :style="{ backgroundColor: freshColors.primaryLight }">
                      <el-icon :size="18"
                        ><component :is="type.icon"
                      /></el-icon>
                    </div>
                    <div class="widget-type-info">
                      <div class="widget-type-name">{{ type.label }}</div>
                      <div class="widget-type-desc">
                        {{ type.description }}
                      </div>
                    </div>
                  </div>
                </el-dropdown-item>

                <el-dropdown-item divided disabled class="category-label">
                  <span class="category-title">{{ t('dashboard.screenCategory') }}</span>
                </el-dropdown-item>
                <!-- 大屏专用组件 -->
                <el-dropdown-item
                  v-for="type in screenWidgetTypes"
                  :key="type.value"
                  :command="type.value">
                  <div class="widget-type-item">
                    <div
                      class="widget-type-icon screen-widget-icon"
                      :style="{ backgroundColor: '#F0F9FF' }">
                      <el-icon :size="18" color="#0EA5E9"
                        ><component :is="type.icon"
                      /></el-icon>
                    </div>
                    <div class="widget-type-info">
                      <div class="widget-type-name">{{ type.label }}</div>
                      <div class="widget-type-desc">
                        {{ type.description }}
                      </div>
                    </div>
                  </div>
                </el-dropdown-item>

                <!-- 插件自定义组件（动态来源于插件注册表的 dashboard-widget 扩展点） -->
                <template v-if="pluginWidgetTypes.length > 0">
                  <el-dropdown-item divided disabled class="category-label">
                    <span class="category-title">{{ t('dashboard.pluginCategory') }}</span>
                  </el-dropdown-item>
                  <el-dropdown-item
                    v-for="type in pluginWidgetTypes"
                    :key="type.value"
                    :command="type.value">
                    <div class="widget-type-item">
                      <div
                        class="widget-type-icon screen-widget-icon"
                        :style="{ backgroundColor: '#F0F9FF' }">
                        <el-icon :size="18" color="#0EA5E9"
                          ><component :is="type.icon"
                        /></el-icon>
                      </div>
                      <div class="widget-type-info">
                        <div class="widget-type-name">{{ type.label }}</div>
                        <div class="widget-type-desc">
                          {{ type.description }}
                        </div>
                      </div>
                    </div>
                  </el-dropdown-item>
                </template>
              </el-dropdown-menu>
            </template>
          </el-dropdown>
          <el-button-group>
            <el-button
              v-if="currentDashboard && canManage"
              size="default"
              :title="t('dashboard.editCurrentDashboard')"
              @click="
                isEditingDashboard = true;
                isCreatingDashboard = false;
                dashboardForm = {
                  name: currentDashboard.name,
                  description: currentDashboard.description || '',
                };
              ">
              <el-icon><Edit /></el-icon>
              <span>{{ t('common.edit') }}</span>
            </el-button>
            <el-button
              v-if="currentDashboard && canManage"
              size="default"
              :title="t('dashboard.copyCurrentDashboard')"
              @click="duplicateDashboard(currentDashboard)">
              <el-icon><CopyDocument /></el-icon>
              <span>{{ t('common.duplicate') }}</span>
            </el-button>
            <!-- el-button size="default" @click="showDashboardManager = true">
                <el-icon><Management /></el-icon>
                <span>{{ t('dashboard.manage') }}</span>
              </el-button
            -->
            <el-button
              v-if="currentDashboard && canManage"
              size="default"
              :title="t('dashboard.shareCurrentDashboard')"
              @click="openShareDialog">
              <el-icon><Share /></el-icon>
              <span>{{ t('common.share.title') }}</span>
            </el-button>
            <el-button
              v-if="currentDashboard"
              size="default"
              :title="t('dashboard.previewDashboard')"
              @click="enterPreviewFromToolbar">
              <el-icon><View /></el-icon>
              <span>{{ t('dashboard.preview') }}</span>
            </el-button>
          </el-button-group>
        </div>

        <div class="toolbar-right">
          <!-- 布局控制按钮组 -->
          <template v-if="currentDashboard && canManage">
            <!--<el-divider direction="vertical" class="toolbar-divider" />
            <el-button-group class="layout-controls">
              <el-button
                size="default"
                :type="layoutType === 'grid' ? 'primary' : 'default'"
                @click="switchLayoutType('grid')">
                <el-icon><Grid /></el-icon>
                <span>{{ t('dashboard.grid') }}</span>
              </el-button>
              <el-button
                size="default"
                :type="layoutType === 'free' ? 'primary' : 'default'"
                @click="switchLayoutType('free')">
                <el-icon><Move /></el-icon>
                <span>{{ t('dashboard.free') }}</span>
              </el-button>
            </el-button-group>-->
            <el-button-group class="layout-controls">
              <template v-if="layoutType === 'grid'">
                <el-button
                  size="default"
                  :title="t('dashboard.switchTo12Cols')"
                  :type="gridColumns === 12 ? 'primary' : 'default'"
                  @click="switchGridColumns(12)">
                  {{ t('dashboard.column12') }}
                </el-button>
                <el-button
                  size="default"
                  :title="t('dashboard.switchTo24Cols')"
                  :type="gridColumns === 24 ? 'primary' : 'default'"
                  @click="switchGridColumns(24)">
                  {{ t('dashboard.column24') }}
                </el-button>
              </template>
              <el-button
                size="default"
                :title="t('dashboard.toggleGridLine')"
                :type="showGridLines ? 'primary' : 'default'"
                @click="showGridLines = !showGridLines">
                <el-icon><View /></el-icon>
                <span>{{ t('dashboard.gridLine') }}</span>
              </el-button>
            </el-button-group>
          </template>
        </div>
        </div>
        </transition>
      </div>

      <!-- 仪表盘内容 -->
      <div class="dashboard-content">
        <!-- 组件网格 -->
        <div
          class="widgets-grid"
          :class="{
            'grid-layout': layoutType === 'grid',
            'free-layout': layoutType === 'free',
            'show-grid-lines': isDesignMode && showGridLines && layoutType === 'grid',
            [`columns-${gridColumns}`]: layoutType === 'grid',
          }"
          :style="
            layoutType === 'free'
              ? {
                  position: 'relative',
                  height: '100%',
                  overflow: 'auto',
                }
              : {}
          ">
          <div
            v-for="widget in widgets"
            :key="widget.id"
            class="widget-card"
            :class="{
              selected: selectedWidget?.id === widget.id,
              resizing: resizingWidget === widget.id,
              dragging: draggingWidget === widget.id,
            }"
            :style="getWidgetStyle(widget)"
            @click="handleWidgetCardClick(widget)"
            @mousedown="(e) => startDrag(e, widget)">
            <div
              v-if="widget.config?.showHeader !== false"
              class="widget-header">
              <div class="widget-title-section">
                <span class="widget-title">{{ widget.title }}</span>
                <span
                  v-if="!isScreenWidget(widget.type) && !isPluginWidget(widget.type)"
                  class="widget-subtitle">
                  {{ getTableById(widget.tableId)?.name }}
                  <span class="subtitle-dot">·</span>
                  {{ getAggregationLabel(widget.aggregation) }}
                </span>
              </div>
              <div v-if="canManage && isDesignMode" class="widget-actions">
                <el-button
                  link
                  size="small"
                  class="delete-btn"
                  @click.stop="removeWidget(widget.id)">
                  <el-icon><Delete /></el-icon>
                </el-button>
              </div>
            </div>
            <!-- 标题栏隐藏时的悬浮删除按钮 -->
            <div v-else-if="canManage && isDesignMode" class="widget-floating-actions">
              <el-button
                link
                size="small"
                class="floating-delete-btn"
                @click.stop="removeWidget(widget.id)">
                <el-icon><Delete /></el-icon>
              </el-button>
            </div>
            <div
              :ref="
                (el) => el && chartContainers.set(widget.id, el as HTMLElement)
              "
              class="widget-body">
              <PluginDashboardWidget
                v-if="isPluginWidget(widget.type)"
                :plugin-id="(widget.config?.pluginId as string)"
                :base-id="baseStore.currentBase?.id || ''"
                :table-id="widget.tableId" />
            </div>
            <!-- 调整大小手柄 -->
            <div
              v-if="canManage && isDesignMode"
              class="resize-handle"
              :class="{ active: resizingWidget === widget.id }"
              @mousedown.stop="startResize($event, widget)">
              <el-icon><FullScreen /></el-icon>
            </div>
          </div>

          <!-- 空状态 -->
          <div v-if="widgets.length === 0" class="empty-dashboard">
            <div class="empty-illustration">
              <svg viewBox="0 0 200 160" fill="none">
                <rect
                  x="30"
                  y="40"
                  width="140"
                  height="100"
                  rx="12"
                  fill="#EFF6FF"
                  stroke="#3B82F6"
                  stroke-width="2"
                  stroke-dasharray="8 4" />
                <rect
                  x="50"
                  y="60"
                  width="60"
                  height="8"
                  rx="4"
                  fill="#3B82F6"
                  opacity="0.3" />
                <rect
                  x="50"
                  y="80"
                  width="100"
                  height="6"
                  rx="3"
                  fill="#9CA3AF"
                  opacity="0.3" />
                <rect
                  x="50"
                  y="95"
                  width="80"
                  height="6"
                  rx="3"
                  fill="#9CA3AF"
                  opacity="0.3" />
                <rect
                  x="50"
                  y="110"
                  width="90"
                  height="6"
                  rx="3"
                  fill="#9CA3AF"
                  opacity="0.3" />
                <circle cx="150" cy="50" r="15" fill="#10B981" opacity="0.2" />
                <path
                  d="M144 50L148 54L156 46"
                  stroke="#10B981"
                  stroke-width="2"
                  stroke-linecap="round"
                  stroke-linejoin="round" />
              </svg>
            </div>
            <h3 class="empty-title">{{
              isDesignMode
                ? t('dashboard.startCreateTitle')
                : t('dashboard.previewEmptyTitle')
            }}</h3>
            <p class="empty-desc">{{
              isDesignMode
                ? t('dashboard.startCreateDesc')
                : t('dashboard.previewEmptyDesc')
            }}</p>
            <template v-if="isDesignMode">
              <p v-if="!currentDashboard" class="empty-hint">
                {{ t('dashboard.createFirstDashboard') }}
              </p>
              <el-button
                v-else
                type="primary"
                class="create-dashboard-btn"
                @click="addWidget('bar')">
                <el-icon><Plus /></el-icon>
                {{ t('dashboard.addFirstWidget') }}
              </el-button>
              <h4 class="empty-title">{{ t('dashboard.or') }}</h4>
              <el-button
                v-if="currentDashboard"
                type="primary"
                class="create-dashboard-btn"
                size="default"
                :title="t('dashboard.createFromTemplate')"
                @click="showTemplateDialog = true">
                <el-icon><Grid /></el-icon>
                <span>{{ t('dashboard.useTemplate') }}</span>
              </el-button>
            </template>
            <!-- 预览模式空状态：为所有者提供「设计」入口 -->
            <el-button
              v-else-if="currentDashboard && isBaseOwner"
              type="primary"
              class="create-dashboard-btn"
              @click="enterDesignMode">
              <el-icon><Edit /></el-icon>
              {{ t('dashboard.design') }}
            </el-button>
          </div>
        </div>

        <!-- 配置面板 -->
        <div v-if="selectedWidget && isDesignMode" class="config-panel">
          <div class="panel-header">
            <div class="panel-title-wrapper">
              <div class="panel-icon">
                <el-icon><Setting /></el-icon>
              </div>
              <h3>{{ t('dashboard.widgetConfig') }}</h3>
            </div>
            <div class="panel-actions">
              <el-tag
                v-if="hasUnsavedChanges"
                size="small"
                type="warning"
                effect="light"
                >{{ t('dashboard.unsaved') }}</el-tag
              >
              <el-tag
                v-else-if="isSaving"
                size="small"
                type="info"
                effect="light"
                >{{ t('dashboard.saving') }}</el-tag
              >
              <el-tag v-else size="small" type="success" effect="light"
                >{{ t('common.saved') }}</el-tag
              >
              <el-button link class="close-btn" @click="selectedWidget = null">
                <el-icon><Close /></el-icon>
              </el-button>
            </div>
          </div>

          <el-scrollbar class="panel-content">
            <el-form label-position="top" size="small">
              <!-- 基础配置 -->
              <div class="config-section">
                <div class="section-title">
                  <span class="section-icon">📋</span>
                  {{ t('dashboard.basicConfig') }}
                </div>

                <el-form-item :label="t('dashboard.widgetTitle')">
                  <el-input
                    v-model="selectedWidget.title"
                    @input="onWidgetConfigChange()" />
                </el-form-item>

                <!-- 数据表选择 - 仅对需要数据的组件显示 -->
                <el-form-item
                  :label="t('dashboard.dataTable')"
                  v-if="
                    !isScreenWidget(selectedWidget!.type) ||
                    ['kpi', 'realtime'].includes(selectedWidget!.type)
                  ">
                  <el-select
                    :model-value="selectedWidget.tableId"
                    @update:model-value="
                      (val) => {
                        selectedWidget!.tableId = val;
                        handleTableChange(val);
                        debouncedSaveWidgets();
                      }
                    ">
                    <el-option
                      v-for="table in tables"
                      :key="table.id"
                      :label="table.name"
                      :value="table.id" />
                  </el-select>
                </el-form-item>
              </div>

              <!-- 数据配置 - 仅对需要数据的组件显示 -->
              <div
                class="config-section"
                v-if="
                  !isScreenWidget(selectedWidget!.type) ||
                  ['kpi', 'realtime'].includes(selectedWidget!.type)
                ">
                <div class="section-title">
                  <span class="section-icon">📊</span>
                  {{ t('dashboard.dataConfig') }}
                </div>

                <el-form-item :label="t('dashboard.groupFieldOptional')">
                  <el-select
                    v-model="selectedWidget.groupBy"
                    clearable
                    :placeholder="t('dashboard.noGroup')"
                    @change="onWidgetConfigChange()">
                    <el-option
                      v-for="field in fields.filter(
                        (f) => f.tableId === selectedWidget!.tableId,
                      )"
                      :key="field.id"
                      :label="field.name"
                      :value="field.id">
                      <el-icon class="field-icon">
                        <CollectionTag
                          v-if="
                            field.type === FieldType.SINGLE_SELECT ||
                            field.type === FieldType.MULTI_SELECT
                          " />
                        <Calendar v-else-if="field.type === FieldType.DATE" />
                        <Sort v-else-if="field.type === FieldType.NUMBER" />
                        <Document v-else />
                      </el-icon>
                      {{ field.name }}
                    </el-option>
                  </el-select>
                </el-form-item>

                <el-form-item :label="t('dashboard.valueField')">
                  <el-select
                    v-model="selectedWidget!.fieldId"
                    :placeholder="t('dashboard.selectField')"
                    @change="onWidgetConfigChange()">
                    <el-option
                      v-for="field in fields.filter(
                        (f) => f.tableId === selectedWidget!.tableId,
                      )"
                      :key="field.id"
                      :label="field.name"
                      :value="field.id">
                      <el-icon class="field-icon">
                        <CollectionTag
                          v-if="
                            field.type === FieldType.SINGLE_SELECT ||
                            field.type === FieldType.MULTI_SELECT
                          " />
                        <Calendar v-else-if="field.type === FieldType.DATE" />
                        <Sort v-else-if="field.type === FieldType.NUMBER" />
                        <Document v-else />
                      </el-icon>
                      {{ field.name }}
                    </el-option>
                  </el-select>
                </el-form-item>

                <el-form-item :label="t('dashboard.aggregation')">
                  <el-select
                    v-model="selectedWidget.aggregation"
                    @change="onWidgetConfigChange()">
                    <el-option
                      v-for="agg in filteredAggregationTypes"
                      :key="agg.value"
                      :label="agg.label"
                      :value="agg.value">
                      <div class="aggregation-option">
                        <span>{{ agg.label }}</span>
                        <span class="aggregation-desc">{{
                          agg.description
                        }}</span>
                      </div>
                    </el-option>
                  </el-select>
                  <div
                    v-if="
                      !canUseNumericAggregation &&
                      selectedWidget.aggregation !== 'count' &&
                      selectedWidget.aggregation !== 'countDistinct'
                    "
                    class="validation-warning">
                    <el-icon><Warning /></el-icon>
                    {{ t('dashboard.aggregationNotSupported') }}
                  </div>
                </el-form-item>
              </div>

              <!-- 大屏组件专用配置 -->
              <div
                v-if="isScreenWidget(selectedWidget!.type)"
                class="config-section">
                <div class="section-title">
                  <span class="section-icon">🖥️</span>
                  {{ t('dashboard.screenConfig') }}
                </div>

                <!-- 通用边框配置 -->
                <el-form-item :label="t('dashboard.borderSize')">
                  <el-select
                    v-model="(selectedWidget!.config as any).borderSize"
                    @change="onWidgetConfigChange()">
                    <el-option :label="t('dashboard.borderNone')" value="none" />
                    <el-option :label="t('dashboard.borderNarrow')" value="narrow" />
                    <el-option :label="t('dashboard.borderMedium')" value="medium" />
                    <el-option :label="t('dashboard.borderWide')" value="wide" />
                  </el-select>
                </el-form-item>

                <!-- 通用颜色配置 -->
                <el-form-item :label="t('dashboard.bgColor')">
                  <el-color-picker
                    v-model="(selectedWidget!.config as any).backgroundColor"
                    show-alpha
                    @change="onWidgetConfigChange()" />
                </el-form-item>
                <el-form-item :label="t('dashboard.textColor')">
                  <el-color-picker
                    v-model="(selectedWidget!.config as any).textColor"
                    @change="onWidgetConfigChange()" />
                </el-form-item>

                <!-- 时钟组件配置 -->
                <template v-if="selectedWidget!.type === 'clock'">
                  <el-form-item :label="t('dashboard.showTitleBar')">
                    <el-switch
                      v-model="(selectedWidget!.config as any).showHeader"
                      :default-value="false"
                      @change="onWidgetConfigChange()" />
                  </el-form-item>
                  <el-form-item :label="t('dashboard.timeFormat')">
                    <el-select
                      v-model="(selectedWidget!.config as any).timeFormat"
                      @change="onWidgetConfigChange()">
                      <el-option :label="t('dashboard.hour24')" value="24h" />
                      <el-option :label="t('dashboard.hour12')" value="12h" />
                    </el-select>
                  </el-form-item>
                  <el-form-item :label="t('dashboard.showSeconds')">
                    <el-switch
                      v-model="(selectedWidget!.config as any).showSeconds"
                      :default-value="true"
                      @change="onWidgetConfigChange()" />
                  </el-form-item>
                  <el-form-item :label="t('dashboard.showDate')">
                    <el-switch
                      v-model="(selectedWidget!.config as any).showDate"
                      :default-value="true"
                      @change="onWidgetConfigChange()" />
                  </el-form-item>
                  <el-form-item :label="t('dashboard.showWeekday')">
                    <el-switch
                      v-model="(selectedWidget!.config as any).showWeekday"
                      :default-value="true"
                      @change="onWidgetConfigChange()" />
                  </el-form-item>
                  <el-form-item :label="t('dashboard.timeFontSize')">
                    <el-slider
                      v-model="(selectedWidget!.config as any).timeFontSize"
                      :min="16"
                      :max="72"
                      :step="2"
                      @change="onWidgetConfigChange()" />
                  </el-form-item>
                  <el-form-item :label="t('dashboard.dateFontSize')">
                    <el-slider
                      v-model="(selectedWidget!.config as any).dateFontSize"
                      :min="10"
                      :max="32"
                      :step="1"
                      @change="onWidgetConfigChange()" />
                  </el-form-item>
                </template>

                <!-- 日期组件配置 -->
                <template v-if="selectedWidget!.type === 'date'">
                  <el-form-item :label="t('dashboard.showTitleBar')">
                    <el-switch
                      v-model="(selectedWidget!.config as any).showHeader"
                      :default-value="false"
                      @change="onWidgetConfigChange()" />
                  </el-form-item>
                  <el-form-item :label="t('dashboard.showWeekday')">
                    <el-switch
                      v-model="(selectedWidget!.config as any).showWeekday"
                      :default-value="true"
                      @change="onWidgetConfigChange()" />
                  </el-form-item>
                  <el-form-item :label="t('dashboard.dateFontSize')">
                    <el-slider
                      v-model="(selectedWidget!.config as any).monthFontSize"
                      :min="10"
                      :max="32"
                      :step="1"
                      @change="onWidgetConfigChange()" />
                  </el-form-item>
                </template>

                <!-- 跑马灯组件配置 -->
                <template v-if="selectedWidget!.type === 'marquee'">
                  <el-form-item :label="t('dashboard.showTitleBar')">
                    <el-switch
                      v-model="(selectedWidget!.config as any).showHeader"
                      :default-value="false"
                      @change="onWidgetConfigChange()" />
                  </el-form-item>
                  <el-form-item :label="t('dashboard.showContent')">
                    <el-input
                      v-model="(selectedWidget!.config as any).content"
                      :placeholder="t('dashboard.scrollContentPlaceholder')"
                      @input="onWidgetConfigChange()" />
                  </el-form-item>
                  <el-form-item :label="t('dashboard.scrollSpeed')">
                    <el-slider
                      v-model="(selectedWidget!.config as any).speed"
                      :min="1"
                      :max="10"
                      :step="1"
                      @change="onWidgetConfigChange()" />
                  </el-form-item>
                  <el-form-item :label="t('dashboard.scrollDirection')">
                    <el-select
                      v-model="(selectedWidget!.config as any).direction"
                      @change="onWidgetConfigChange()">
                      <el-option :label="t('dashboard.scrollLeft')" value="left" />
                      <el-option :label="t('dashboard.scrollRight')" value="right" />
                    </el-select>
                  </el-form-item>
                  <el-form-item :label="t('dashboard.textFontSize')">
                    <el-slider
                      v-model="(selectedWidget!.config as any).fontSize"
                      :min="12"
                      :max="48"
                      :step="1"
                      @change="onWidgetConfigChange()" />
                  </el-form-item>
                </template>

                <!-- KPI 组件配置 -->
                <template v-if="selectedWidget!.type === 'kpi'">
                  <el-form-item :label="t('dashboard.prefix')">
                    <el-input
                      v-model="(selectedWidget!.config as any).prefix"
                      :placeholder="t('dashboard.prefixPlaceholder')"
                      @input="onWidgetConfigChange()" />
                  </el-form-item>
                  <el-form-item :label="t('dashboard.suffix')">
                    <el-input
                      v-model="(selectedWidget!.config as any).suffix"
                      :placeholder="t('dashboard.suffixPlaceholder')"
                      @input="onWidgetConfigChange()" />
                  </el-form-item>
                  <el-form-item :label="t('dashboard.showTrend')">
                    <el-switch
                      v-model="(selectedWidget!.config as any).showTrend"
                      @change="onWidgetConfigChange()" />
                  </el-form-item>
                  <el-form-item :label="t('dashboard.showTarget')">
                    <el-switch
                      v-model="(selectedWidget!.config as any).showTarget"
                      @change="onWidgetConfigChange()" />
                  </el-form-item>
                  <el-form-item
                    v-if="(selectedWidget!.config as any).showTarget"
                    :label="t('dashboard.targetValue')">
                    <el-input-number
                      v-model="(selectedWidget!.config as any).targetValue"
                      :min="0"
                      @change="onWidgetConfigChange()" />
                  </el-form-item>
                </template>

                <!-- 实时数据流配置 -->
                <template v-if="selectedWidget!.type === 'realtime'">
                  <el-form-item :label="t('dashboard.chartType')">
                    <el-select
                      v-model="(selectedWidget!.config as any).chartType"
                      @change="onWidgetConfigChange()">
                      <el-option :label="t('dashboard.lineChart')" value="line" />
                      <el-option :label="t('dashboard.areaChart')" value="area" />
                    </el-select>
                  </el-form-item>
                  <el-form-item :label="t('dashboard.maxDataPoints')">
                    <el-slider
                      v-model="(selectedWidget!.config as any).maxDataPoints"
                      :min="10"
                      :max="200"
                      :step="10"
                      @change="onWidgetConfigChange()" />
                  </el-form-item>
                  <el-form-item :label="t('dashboard.smoothCurve')">
                    <el-switch
                      v-model="(selectedWidget!.config as any).smooth"
                      :default-value="true"
                      @change="onWidgetConfigChange()" />
                  </el-form-item>
                </template>

                <!-- 标题文字组件配置 -->
                <template v-if="selectedWidget!.type === 'text'">
                  <el-form-item :label="t('dashboard.showTitleBar')">
                    <el-switch
                      v-model="(selectedWidget!.config as any).showHeader"
                      :default-value="false"
                      @change="onWidgetConfigChange()" />
                  </el-form-item>
                  <el-form-item :label="t('dashboard.mainTitleText')">
                    <el-input
                      v-model="(selectedWidget!.config as any).text"
                      :placeholder="t('dashboard.mainTitlePlaceholder')"
                      @input="onWidgetConfigChange()" />
                  </el-form-item>
                  <el-form-item :label="t('dashboard.subTitleText')">
                    <el-input
                      v-model="(selectedWidget!.config as any).subtitle"
                      :placeholder="t('dashboard.subTitlePlaceholder')"
                      @input="onWidgetConfigChange()" />
                  </el-form-item>
                  <el-form-item :label="t('dashboard.mainTitleFontSize')">
                    <el-slider
                      v-model="(selectedWidget!.config as any).fontSize"
                      :min="16"
                      :max="120"
                      :step="2"
                      @change="onWidgetConfigChange()" />
                  </el-form-item>
                  <el-form-item :label="t('dashboard.subTitleFontSize')">
                    <el-slider
                      v-model="(selectedWidget!.config as any).subtitleFontSize"
                      :min="10"
                      :max="48"
                      :step="1"
                      @change="onWidgetConfigChange()" />
                  </el-form-item>
                  <el-form-item :label="t('dashboard.fontWeight')">
                    <el-select
                      v-model="(selectedWidget!.config as any).fontWeight"
                      @change="onWidgetConfigChange()">
                      <el-option :label="t('dashboard.normal')" value="normal" />
                      <el-option :label="t('dashboard.medium')" value="500" />
                      <el-option :label="t('dashboard.fontWeightBold')" value="bold" />
                      <el-option :label="t('dashboard.fontWeightExtraBold')" value="800" />
                    </el-select>
                  </el-form-item>
                  <el-form-item :label="t('dashboard.textAlign')">
                    <el-radio-group
                      v-model="(selectedWidget!.config as any).textAlign"
                      @change="onWidgetConfigChange()">
                      <el-radio-button value="left">{{ t('dashboard.alignLeft') }}</el-radio-button>
                      <el-radio-button value="center">{{ t('dashboard.alignCenter') }}</el-radio-button>
                      <el-radio-button value="right">{{ t('dashboard.alignRight') }}</el-radio-button>
                    </el-radio-group>
                  </el-form-item>
                  <el-form-item :label="t('dashboard.mainTitleColor')">
                    <el-color-picker
                      v-model="(selectedWidget!.config as any).textColor"
                      @change="onWidgetConfigChange()" />
                  </el-form-item>
                  <el-form-item :label="t('dashboard.subTitleColor')">
                    <el-color-picker
                      v-model="(selectedWidget!.config as any).subtitleColor"
                      @change="onWidgetConfigChange()" />
                  </el-form-item>
                  <el-form-item :label="t('dashboard.bgStyle')">
                    <el-select
                      v-model="(selectedWidget!.config as any).backgroundStyle"
                      @change="onWidgetConfigChange()">
                      <el-option :label="t('dashboard.gradient')" value="gradient" />
                      <el-option :label="t('dashboard.solid')" value="solid" />
                      <el-option :label="t('dashboard.transparent')" value="transparent" />
                    </el-select>
                  </el-form-item>
                  <el-form-item :label="t('dashboard.letterSpacing')">
                    <el-slider
                      v-model="(selectedWidget!.config as any).letterSpacing"
                      :min="0"
                      :max="20"
                      :step="1"
                      @change="onWidgetConfigChange()" />
                  </el-form-item>
                  <el-form-item :label="t('dashboard.rowHeight')">
                    <el-slider
                      v-model="(selectedWidget!.config as any).lineHeight"
                      :min="1"
                      :max="2.5"
                      :step="0.1"
                      @change="onWidgetConfigChange()" />
                  </el-form-item>
                  <el-form-item :label="t('dashboard.textShadow')">
                    <el-switch
                      v-model="(selectedWidget!.config as any).textShadow"
                      :default-value="true"
                      @change="onWidgetConfigChange()" />
                  </el-form-item>
                </template>
              </div>

              <!-- 样式配置 -->
              <div
                v-if="!isScreenWidget(selectedWidget!.type)"
                class="config-section">
                <div class="section-title">
                  <span class="section-icon">🎨</span>
                  {{ t('dashboard.styleConfig') }}
                </div>

                <el-form-item
                  :label="t('dashboard.showLegend')"
                  v-if="
                    selectedWidget!.type !== 'number' &&
                    selectedWidget!.type !== 'table'
                  ">
                  <el-switch
                    v-model="(selectedWidget!.config as any).showLegend"
                    @change="onWidgetConfigChange()" />
                </el-form-item>

                <el-form-item
                  :label="t('dashboard.showValueLabel')"
                  v-if="
                    selectedWidget!.type === 'bar' ||
                    selectedWidget!.type === 'pie'
                  ">
                  <el-switch
                    v-model="(selectedWidget!.config as any).showLabel"
                    @change="onWidgetConfigChange()" />
                </el-form-item>

                <el-form-item
                  :label="t('dashboard.valueFontSize')"
                  v-if="selectedWidget!.type === 'number'">
                  <el-slider
                    v-model="(selectedWidget!.config as any).valueFontSize"
                    :min="24"
                    :max="96"
                    :step="2"
                    @change="onWidgetConfigChange()" />
                </el-form-item>

                <el-form-item
                  :label="t('dashboard.numberTextAlign')"
                  v-if="selectedWidget!.type === 'number'">
                  <el-select
                    v-model="(selectedWidget!.config as any).textAlign"
                    @change="onWidgetConfigChange()">
                    <el-option :label="t('dashboard.alignLeft')" value="left" />
                    <el-option :label="t('dashboard.alignCenter')" value="center" />
                    <el-option :label="t('dashboard.alignRight')" value="right" />
                  </el-select>
                </el-form-item>

                <el-form-item
                  :label="t('dashboard.numberValueColor')"
                  v-if="selectedWidget!.type === 'number'">
                  <el-color-picker
                    v-model="(selectedWidget!.config as any).valueColor"
                    @change="onWidgetConfigChange()" />
                </el-form-item>

                <el-form-item
                  :label="t('dashboard.numberLabel')"
                  v-if="selectedWidget!.type === 'number'">
                  <el-input
                    v-model="(selectedWidget!.config as any).numberLabel"
                    :placeholder="t('dashboard.numberLabelPlaceholder')"
                    @input="onWidgetConfigChange()" />
                </el-form-item>

                <el-form-item
                  :label="t('dashboard.showNumberLabel')"
                  v-if="selectedWidget!.type === 'number'">
                  <el-switch
                    :model-value="(selectedWidget!.config as any).showNumberLabel !== false"
                    @change="(val) => { (selectedWidget!.config as any).showNumberLabel = val; onWidgetConfigChange(); }" />
                </el-form-item>

                <el-form-item
                  :label="t('dashboard.smoothCurve')"
                  v-if="
                    selectedWidget!.type === 'line' ||
                    selectedWidget!.type === 'area'
                  ">
                  <el-switch
                    v-model="(selectedWidget!.config as any).smooth"
                    @change="onWidgetConfigChange()" />
                </el-form-item>
              </div>

              <!-- 组件大小 -->
              <div class="config-section">
                <div class="section-title">
                  <span class="section-icon">📐</span>
                  {{ t('dashboard.widgetSize') }}
                </div>

                <el-form-item :label="t('dashboard.widthCols')">
                  <el-slider
                    v-model="selectedWidget.position.w"
                    :min="2"
                    :max="gridColumns"
                    :step="1"
                    show-stops
                    @change="onWidgetConfigChange()" />
                </el-form-item>

                <el-form-item :label="t('dashboard.heightRows')">
                  <el-slider
                    v-model="selectedWidget.position.h"
                    :min="1"
                    :max="8"
                    :step="1"
                    show-stops
                    @change="onWidgetConfigChange()" />
                </el-form-item>
              </div>

              <!-- 保存按钮 -->
              <div class="config-section save-section">
                <el-button
                  type="primary"
                  :loading="isSaving"
                  :disabled="!hasUnsavedChanges"
                  @click="saveWidgets()"
                  class="save-btn">
                  <el-icon><Check /></el-icon>
                  <span>{{
                    isSaving
                      ? t('dashboard.saving')
                      : hasUnsavedChanges
                        ? t('dashboard.saveNow')
                        : t('common.saved')
                  }}</span>
                </el-button>
              </div>
            </el-form>
          </el-scrollbar>
        </div>
      </div>

      <!-- 仪表盘管理对话框 -->
      <el-dialog
        v-model="showDashboardManager"
        :title="t('dashboard.dashboardManage')"
        width="680px"
        destroy-on-close
        class="dashboard-manager-dialog">
        <div class="dashboard-manager">
          <div class="manager-header">
            <el-button
              type="primary"
              class="create-btn"
              @click="
                isEditingDashboard = true;
                isCreatingDashboard = true;
                dashboardForm = { name: '', description: '' };
              ">
              <el-icon><Plus /></el-icon>
              {{ t('common.createDashboard') }}
            </el-button>
          </div>

          <el-table
            :data="dashboards"
            style="width: 100%"
            class="manager-table">
            <el-table-column prop="name" :label="t('common.name')" min-width="160">
              <template #default="{ row }">
                <div class="dashboard-name-cell">
                  <div class="dashboard-icon">
                    <el-icon><DataAnalysis /></el-icon>
                  </div>
                  <span>{{ row.name }}</span>
                  <el-tag
                    v-if="row.id === currentDashboard?.id"
                    size="small"
                    type="primary"
                    effect="light"
                    >{{ t('dashboard.current') }}</el-tag
                  >
                </div>
              </template>
            </el-table-column>
            <el-table-column
              prop="description"
              :label="t('common.desc')"
              min-width="180"
              show-overflow-tooltip />
            <el-table-column prop="updatedAt" :label="t('dashboard.updateTime')" width="140">
              <template #default="{ row }">
                {{ formatDateTime(row.updatedAt) }}
              </template>
            </el-table-column>
            <el-table-column :label="t('common.action')" width="180" fixed="right">
              <template #default="{ row }">
                <el-button
                  link
                  type="primary"
                  @click="
                    selectDashboard(row as Dashboard);
                    showDashboardManager = false;
                  ">
                  {{ t('dashboard.open') }}
                </el-button>
                <el-button link @click="duplicateDashboard(row as Dashboard)"
                  >{{ t('common.duplicate') }}</el-button
                >
                <el-button
                  link
                  type="danger"
                  @click="handleDeleteDashboard(row as Dashboard)"
                  >{{ t('common.delete') }}</el-button
                >
              </template>
            </el-table-column>
          </el-table>
        </div>
      </el-dialog>

      <!-- 创建/编辑仪表盘对话框 -->
      <el-dialog
        v-model="isEditingDashboard"
        :title="isCreatingDashboard ? t('common.createDashboard') : t('dashboard.editDashboard')"
        width="480px"
        destroy-on-close
        class="dashboard-form-dialog"
        @closed="isCreatingDashboard = false">
        <el-form label-position="top" class="compact-form">
          <el-form-item :label="t('dashboard.dashboardName')" required>
            <el-input
              v-model="dashboardForm.name"
              :placeholder="t('dashboard.dashboardNamePlaceholder')"
              maxlength="50"
              show-word-limit
              @keyup.enter="
                isCreatingDashboard ? createDashboard() : updateDashboard()
              " />
          </el-form-item>
          <el-form-item :label="t('common.desc')">
            <el-input
              v-model="dashboardForm.description"
              type="textarea"
              :rows="3"
              :placeholder="t('dashboard.dashboardDescPlaceholder')"
              maxlength="200"
              show-word-limit />
          </el-form-item>
        </el-form>
        <template #footer>
          <el-button @click="isEditingDashboard = false">{{ t('common.cancel') }}</el-button>
          <el-button
            type="primary"
            class="confirm-btn"
            @click="isCreatingDashboard ? createDashboard() : updateDashboard()"
            :disabled="!dashboardForm.name.trim()">
            {{ isCreatingDashboard ? t('common.create') : t('dashboard.save') }}
          </el-button>
        </template>
      </el-dialog>

      <!-- 侧边栏编辑仪表盘对话框 -->
      <el-dialog
        v-model="isEditingSidebarDashboard"
        :title="t('dashboard.editDashboard')"
        width="480px"
        destroy-on-close
        class="dashboard-form-dialog">
        <el-form label-position="top" class="compact-form">
          <el-form-item :label="t('dashboard.dashboardName')" required>
            <el-input
              v-model="sidebarDashboardForm.name"
              :placeholder="t('dashboard.dashboardNamePlaceholder')"
              maxlength="50"
              show-word-limit />
          </el-form-item>
          <el-form-item :label="t('common.desc')">
            <el-input
              v-model="sidebarDashboardForm.description"
              type="textarea"
              :rows="3"
              :placeholder="t('dashboard.dashboardDescPlaceholder')"
              maxlength="200"
              show-word-limit />
          </el-form-item>
        </el-form>
        <template #footer>
          <el-button @click="isEditingSidebarDashboard = false">{{ t('common.cancel') }}</el-button>
          <el-button
            type="primary"
            class="confirm-btn"
            @click="handleEditSidebarDashboard"
            :disabled="!sidebarDashboardForm.name.trim()">
            {{ t('common.save') }}
          </el-button>
        </template>
      </el-dialog>

      <!-- 侧边栏编辑数据表对话框 -->
      <el-dialog
        v-model="isEditingSidebarTable"
        :title="t('dashboard.editTable')"
        width="480px"
        destroy-on-close
        class="dashboard-form-dialog">
        <el-form label-position="top" class="compact-form">
          <el-form-item :label="t('dashboard.tableName')" required>
            <el-input
              v-model="sidebarTableForm.name"
              :placeholder="t('dashboard.tableNamePlaceholder')"
              maxlength="50"
              show-word-limit />
          </el-form-item>
          <el-form-item :label="t('common.desc')">
            <el-input
              v-model="sidebarTableForm.description"
              type="textarea"
              :rows="3"
              :placeholder="t('dashboard.tableDescPlaceholder')"
              maxlength="200"
              show-word-limit />
          </el-form-item>
        </el-form>
        <template #footer>
          <el-button @click="isEditingSidebarTable = false">{{ t('common.cancel') }}</el-button>
          <el-button
            type="primary"
            class="confirm-btn"
            @click="handleEditSidebarTable"
            :disabled="!sidebarTableForm.name.trim()">
            {{ t('common.save') }}
          </el-button>
        </template>
      </el-dialog>

      <!-- 模板管理对话框 -->
      <DashboardTemplateDialog
        v-model:visible="showTemplateDialog"
        :current-dashboard="currentDashboard || undefined"
        @apply="applyTemplate" />

      <!-- 分享对话框 -->
      <DashboardShareDialog
        v-model:visible="showShareDialog"
        :dashboard-id="currentDashboard?.id || ''"
        :dashboard-name="currentDashboard?.name || ''"
        @created="onShareCreated" />

    <!-- 创建数据表对话框 -->
    <el-dialog destroy-on-close
      v-model="createTableDialogVisible"
      :title="t('dashboard.newTable')"
      width="500px"
      :close-on-click-modal="false"
      @close="closeCreateTableDialog">
      <el-form label-width="80px" @submit.prevent>
        <el-form-item :label="t('common.name')" required>
          <el-input
            v-model="createTableForm.name"
            :placeholder="t('dashboard.tableNamePlaceholder')"
            maxlength="50"
            show-word-limit />
        </el-form-item>
        <el-form-item :label="t('common.desc')">
          <el-input
            v-model="createTableForm.description"
            type="textarea"
            :placeholder="t('dashboard.tableDescPlaceholder')"
            :rows="3"
            maxlength="200"
            show-word-limit />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="closeCreateTableDialog">{{ t('common.cancel') }}</el-button>
        <el-button type="primary" @click="handleCreateTable">{{ t('common.create') }}</el-button>
      </template>
    </el-dialog>

    <!-- Excel导入创建数据表对话框 -->
    <ExcelImportCreateDialog
      v-model:visible="excelImportCreateDialogVisible"
      :base-id="baseStore.currentBase?.id || ''"
      @created="handleExcelImportCreated" />
  </div>
  </div>
</template>

<script lang="ts">
import {
  Plus,
  Delete,
  DataAnalysis,
  ArrowDown,
  Edit,
  CopyDocument,
  Close,
  FullScreen,
  CollectionTag,
  Calendar,
  Sort,
  Document,
  Warning,
  Check,
  Share,
  Setting,
  Grid,
  View,
  // 大屏组件图标 - 在模板中动态使用
  Clock as _Clock,
  ChatDotRound as _ChatDotRound,
  VideoPlay as _VideoPlay,
  TrendCharts as _TrendCharts,
} from "@element-plus/icons-vue";

export default {
  name: "DashboardView",
};
</script>

<style lang="scss" scoped>
// 清新配色变量
$primary: #3b82f6;
$primary-light: #eff6ff;
$primary-dark: #2563eb;
$success: #10b981;
$warning: #f59e0b;
$danger: #ef4444;
$gray-50: #f9fafb;
$gray-100: #f3f4f6;
$gray-200: #e5e7eb;
$gray-300: #d1d5db;
$gray-400: #9ca3af;
$gray-500: #6b7280;
$gray-600: #4b5563;
$gray-700: #374151;
$gray-800: #1f2937;

.dashboard-view {
  display: flex;
  height: 100%;
  background: linear-gradient(180deg, $gray-50 0%, #ffffff 100%);
  position: relative;
}

// 骨架屏样式
.skeleton-overlay {
  position: absolute;
  top: 0;
  left: 0;
  right: 0;
  bottom: 0;
  background: linear-gradient(180deg, $gray-50 0%, #ffffff 100%);
  z-index: 1000;
  overflow: hidden;
}

.skeleton-container {
  padding: 24px;
  height: 100%;
}

.skeleton-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 24px;
  padding: 16px 20px;
  background: white;
  border-radius: 12px;
  box-shadow: 0 1px 3px rgba(0, 0, 0, 0.05);
}

.skeleton-title {
  width: 160px;
  height: 24px;
  background: linear-gradient(
    90deg,
    $gray-200 25%,
    $gray-100 50%,
    $gray-200 75%
  );
  background-size: 200% 100%;
  border-radius: 6px;
  animation: shimmer 1.5s infinite;
}

.skeleton-actions {
  display: flex;
  gap: 12px;
}

.skeleton-btn {
  width: 80px;
  height: 36px;
  background: linear-gradient(
    90deg,
    $gray-200 25%,
    $gray-100 50%,
    $gray-200 75%
  );
  background-size: 200% 100%;
  border-radius: 8px;
  animation: shimmer 1.5s infinite;
}

.skeleton-grid {
  display: grid;
  grid-template-columns: repeat(12, 1fr);
  grid-auto-rows: 80px;
  gap: 16px;
}

.skeleton-card {
  grid-column: span 6;
  grid-row: span 4;
  background: white;
  border-radius: 12px;
  padding: 16px;
  box-shadow: 0 1px 3px rgba(0, 0, 0, 0.05);
}

.skeleton-card-header {
  margin-bottom: 16px;
}

.skeleton-text {
  width: 120px;
  height: 16px;
  background: linear-gradient(
    90deg,
    $gray-200 25%,
    $gray-100 50%,
    $gray-200 75%
  );
  background-size: 200% 100%;
  border-radius: 4px;
  animation: shimmer 1.5s infinite;
  margin-bottom: 8px;

  &.short {
    width: 80px;
    height: 12px;
  }
}

.skeleton-card-body {
  height: calc(100% - 60px);
}

.skeleton-chart {
  width: 100%;
  height: 100%;
  background: linear-gradient(
    90deg,
    $gray-100 25%,
    $gray-50 50%,
    $gray-100 75%
  );
  background-size: 200% 100%;
  border-radius: 8px;
  animation: shimmer 1.5s infinite;
}

@keyframes shimmer {
  0% {
    background-position: -200% 0;
  }
  100% {
    background-position: 200% 0;
  }
}

.dashboard-main {
  flex: 1;
  display: flex;
  flex-direction: column;
  overflow: hidden;
}

// 工具栏
.dashboard-toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: $spacing-sm $spacing-xl;
  background: white;
  border-bottom: 1px solid $gray-200;
  flex-shrink: 0;
  position: sticky;
  top: 0;
  z-index: 10;
  box-shadow: 0 1px 3px rgba(0, 0, 0, 0.05);

  // 预览/设计两种模式的工具栏行，占满宽度保证左右分布
  .toolbar-row {
    display: flex;
    align-items: center;
    justify-content: space-between;
    width: 100%;
    gap: 16px;
  }

  .mode-tag {
    flex-shrink: 0;
  }

  // 预览模式的仪表盘名称展示
  .preview-dashboard-name {
    display: flex;
    align-items: center;
    min-width: 0;

    .dashboard-name {
      font-size: 16px;
      font-weight: 600;
      color: $gray-800;
      @include text-ellipsis;
    }
  }

  .toolbar-left {
    display: flex;
    align-items: center;
    gap: 16px;
  }

  .toolbar-right {
    display: flex;
    align-items: center;
    gap: 8px;
  }
}

// 预览/设计模式切换过渡
.mode-fade-enter-active,
.mode-fade-leave-active {
  transition: opacity 0.18s ease, transform 0.18s ease;
}

.mode-fade-enter-from {
  opacity: 0;
  transform: translateY(-4px);
}

.mode-fade-leave-to {
  opacity: 0;
  transform: translateY(4px);
}

.dashboard-selector {
  font-size: 16px;
  font-weight: 600;
  color: $gray-800;
  padding: 8px 12px;
  border-radius: 10px;
  transition: all 0.2s ease;

  &:hover {
    background: $gray-100;
  }

  .selector-icon {
    width: 32px;
    height: 32px;
    display: flex;
    align-items: center;
    justify-content: center;
    background: linear-gradient(135deg, $primary 0%, #6366f1 100%);
    border-radius: 8px;
    color: white;
    margin-right: 10px;
  }

  .dashboard-name {
    margin: 0 8px;
  }

  .dropdown-icon {
    font-size: 12px;
    color: $gray-400;
  }
}

.toolbar-divider {
  height: 24px;
  background: $gray-200;
}

.add-widget-btn {
  padding: 0 16px;
  border-radius: 10px;
  font-size: 14px;
  font-weight: 500;
  background: linear-gradient(135deg, $primary 0%, #6366f1 100%);
  border: none;
  color: white;
  box-shadow: 0 4px 14px rgba($primary, 0.35);
  transition: all 0.3s ease;
  display: inline-flex;
  align-items: center;
  gap: 6px;

  &:hover {
    transform: translateY(-2px);
    box-shadow: 0 6px 20px rgba($primary, 0.45);
    color: white;
  }

  &:active {
    transform: translateY(0);
    box-shadow: 0 2px 8px rgba($primary, 0.3);
  }

  .el-icon {
    font-size: 16px;
  }

  .dropdown-icon {
    font-size: 12px;
  }
}

.share-btn {
  height: 40px;
  padding: 0 16px;
  border-radius: 10px;
  font-size: 14px;
  font-weight: 500;
  background: linear-gradient(135deg, $success 0%, #34d399 100%);
  border: none;
  color: white;
  box-shadow: 0 4px 14px rgba($success, 0.35);
  transition: all 0.3s ease;
  display: inline-flex;
  align-items: center;
  gap: 6px;

  &:hover {
    transform: translateY(-2px);
    box-shadow: 0 6px 20px rgba($success, 0.45);
    color: white;
  }

  &:active {
    transform: translateY(0);
    box-shadow: 0 2px 8px rgba($success, 0.3);
  }

  .el-icon {
    font-size: 16px;
  }
}

// 布局控制按钮组（在顶部工具栏中）
.layout-controls {
  display: flex;
  align-items: center;
}

// 组件类型菜单
.widget-type-menu {
  padding: 8px;

  .widget-type-item {
    display: flex;
    align-items: center;
    gap: 12px;
    padding: 8px 4px;

    .widget-type-icon {
      width: 36px;
      height: 36px;
      display: flex;
      align-items: center;
      justify-content: center;
      border-radius: 8px;
      color: $primary;
    }

    .widget-type-info {
      .widget-type-name {
        font-weight: 600;
        color: $gray-800;
        font-size: 14px;
      }

      .widget-type-desc {
        font-size: 12px;
        color: $gray-500;
        margin-top: 2px;
      }
    }
  }
}

// 响应式设计
@media (max-width: 768px) {
  .layout-controls {
    flex-wrap: wrap;
    gap: $spacing-sm;
    width: 100%;
    justify-content: center;

    .el-radio-group {
      .el-radio-button {
        .el-radio-button__inner {
          padding: $spacing-xs $spacing-md;
          font-size: 12px;
        }
      }
    }

    .grid-lines-checkbox {
      .el-checkbox__label {
        font-size: 12px;
      }
    }
  }
}

@media (max-width: 480px) {
  .layout-controls {
    .el-radio-group {
      padding: 2px;

      .el-radio-button {
        .el-radio-button__inner {
          padding: $spacing-xs $spacing-sm;
          font-size: 11px;
        }
      }
    }
  }
}

// 内容区域
.dashboard-content {
  flex: 1;
  display: flex;
  flex-direction: row;
  overflow: hidden;
  min-height: 0;
}

// 组件网格
.widgets-grid {
  flex: 1;
  padding: 24px;
  display: grid;
  grid-auto-rows: 80px;
  gap: 16px;
  overflow-y: auto;
  overflow-x: hidden;
  align-content: start;
  min-height: 0;

  // 网格布局模式
  &.grid-layout {
    // 12列网格
    &.columns-12 {
      grid-template-columns: repeat(12, 1fr);
    }

    // 24列网格
    &.columns-24 {
      grid-template-columns: repeat(24, 1fr);
    }

    // 显示网格线
    &.show-grid-lines {
      background-image:
        linear-gradient(to right, $gray-200 1px, transparent 1px),
        linear-gradient(to bottom, $gray-200 1px, transparent 1px);
      background-size: calc(100% / 12) 80px;

      &.columns-24 {
        background-size: calc(100% / 24) 80px;
      }
    }
  }

  // 自由布局模式
  &.free-layout {
    display: block;
    position: relative;
    min-height: 800px;

    .widget-card {
      position: absolute;
      margin: 0;
      cursor: move;

      &:hover {
        transform: none;
        box-shadow: 0 8px 16px -4px rgba(0, 0, 0, 0.15);
      }

      &.dragging {
        opacity: 0.8;
        cursor: grabbing;
        box-shadow: 0 16px 32px -8px rgba(0, 0, 0, 0.2);
        z-index: 1000 !important;
      }
    }
  }
}

// 组件卡片 - 清新风格
.widget-card {
  background: white;
  border-radius: 12px;
  border: 1px solid $gray-200;
  overflow: hidden;
  display: flex;
  flex-direction: column;
  transition: all 0.25s cubic-bezier(0.4, 0, 0.2, 1);
  position: relative;
  // min-height: 160px;
  box-shadow: 0 1px 3px rgba(0, 0, 0, 0.05);

  &:hover {
    transform: translateY(-3px);
    box-shadow: 0 12px 24px -8px rgba(0, 0, 0, 0.1);
    border-color: $gray-300;

    .widget-actions {
      opacity: 1;
      transform: translateY(0);
    }

    .resize-handle {
      opacity: 1;
    }
  }

  &.selected {
    border-color: $primary;
    box-shadow:
      0 0 0 3px rgba($primary, 0.15),
      0 12px 24px -8px rgba(0, 0, 0, 0.1);
  }

  &.resizing {
    opacity: 0.85;
    border-color: $primary;
    box-shadow: 0 0 0 3px rgba($primary, 0.25);
    cursor: se-resize;
  }
}

.widget-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 14px 16px;
  border-bottom: 1px solid $gray-100;
  background: linear-gradient(180deg, $gray-50 0%, white 100%);

  .widget-title-section {
    display: flex;
    flex-direction: column;
    gap: 4px;
    min-width: 0;

    .widget-title {
      font-weight: 600;
      color: $gray-800;
      font-size: 15px;
      white-space: nowrap;
      overflow: hidden;
      text-overflow: ellipsis;
    }

    .widget-subtitle {
      font-size: 12px;
      color: $gray-500;
      white-space: nowrap;
      overflow: hidden;
      text-overflow: ellipsis;
      display: flex;
      align-items: center;
      gap: 4px;

      .subtitle-dot {
        color: $gray-400;
      }
    }
  }

  .widget-actions {
    display: flex;
    gap: 4px;
    opacity: 0;
    transform: translateY(4px);
    transition: all 0.2s ease;

    .delete-btn {
      padding: 6px;
      color: $gray-400;
      transition: all 0.2s;

      &:hover {
        color: $danger;
        background: rgba($danger, 0.1);
      }
    }
  }
}

// 标题栏隐藏时的悬浮操作按钮
.widget-floating-actions {
  position: absolute;
  top: 8px;
  right: 8px;
  z-index: 10;
  opacity: 0;
  transform: translateY(-4px);
  transition: all 0.2s ease;

  .floating-delete-btn {
    padding: 6px;
    color: $gray-400;
    background: rgba(255, 255, 255, 0.9);
    border-radius: 6px;
    box-shadow: 0 2px 6px rgba(0, 0, 0, 0.1);
    transition: all 0.2s;

    &:hover {
      color: $danger;
      background: rgba($danger, 0.1);
    }
  }
}

// 鼠标悬停时显示悬浮按钮
.widget-card:hover {
  .widget-floating-actions {
    opacity: 1;
    transform: translateY(0);
  }
}

.widget-body {
  flex: 1;
  padding: $spacing-xs;
  min-height: 0;
  position: relative;
}

// 调整大小手柄
.resize-handle {
  position: absolute;
  right: 6px;
  bottom: 6px;
  width: 24px;
  height: 24px;
  display: flex;
  align-items: center;
  justify-content: center;
  cursor: se-resize;
  color: $gray-400;
  opacity: 0;
  transition: all 0.2s ease;
  background: white;
  border-radius: 6px;
  box-shadow: 0 2px 6px rgba(0, 0, 0, 0.1);

  &:hover,
  &.active {
    color: $primary;
    background: $primary-light;
  }
}

// 空状态 - 插画风格
.empty-dashboard {
  grid-column: 1 / -1;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  min-height: 500px;
  text-align: center;

  .empty-illustration {
    width: 200px;
    height: 160px;
    margin-bottom: 24px;

    svg {
      width: 100%;
      height: 100%;
    }
  }

  .empty-title {
    font-size: 20px;
    font-weight: 600;
    color: $gray-800;
    margin: 0 0 8px;
  }

  .empty-desc {
    font-size: 14px;
    color: $gray-500;
    margin: 0 0 16px;
  }

  .empty-hint {
    color: $gray-400;
    font-size: 13px;
    margin-bottom: 20px;
  }

  .create-dashboard-btn {
    height: 44px;
    padding: 0 24px;
    border-radius: 10px;
    font-weight: 500;
    background: linear-gradient(135deg, $primary 0%, #6366f1 100%);
    border: none;
    box-shadow: 0 4px 14px rgba($primary, 0.35);
    transition: all 0.3s ease;

    &:hover {
      transform: translateY(-2px);
      box-shadow: 0 6px 20px rgba($primary, 0.45);
    }

    .el-icon {
      margin-right: 8px;
    }
  }
}

// 组件内空状态
.widget-empty-state {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  height: 100%;
  text-align: center;
  padding: 20px;

  .empty-icon-wrapper {
    width: 56px;
    height: 56px;
    display: flex;
    align-items: center;
    justify-content: center;
    background: $gray-100;
    border-radius: 14px;
    color: $gray-400;
    margin-bottom: 12px;
  }

  .empty-text {
    font-size: 14px;
    font-weight: 500;
    color: $gray-600;
    margin-bottom: 4px;
  }

  .empty-hint {
    font-size: 12px;
    color: $gray-400;
  }
}

// 配置面板
.config-panel {
  width: 320px;
  background: white;
  border-left: 1px solid $gray-200;
  display: flex;
  flex-direction: column;
  flex-shrink: 0;
  height: 100%;
  overflow: hidden;
  box-shadow: -4px 0 12px rgba(0, 0, 0, 0.03);

  .panel-header {
    display: flex;
    align-items: center;
    justify-content: space-between;
    padding: 16px 20px;
    border-bottom: 1px solid $gray-100;
    flex-shrink: 0;
    background: linear-gradient(180deg, $gray-50 0%, white 100%);

    .panel-title-wrapper {
      display: flex;
      align-items: center;
      gap: 10px;

      .panel-icon {
        width: 32px;
        height: 32px;
        display: flex;
        align-items: center;
        justify-content: center;
        background: $primary-light;
        border-radius: 8px;
        color: $primary;
      }

      h3 {
        font-size: 15px;
        font-weight: 600;
        color: $gray-800;
        margin: 0;
      }
    }

    .panel-actions {
      display: flex;
      align-items: center;
      gap: 8px;

      .close-btn {
        padding: 6px;
        color: $gray-400;
        transition: all 0.2s;

        &:hover {
          color: $gray-600;
          background: $gray-100;
        }
      }
    }
  }

  .panel-content {
    flex: 1;
    padding: 20px;
    overflow-y: auto;
    min-height: 0;
  }
}

// 配置区域
.config-section {
  margin-bottom: 24px;

  .section-title {
    font-size: 13px;
    font-weight: 600;
    color: $gray-700;
    margin-bottom: 16px;
    padding-bottom: 10px;
    border-bottom: 1px solid $gray-100;
    display: flex;
    align-items: center;
    gap: 6px;

    .section-icon {
      font-size: 14px;
    }
  }

  &.save-section {
    margin-top: 32px;
    padding-top: 20px;
    border-top: 1px solid $gray-200;

    .save-btn {
      width: 100%;
      height: 44px;
      border-radius: 10px;
      font-weight: 500;
      background: linear-gradient(135deg, $primary 0%, #6366f1 100%);
      border: none;
      box-shadow: 0 4px 14px rgba($primary, 0.35);
      transition: all 0.3s ease;

      &:hover:not(:disabled) {
        transform: translateY(-2px);
        box-shadow: 0 6px 20px rgba($primary, 0.45);
      }

      &:disabled {
        background: $gray-300;
        box-shadow: none;
      }

      .el-icon {
        margin-right: 6px;
      }
    }
  }
}

.field-icon {
  margin-right: 6px;
  font-size: 14px;
  color: $gray-400;
}

.aggregation-option {
  display: flex;
  flex-direction: column;

  .aggregation-desc {
    font-size: 12px;
    color: $gray-400;
  }
}

.validation-warning {
  display: flex;
  align-items: center;
  gap: 6px;
  margin-top: 8px;
  padding: 8px 12px;
  font-size: 12px;
  color: $warning;
  background: rgba($warning, 0.08);
  border-radius: 8px;
}

// 数字卡片样式
.number-card {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  height: 100%;
  text-align: center;

  .number-value {
    font-size: 52px;
    font-weight: 700;
    line-height: 1.2;
    background: linear-gradient(
      135deg,
      var(--number-color) 0%,
      lighten-color(var(--number-color), 20%) 100%
    );
    -webkit-background-clip: text;
    -webkit-text-fill-color: transparent;
    background-clip: text;
  }

  .number-label {
    font-size: 15px;
    color: $gray-600;
    margin-top: 12px;
    font-weight: 500;
  }

  .number-detail {
    font-size: 13px;
    color: $gray-400;
    margin-top: 6px;
  }
}

// 表格组件样式
.table-widget {
  height: 100%;
  overflow: auto;

  .data-table {
    width: 100%;
    border-collapse: separate;
    border-spacing: 0;

    th,
    td {
      padding: 10px 12px;
      text-align: left;
      font-size: 13px;
    }

    th {
      font-weight: 600;
      color: $gray-600;
      background: $gray-50;
      position: sticky;
      top: 0;
      border-bottom: 1px solid $gray-200;

      &:first-child {
        border-radius: 8px 0 0 0;
      }

      &:last-child {
        border-radius: 0 8px 0 0;
      }
    }

    td {
      color: $gray-700;
      border-bottom: 1px solid $gray-100;

      .table-dot {
        display: inline-block;
        width: 8px;
        height: 8px;
        border-radius: 50%;
        margin-right: 8px;
      }
    }

    tr:last-child td {
      border-bottom: none;

      &:first-child {
        border-radius: 0 0 0 8px;
      }

      &:last-child {
        border-radius: 0 0 8px 0;
      }
    }

    .value-cell {
      font-weight: 600;
      text-align: right;
      color: $gray-800;
    }
  }
}

// 仪表盘管理器对话框
.dashboard-manager-dialog {
  :deep(.el-dialog__header) {
    padding: 20px 24px 16px;
    border-bottom: 1px solid $gray-100;

    .el-dialog__title {
      font-size: 17px;
      font-weight: 600;
      color: $gray-800;
    }
  }

  :deep(.el-dialog__body) {
    padding: 20px 24px;
  }
}

.dashboard-manager {
  .manager-header {
    margin-bottom: 20px;

    .create-btn {
      // height: 40px;
      padding: 0 16px;
      border-radius: 10px;
      font-weight: 500;
      background: linear-gradient(135deg, $primary 0%, #6366f1 100%);
      border: none;
      box-shadow: 0 4px 14px rgba($primary, 0.35);
      transition: all 0.3s ease;

      &:hover {
        transform: translateY(-2px);
        box-shadow: 0 6px 20px rgba($primary, 0.45);
      }

      .el-icon {
        margin-right: 6px;
      }
    }
  }
}

.manager-table {
  :deep(th) {
    font-weight: 600;
    color: $gray-600;
    background: $gray-50;
  }

  :deep(td) {
    padding: 12px 0;
  }
}

.dashboard-name-cell {
  display: flex;
  align-items: center;
  gap: 10px;

  .dashboard-icon {
    width: 32px;
    height: 32px;
    display: flex;
    align-items: center;
    justify-content: center;
    background: $primary-light;
    border-radius: 8px;
    color: $primary;
  }

  .el-tag {
    margin-left: 6px;
  }
}

// 仪表盘表单对话框
.dashboard-form-dialog {
  :deep(.el-dialog__header) {
    padding: 20px 24px 16px;
    border-bottom: 1px solid $gray-100;

    .el-dialog__title {
      font-size: 17px;
      font-weight: 600;
      color: $gray-800;
    }
  }

  :deep(.el-dialog__body) {
    padding: 20px 24px;
  }

  :deep(.el-dialog__footer) {
    padding: 16px 24px;
    border-top: 1px solid $gray-100;
  }
}

.compact-form {
  .el-form-item {
    margin-bottom: 20px;

    &:last-child {
      margin-bottom: 0;
    }
  }

  :deep(.el-form-item__label) {
    font-size: 13px;
    font-weight: 500;
    color: $gray-700;
    padding-bottom: 6px;
  }
}

.confirm-btn {
  height: 40px;
  padding: 0 20px;
  border-radius: 10px;
  font-weight: 500;
  background: linear-gradient(135deg, $primary 0%, #6366f1 100%);
  border: none;
  box-shadow: 0 4px 14px rgba($primary, 0.35);
  transition: all 0.3s ease;

  &:hover:not(:disabled) {
    transform: translateY(-2px);
    box-shadow: 0 6px 20px rgba($primary, 0.45);
  }

  &:disabled {
    background: $gray-300;
    box-shadow: none;
  }
}

// 响应式设计
@media (max-width: 768px) {
  .dashboard-toolbar {
    padding: 12px 16px;
    flex-wrap: wrap;
    gap: 12px;

    .toolbar-left {
      flex-wrap: wrap;
    }
  }

  .dashboard-selector {
    .selector-icon {
      display: none;
    }
  }

  .widgets-grid {
    padding: 16px;
    gap: 12px;
  }

  .config-panel {
    position: fixed;
    right: 0;
    top: 0;
    bottom: 0;
    z-index: 100;
    box-shadow: -8px 0 24px rgba(0, 0, 0, 0.15);
  }
}
</style>
