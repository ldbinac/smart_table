<script setup lang="ts">
import { ref, computed, onMounted, onBeforeUnmount, watch, nextTick, shallowRef, reactive, createApp, defineComponent, h } from "vue";
import { useI18n } from "vue-i18n";
import { useRouter } from "vue-router";
import { ElMessage, ElMessageBox } from "element-plus";
import ElementPlus from "element-plus";
import { useTableStore } from "@/stores/tableStore";
import { useViewStore } from "@/stores/viewStore";
import { useCollaborationStore } from "@/stores/collaborationStore";
import { useAuthStore } from "@/stores/authStore";
import { useMemberStore } from "@/stores/memberStore";
import { userApi } from "@/api/user";
import { realtimeEventEmitter } from "@/services/realtime/eventEmitter";
import LoadingProgress from "@/components/common/LoadingProgress.vue";
import { SmartTableDataSource } from "@/services/SmartTableDataSource";
import type {
  DataRecordUpdatedBroadcast,
  DataRecordCreatedBroadcast,
  DataRecordDeletedBroadcast,
} from "@/services/realtime/eventTypes";
import type { SelectionSummary } from "@/plugins/types";

import type { RecordEntity, FieldEntity } from "@/db/schema";
import { db } from "@/db/schema";
import { recordService } from "@/db/services";
import { serializeRecordValues } from "@/utils/recordValueSerializer";
import { FieldType, fieldTypeSvgContentMap } from "@/types/fields";
import type { FieldTypeValue, GeoFormat, GeoValue } from "@/types/fields";
import type { CellValue } from "@/types";
import { formatGeoValue } from "@/utils/geo";
import GeoField from "@/components/fields/geo/GeoField.vue";
import SignatureField from "@/components/fields/SignatureField.vue";
import { formatDateTime, formatDate } from "@/utils/timezone";
import { useUserCacheStore } from "@/stores/userCacheStore";
import { validateFieldFormat } from "@/utils/validation";
import { getApiErrorMessage } from "@/utils/apiError";
import {
  FormulaEngine,
  type FormulaError,
  type FormulaTableContext,
} from "@/utils/formula/engine";
import { formatFormulaDateByConfig } from "@/utils/formula/formatFormula";
import { formatNumberField, type NumberFormatOptions } from "@/utils/numberFormat";
import { getSystemFieldDisplayValue } from "@/utils/systemFields";
import { linkApiService } from "@/services/api/linkApiService";
import {
  collectLinkDisplayRecords,
  type RecordLinksData,
} from "@/utils/linkDisplay";
import { viewApiService } from "@/services/api/viewApiService";
import { recordApiService } from "@/services/api/recordApiService";
import { undoRedoManager } from "@/services/undoRedoManager";
import { useSelectOptionCreate, isAllowAddOptions } from "@/composables/useSelectOptionCreate";
import { attachmentService } from "@/db/services";

// 导入 VTable
import { ListTable, themes, register as registerVTable } from "@visactor/vtable";
// 导入 VRender 图形工厂函数（用于 customLayout）
import { createGroup, createText, createRect, createCircle, createPath, createImage } from '@visactor/vtable/es/vrender';
// 导入 VTable 编辑器
import { InputEditor, DateInputEditor } from '@visactor/vtable-editors';
import type { IEditor, EditContext, RectProps } from '@visactor/vtable-editors';
// 导入 VTable 搜索组件
import { SearchComponent } from '@visactor/vtable-search';
// 导入 Element Plus 图标
import { Search, Loading, ArrowLeft, ArrowRight } from '@element-plus/icons-vue';
// 导入 ContextMenu 组件
import ContextMenu from "@/components/common/ContextMenu.vue";
// 导入字段属性对话框
import FieldDialog from "@/components/dialogs/FieldDialog.vue";
// 导入记录详情对话框
import RecordDetailDrawer from "@/components/dialogs/RecordDetailDrawer.vue";
// 导入附件管理浮动面板
import AttachmentManager from "@/components/fields/AttachmentManager.vue";
import { isFieldEditLocked } from "@/utils/fieldEditLock";
// 导入关联记录选择器
import LinkRecordSelector from "@/components/fields/LinkField/LinkRecordSelector.vue";
// 主从表功能
import { useMasterDetail } from "@/composables/useMasterDetail";
import { masterDetailService } from "@/services/masterDetailService";
import SubTableToolbar from "@/components/views/TableView/SubTableToolbar.vue";

function recalcFloatingPanelPosition(
  _col: number, _row: number, panelWidth: number, panelHeight: number
): { x: number; y: number } | null {
  // 附件浮窗始终居中显示于浏览器视口，避免字段在表格右侧被滚动隐藏后弹窗跑到视口外
  const panelX = Math.max(8, Math.round((window.innerWidth - panelWidth) / 2));
  const panelY = Math.max(8, Math.round((window.innerHeight - panelHeight) / 2));
  return { x: panelX, y: panelY };
}

interface Props {
  tableId?: string;
  viewId?: string;
  readonly?: boolean;
  records?: any[];
  groupBy?: string[];
}

const props = withDefaults(defineProps<Props>(), {
  tableId: "",
  viewId: "",
  readonly: false,
  records: undefined,
});

const emit = defineEmits<{
  (e: "record-select", record: RecordEntity | null): void;
  (e: "records-select", records: RecordEntity[]): void;
  (e: "record-update", record: RecordEntity): void;
  (e: "record-create"): void;
  (e: "record-delete", recordIds: string[]): void;
  (e: "selection-summary-change", summary: TableSelectionSummaryValue | null): void;
  (e: "add-record"): void;
  (e: "group-add-record", groupFieldValues: Record<string, any>): void;
}>();

const { t } = useI18n();
const router = useRouter();

const tableStore = useTableStore();
const viewStore = useViewStore();
const collabStore = useCollaborationStore();
const userCacheStore = useUserCacheStore();
const memberStore = useMemberStore();
// 权限控制：字段管理（隐藏/编辑属性）需要管理员及以上角色
const canManage = computed(() => memberStore.canManage);

// 单选/多选：填写时即时补充选项（issue #38）
const { ensureSelectOption } = useSelectOptionCreate();

// 系统字段（创建人/更新人）用户 ID -> 名称解析
const resolveSystemUserName = (userId: string): string =>
  userCacheStore.getCachedUser(userId)?.name || userId;

const tableContainerRef = ref<HTMLElement | null>(null);
let tableInstance: ListTable | null = null;
let smartDataSource: SmartTableDataSource | null = null;

// 签名图片 URL 缓存（附件 ID → objectURL），用于 customLayout 异步渲染签名图片
const signatureUrlCache = new Map<string, string>();
// 正在加载中的签名 ID（避免重复请求）
const signatureLoadingIds = new Set<string>();

/**
 * 异步加载签名附件的 URL，加载完成后缓存并重绘表格
 */
async function loadSignatureUrl(attachmentId: string) {
  if (!attachmentId || signatureUrlCache.has(attachmentId) || signatureLoadingIds.has(attachmentId)) return;
  signatureLoadingIds.add(attachmentId);
  try {
    // 先查 IndexedDB，没有再从后端下载（支持分享表单匿名提交的附件）
    const local = await attachmentService.getAttachment(attachmentId);
    let blob: Blob;
    if (local?.data) {
      blob = local.data;
    } else {
      blob = await attachmentService.getAttachmentBlob(attachmentId);
    }
    const url = URL.createObjectURL(blob);
    signatureUrlCache.set(attachmentId, url);
    if (tableInstance) {
      const ti = tableInstance as any;
      if (typeof ti.renderWithRecreateCells === 'function') {
        ti.renderWithRecreateCells();
      }
    }
  } catch (err) {
    console.error('加载签名图片失败:', err);
  } finally {
    signatureLoadingIds.delete(attachmentId);
  }
}

// 主从表功能
const {
  masterDetailPlugin,
  linkFields: masterDetailLinkFields,
  currentLinkFieldId,
  hasLinkFields,
  hasMultipleLinkFields,
  detectLinkFields,
  createPluginInstance,
  handleLazyLoad,
  handleSubTableEvent,
  switchLinkField,
  refreshSubTable,
  setColumnEnhancer,
  setRecordTransformer,
  dispose: disposeMasterDetail,
} = useMasterDetail({
  readonly: props.readonly,
  onSubTableAction: async (action, data) => {
    if (action === 'edit') {
      // 子表编辑后刷新关联显示数据
      loadLinkDisplayData();
    } else if (action === 'unlink' && data?.targetRecordId) {
      // 子表右键解除关联
      await handleSubTableUnlink(data.targetRecordId);
    } else if (action === 'click_cell') {
      // 子表单元格点击：显示放大按钮（与主表行为一致）
      // 点击放大按钮时才真正展开详情抽屉
      const { originalEventArgs, subTable } = data || {};
      if (subTable && originalEventArgs?.col !== undefined && originalEventArgs?.row !== undefined) {
        const cellRecord = subTable.getCellOriginRecord(originalEventArgs.col, originalEventArgs.row);
        if (!cellRecord) return;

        let iconX: number | undefined;
        let iconY: number | undefined;

        // 方法1: 优先使用原生鼠标事件的 clientX/clientY（最可靠）
        // 子表与主表共享 Canvas，坐标转换复杂，直接使用鼠标位置避免坐标计算错误
        const nativeEvent = originalEventArgs.event;
        if (nativeEvent && typeof nativeEvent.clientX === 'number') {
          iconX = nativeEvent.clientX + 12;
          iconY = nativeEvent.clientY - 12;
        }

        // 方法2: 回退到子表单元格位置计算
        if (iconX === undefined || iconY === undefined) {
          let cellRect;
          try {
            cellRect = subTable.getCellRect(originalEventArgs.col, originalEventArgs.row);
          } catch (e) {
            console.warn('[VTableView] 获取子表单元格位置失败:', e);
            return;
          }
          if (!cellRect || !tableContainerRef.value) return;

          // 子表与主表共享 Canvas，通过 viewBox 获取子表在主 Canvas 中的偏移
          const containerRect = tableContainerRef.value.getBoundingClientRect();
          const viewBox = subTable.options?.viewBox;
          const viewBoxX = viewBox?.x1 || 0;
          const viewBoxY = viewBox?.y1 || 0;

          iconX = containerRect.left + viewBoxX + cellRect.left + cellRect.width + 8;
          iconY = containerRect.top + viewBoxY + cellRect.top;
        }

        selectedCell.value = {
          col: originalEventArgs.col,
          row: originalEventArgs.row,
          record: cellRecord,
          x: Math.min(iconX ?? 0, window.innerWidth - 40),
          y: Math.max(iconY ?? 0, 4),
        };
        actionIconVisible.value = true;
      }
    }
  },
});

// 树形视图：索引列 "+" 按钮状态
const treeAddChildIconVisible = ref(false);
const treeAddChildIcon = ref<{ x: number; y: number; recordId: string; recordName?: string } | null>(null);
const treeAddChildLoading = ref(false);
/** 树形数据加载中：首次加载/搜索重建期间表格为空，显示加载提示避免误认为没有数据 */
const treeLoading = ref(false);
let hideTreeAddChildIconTimer: ReturnType<typeof setTimeout> | null = null;

const clearHideTreeAddChildIconTimer = () => {
  if (hideTreeAddChildIconTimer) {
    clearTimeout(hideTreeAddChildIconTimer);
    hideTreeAddChildIconTimer = null;
  }
};

const delayHideTreeAddChildIcon = () => {
  clearHideTreeAddChildIconTimer();
  hideTreeAddChildIconTimer = setTimeout(() => {
    treeAddChildIconVisible.value = false;
    treeAddChildIcon.value = null;
  }, 300);
};

/** 页面或表格滚动时立即隐藏 "+" 按钮：按钮为 fixed 定位，滚动后会与所属行错位 */
const hideTreeAddChildIconOnScroll = () => {
  if (!treeAddChildIconVisible.value) return;
  clearHideTreeAddChildIconTimer();
  treeAddChildIconVisible.value = false;
  treeAddChildIcon.value = null;
};

// 子表工具栏状态
const subTableToolbarVisible = ref(false);
const subTableToolbarRecordId = ref('');
const subTableToolbarCol = ref(0);
const subTableToolbarRow = ref(0);
// 子表工具栏动态位置（相对于表格容器，跟随子表末尾定位）
const subTableToolbarPosition = ref<{ top: number; right: number }>({ top: 0, right: 0 });

/**
 * 计算并更新子表工具栏位置
 * 定位到展开子表的末尾右侧：通过主表 getCellRect 获取展开行底部位置，
 * 减去容器偏移并加上子表高度，得到子表末尾的屏幕坐标
 */
const updateSubTableToolbarPosition = () => {
  if (!tableInstance || !tableContainerRef.value) {
    subTableToolbarPosition.value = { top: 0, right: 0 };
    return;
  }
  try {
    const row = subTableToolbarRow.value;
    const col = subTableToolbarCol.value;
    // 获取展开行（含子表）的整体矩形
    const cellRect = tableInstance.getCellRect(col, row);
    if (!cellRect) {
      subTableToolbarPosition.value = { top: 0, right: 0 };
      return;
    }
    // cellRect 是相对于 Canvas 的坐标，需转为相对于表格容器的坐标
    // 子表展开后，展开行的高度包含主行 + 子表区域
    // 工具栏定位到子表末尾（展开行底部）上方 4px，右侧留 16px
    const containerRect = tableContainerRef.value.getBoundingClientRect();
    const canvasRect = (tableInstance as any).getCanvasRect?.();
    const canvasOffsetTop = canvasRect ? (canvasRect as any).top - containerRect.top : 0;

    // 子表末尾的 Y 坐标（展开行底部）
    const subTableBottomY = canvasOffsetTop + cellRect.top + cellRect.height;
    // 工具栏顶部位置：子表末尾上方 4px
    const top = subTableBottomY - 40; // 工具栏高度约 36px，向上偏移使其紧贴子表末尾
    // 右侧距离：Canvas 右侧
    const right = 16;

    subTableToolbarPosition.value = { top: Math.max(0, top), right };
  } catch (e) {
    console.warn('[VTableView] 计算子表工具栏位置失败:', e);
    subTableToolbarPosition.value = { top: 0, right: 0 };
  }
};

// 子表添加按钮禁用状态（一对一关系且已有记录时）
const subTableDisabledAdd = ref(false);
const subTableAddDisabledReason = ref('');

// 附件管理器状态
const attachmentManagerVisible = ref(false);
const attachmentManagerPosition = ref({ x: 0, y: 0 });
const attachmentManagerField = ref<FieldEntity | null>(null);
const attachmentManagerRecordId = ref<string>('');
const attachmentManagerInitialValue = ref<any>(null);
const attachmentManagerOriginalRecord = ref<any>(null);
// 记录触发浮窗的单元格坐标，用于滚动实时同步位置
const lastAttachmentCellCoords = ref<{ col: number; row: number } | null>(null);

// 签名弹窗状态（VTableView 单元格点击拦截后打开）
const signatureDialogVisible = ref(false);
const signatureDialogField = ref<FieldEntity | null>(null);
const signatureDialogRecordId = ref<string>('');
const signatureDialogValue = ref<string | null>(null);
const signatureDialogOriginalRecord = ref<any>(null);

// 图片缩略图单击预览状态（含上一张/下一张导航，仅遍历当前单元格内的图片）
const attachmentImagePreviewVisible = ref(false);
const attachmentImagePreviewFiles = ref<{ url: string; name: string }[]>([]);
const attachmentImagePreviewIndex = ref(0);
const attachmentImagePreviewUrl = computed(() => attachmentImagePreviewFiles.value[attachmentImagePreviewIndex.value]?.url || '');
const attachmentImagePreviewName = computed(() => attachmentImagePreviewFiles.value[attachmentImagePreviewIndex.value]?.name || '');
const attachmentImagePreviewHasNav = computed(() => attachmentImagePreviewFiles.value.length > 1);

// 单元格图片预览：上一张/下一张循环切换
function showPrevAttachmentImage() {
  const len = attachmentImagePreviewFiles.value.length;
  if (len < 2) return;
  attachmentImagePreviewIndex.value = (attachmentImagePreviewIndex.value - 1 + len) % len;
}

function showNextAttachmentImage() {
  const len = attachmentImagePreviewFiles.value.length;
  if (len < 2) return;
  attachmentImagePreviewIndex.value = (attachmentImagePreviewIndex.value + 1) % len;
}

// 键盘导航：仅单元格图片预览打开时响应左右方向键
function handleAttachmentImageKeydown(e: KeyboardEvent) {
  if (!attachmentImagePreviewVisible.value) return;
  if (e.key === 'ArrowLeft') showPrevAttachmentImage();
  else if (e.key === 'ArrowRight') showNextAttachmentImage();
}

// ==================== 关联记录选择器状态 ====================
const linkSelectorVisible = ref(false);
const linkSelectorTargetTableId = ref('');
const linkSelectorDisplayFieldId = ref('');
const linkSelectorSelectedIds = ref<string[]>([]);
const linkSelectorFieldId = ref('');
const linkSelectorRecordId = ref('');
const linkSelectorAllowMultiple = ref(true);
/** 自关联（树形）场景下需要排除的当前记录 ID */
const linkSelectorExcludeRecordId = ref('');
const linkSelectorLinkedRecords = ref<{ record_id: string; display_value: string }[]>([]);

// ==================== 搜索功能状态 ====================
const searchVisible = ref(false);
const searchComponent = shallowRef<SearchComponent | null>(null);
/** 搜索组件当前绑定的表格实例。表格实例在数据更新时会被销毁重建
 * （updateTable / 分组切换），旧实例已 release；搜索组件若仍持有旧实例
 * 将搜不到任何内容，因此每次打开/执行搜索前需校验并重建绑定。 */
let searchBoundTable: ListTable | null = null;
/** 已执行过 search() 的表格实例。表格重建后 SearchComponent 会被重建，
 *  其内部结果集随之丢失，此时 next()/prev() 会因读取空结果集而报错，
 *  需要先按当前关键词重新搜索恢复结果集。 */
let searchAppliedTable: ListTable | null = null;
const searchInput = ref('');
const searchResultIndex = ref(0);
const searchTotalCount = ref(0);
/** 树形视图搜索需要请求后端重建树，输入过程中做防抖，避免每敲一个字符都重建表格 */
let treeSearchTimer: ReturnType<typeof setTimeout> | null = null;

// ==================== 关联字段数据缓存 ====================
// 键: `${recordId}:${fieldId}`, 值: display_value 数组
// F7-2 内存泄漏修复：linkDisplayCache 之前是 plain object 无上限增长，
// 10 万行表 + LINK 字段可达数百 MB。现在写入时自动驱逐最旧条目，上限 5000
const LINK_CACHE_MAX = 5000;
const LINK_CACHE_EVICT_RATIO = 0.2;  // 超上限时驱逐 20%

const linkDisplayCache = reactive<Record<string, string[]>>({});

/** F7-2 内存泄漏修复：写入缓存后检查是否需要驱逐最旧条目 */
function _evictLinkCacheIfNeeded() {
  const keys = Object.keys(linkDisplayCache);
  if (keys.length <= LINK_CACHE_MAX) return;
  // 驱逐最旧的（Object.keys 在现代 JS 引擎保持 string key 插入顺序）
  const evictCount = Math.min(
    Math.floor(LINK_CACHE_MAX * LINK_CACHE_EVICT_RATIO) + (keys.length - LINK_CACHE_MAX),
    keys.length - 100,  // 至少留 100 条避免抖动
  );
  for (let i = 0; i < evictCount; i++) {
    delete linkDisplayCache[keys[i]];
  }
}

// 关联字段加载状态
const linkLoadingStates = reactive<Record<string, boolean>>({});
// 关联字段错误状态
const linkErrorStates = reactive<Record<string, string>>({});

// ==================== 单元格值校验 ====================

// 自定义单元格校验结果类型
interface CellValidationError {
  col: number;
  row: number;
  fieldId: string;
  message: string;
}

// 当前被标记为校验失败的单元格
const cellErrors = ref<CellValidationError[]>([]);

// 校验单元格值（按字段类型）
function validateCellValue(
  value: any,
  field: FieldEntity
): { valid: boolean; message?: string } {
  // 空值不校验（由必填逻辑处理）
  if (value === null || value === undefined || value === '') {
    return { valid: true };
  }

  switch (field.type) {
    case FieldType.NUMBER:
      if (isNaN(Number(value))) {
        return { valid: false, message: t("view.formatInvalidNumber", { name: field.name }) };
      }
      return { valid: true };

    case FieldType.PROGRESS:
      if (isNaN(Number(value))) {
        return { valid: false, message: t("view.formatInvalidNumber", { name: field.name }) };
      }
      const num = Number(value);
      if (num < 0 || num > 100) {
        return { valid: false, message: t("view.formatProgressRange", { name: field.name }) };
      }
      return { valid: true };

    case FieldType.EMAIL: {
      const result = validateFieldFormat(value, FieldType.EMAIL as any);
      if (!result.valid) {
        return { valid: false, message: result.error || t("view.formatInvalidEmail", { name: field.name }) };
      }
      return { valid: true };
    }

    case FieldType.SINGLE_LINE_TEXT: {
      // 仅当字段配置了 regex 时执行正则校验
      const regexPattern = field.options?.regex as string | undefined;
      if (regexPattern) {
        const result = validateFieldFormat(value, FieldType.SINGLE_LINE_TEXT as any, field);
        if (!result.valid) {
          return {
            valid: false,
            message: result.error || t("view.formFormatInvalid", { name: field.name }),
          };
        }
      }
      return { valid: true };
    }

    case FieldType.PHONE: {
      const result = validateFieldFormat(value, FieldType.PHONE as any);
      if (!result.valid) {
        return { valid: false, message: result.error || t("view.formatInvalidPhone", { name: field.name }) };
      }
      return { valid: true };
    }

    case FieldType.URL:
    case FieldType.LINK: {
      const result = validateFieldFormat(value, FieldType.URL as any);
      if (!result.valid) {
        return { valid: false, message: result.error || t("view.formatInvalidLink", { name: field.name }) };
      }
      return { valid: true };
    }

    default:
      return { valid: true };
  }
}

// 标记单元格校验失败（红色边框高亮）
function markCellError(col: number, row: number, fieldId: string, message: string) {
  // 清除该单元格的旧错误标记
  clearCellError(col, row);

  // 记录错误
  cellErrors.value.push({ col, row, fieldId, message });

  // 通过 VTable registerCustomCellStyle + arrangeCustomCellStyle 实现红色高亮
  try {
    const tableAny = tableInstance as any;
    // 注册错误样式（只在首次注册）
    tableAny.registerCustomCellStyle('validation-error-cell', {
      borderColor: ['red', 'red', 'red', 'red'],
      borderLineWidth: [2, 2, 2, 2],
      bgColor: '#fff5f5'
    });
    // 应用到单元格
    tableAny.arrangeCustomCellStyle({ col, row }, 'validation-error-cell');
  } catch (e) {
    console.warn('标记单元格错误样式失败:', e);
  }
}

// 清除单元格校验错误标记
function clearCellError(col: number, row: number) {
  const idx = cellErrors.value.findIndex(e => e.col === col && e.row === row);
  if (idx >= 0) {
    cellErrors.value.splice(idx, 1);
  }
  try {
    (tableInstance as any)?.arrangeCustomCellStyle({ col, row }, '');
  } catch (e) {
    // ignore
  }
}

// 注册 VTable 编辑器
const inputEditor = new InputEditor();
const dateEditor = new DateInputEditor();
registerVTable.editor('input', inputEditor);
registerVTable.editor('date', dateEditor);

// 自定义日期编辑器（仅日期，支持 input type=date 格式转换）
class DateOnlyEditor extends InputEditor {
  editorType = 'DateOnly';
  createElement() {
    const input = document.createElement('input');
    input.setAttribute('type', 'date');
    input.style.padding = '4px';
    input.style.width = '100%';
    input.style.boxSizing = 'border-box';
    input.style.position = 'absolute';
    input.style.backgroundColor = '#FFFFFF';
    input.style.borderRadius = '0px';
    input.style.border = '2px solid #d9d9d9';
    input.addEventListener('focus', () => {
      input.style.borderColor = '#4A90E2';
      input.style.outline = 'none';
    });
    input.addEventListener('blur', () => {
      input.style.borderColor = '#d9d9d9';
    });
    this.element = input;
    this.container.appendChild(input);
    input.addEventListener('keydown', (e: KeyboardEvent) => {
      if (e.key === 'a' && (e.ctrlKey || e.metaKey)) e.stopPropagation();
    });
    input.addEventListener('wheel', (e: Event) => { e.preventDefault(); });
  }
  setValue(value: any) {
    let date: Date | null = null;
    if (value instanceof Date) {
      date = value;
    } else if (typeof value === 'number') {
      const d = new Date(value);
      if (!isNaN(d.getTime())) date = d;
    } else if (typeof value === 'string') {
      const ts = Date.parse(value);
      if (!isNaN(ts)) date = new Date(ts);
    }
    if (date) {
      const y = date.getFullYear();
      const m = String(date.getMonth() + 1).padStart(2, '0');
      const d = String(date.getDate()).padStart(2, '0');
      if (this.element) this.element.value = `${y}-${m}-${d}`;
    } else {
      if (this.element) this.element.value = '';
    }
  }
  getValue() {
    const val = this.element?.value;
    return (val ? new Date(val).getTime() : null) as any;
  }
}

// 自定义日期时间编辑器（日期+时间，支持 input type=datetime-local 格式转换）
class DateTimeEditor extends InputEditor {
  editorType = 'DateTime';
  createElement() {
    const input = document.createElement('input');
    input.setAttribute('type', 'datetime-local');
    input.style.padding = '4px';
    input.style.width = '100%';
    input.style.boxSizing = 'border-box';
    input.style.position = 'absolute';
    input.style.backgroundColor = '#FFFFFF';
    input.style.borderRadius = '0px';
    input.style.border = '2px solid #d9d9d9';
    input.addEventListener('focus', () => {
      input.style.borderColor = '#4A90E2';
      input.style.outline = 'none';
    });
    input.addEventListener('blur', () => {
      input.style.borderColor = '#d9d9d9';
    });
    this.element = input;
    this.container.appendChild(input);
    input.addEventListener('keydown', (e: KeyboardEvent) => {
      if (e.key === 'a' && (e.ctrlKey || e.metaKey)) e.stopPropagation();
    });
    input.addEventListener('wheel', (e: Event) => { e.preventDefault(); });
  }
  setValue(value: any) {
    let date: Date | null = null;
    if (value instanceof Date) {
      date = value;
    } else if (typeof value === 'number') {
      const d = new Date(value);
      if (!isNaN(d.getTime())) date = d;
    } else if (typeof value === 'string') {
      const ts = Date.parse(value);
      if (!isNaN(ts)) date = new Date(ts);
    }
    if (date) {
      const y = date.getFullYear();
      const m = String(date.getMonth() + 1).padStart(2, '0');
      const d = String(date.getDate()).padStart(2, '0');
      const h = String(date.getHours()).padStart(2, '0');
      const min = String(date.getMinutes()).padStart(2, '0');
      if (this.element) this.element.value = `${y}-${m}-${d}T${h}:${min}`;
    } else {
      if (this.element) this.element.value = '';
    }
  }
  getValue() {
    const val = this.element?.value;
    return (val ? new Date(val).getTime() : null) as any;
  }
}

// 自定义年月编辑器（input type=month，仅选年月，返回时间戳）
class DateMonthEditor extends InputEditor {
  editorType = 'DateMonth';
  createElement() {
    const input = document.createElement('input');
    input.setAttribute('type', 'month');
    input.style.padding = '4px';
    input.style.width = '100%';
    input.style.boxSizing = 'border-box';
    input.style.position = 'absolute';
    input.style.backgroundColor = '#FFFFFF';
    input.style.borderRadius = '0px';
    input.style.border = '2px solid #4A90E2';
    input.addEventListener('keydown', (e: KeyboardEvent) => {
      if (e.key === 'a' && (e.ctrlKey || e.metaKey)) e.stopPropagation();
    });
    input.addEventListener('wheel', (e: Event) => { e.preventDefault(); });
    this.element = input;
    this.container.appendChild(input);
  }
  setValue(value: any) {
    let year = 2000;
    let month = 1;
    if (value instanceof Date) {
      year = value.getFullYear();
      month = value.getMonth() + 1;
    } else if (typeof value === 'number') {
      const d = new Date(value);
      if (!isNaN(d.getTime())) { year = d.getFullYear(); month = d.getMonth() + 1; }
    } else if (typeof value === 'string') {
      const s = value.trim().replace(/-/g, '');
      if (/^\d{6}$/.test(s)) {
        year = parseInt(s.slice(0, 4));
        month = parseInt(s.slice(4, 6));
      } else {
        const ts = Date.parse(value);
        if (!isNaN(ts)) { const d = new Date(ts); year = d.getFullYear(); month = d.getMonth() + 1; }
      }
    }
    if (this.element) this.element.value = `${year}-${String(month).padStart(2, '0')}`;
  }
  getValue() {
    const val = this.element?.value;
    return (val ? new Date(val).getTime() : null) as any;
  }
}

// 自定义月日编辑器（两个下拉框，仅选月日，返回固定年份的时间戳）
class DateMonthDayEditor extends InputEditor {
  editorType = 'DateMonthDay';
  monthSelect?: HTMLSelectElement;
  daySelect?: HTMLSelectElement;
  createElement() {
    const wrapper = document.createElement('div');
    wrapper.style.cssText = 'display:flex; gap:4px; padding:4px; width:100%; box-sizing:border-box; position:absolute; background:#fff; border:2px solid #4A90E2; border-radius:0; z-index:9999;';
    const monthSel = document.createElement('select');
    const daySel = document.createElement('select');
    for (let i = 1; i <= 12; i++) {
      const o = document.createElement('option');
      o.value = String(i);
      o.textContent = String(i).padStart(2, '0');
      monthSel.appendChild(o);
    }
    for (let i = 1; i <= 31; i++) {
      const o = document.createElement('option');
      o.value = String(i);
      o.textContent = String(i).padStart(2, '0');
      daySel.appendChild(o);
    }
    monthSel.style.cssText = 'flex:1; padding:2px;';
    daySel.style.cssText = 'flex:1; padding:2px;';
    wrapper.appendChild(monthSel);
    wrapper.appendChild(daySel);
    this.monthSelect = monthSel;
    this.daySelect = daySel;
    this.element = wrapper as any;
    this.container.appendChild(wrapper);
    wrapper.addEventListener('keydown', (e: KeyboardEvent) => {
      if (e.key === 'a' && (e.ctrlKey || e.metaKey)) e.stopPropagation();
    });
  }
  setValue(value: any) {
    let month = 1;
    let day = 1;
    if (typeof value === 'string') {
      const s = value.trim().replace(/-/g, '');
      if (/^\d{4}$/.test(s)) {
        month = parseInt(s.slice(0, 2));
        day = parseInt(s.slice(2, 4));
      } else {
        const ts = Date.parse(value);
        if (!isNaN(ts)) { const d = new Date(ts); month = d.getMonth() + 1; day = d.getDate(); }
      }
    } else if (typeof value === 'number') {
      const d = new Date(value);
      if (!isNaN(d.getTime())) { month = d.getMonth() + 1; day = d.getDate(); }
    } else if (value instanceof Date) {
      month = value.getMonth() + 1;
      day = value.getDate();
    }
    if (this.monthSelect) this.monthSelect.value = String(month);
    if (this.daySelect) this.daySelect.value = String(day);
  }
  getValue(): any {
    const m = this.monthSelect ? parseInt(this.monthSelect.value) : 1;
    const d = this.daySelect ? parseInt(this.daySelect.value) : 1;
    if (!m || !d) return null;
    return Date.UTC(2000, m - 1, d);
  }
}

registerVTable.editor('date-only', new DateOnlyEditor());
registerVTable.editor('date-time', new DateTimeEditor());
registerVTable.editor('date-month', new DateMonthEditor());
registerVTable.editor('date-month-day', new DateMonthDayEditor());

// 自定义多选编辑器（checkbox 下拉列表，支持多项选择和 Enter/外部点击退出；
// 字段开启"填写时允许添加选项"时，顶部提供"搜索或输入新选项名称"，
// 无精确匹配时可即时创建并勾选）
interface SelectEditorConfig {
  options: Array<{id: string, name: string, color?: string}>;
  allowAddOption?: boolean;
  onAddOption?: (name: string) => Promise<{id: string, name: string, color?: string} | null>;
}

class MultiSelectEditor implements IEditor {
  editorType = 'MultiSelect';
  container?: HTMLElement;
  element?: HTMLElement;
  editorConfig: SelectEditorConfig;
  successCallback?: () => void;
  selectedValues: string[] = [];
  private searchInput?: HTMLInputElement;
  private listContainer?: HTMLElement;
  private createEntry?: HTMLElement;
  private creatingOption = false;

  constructor(editorConfig: SelectEditorConfig) {
    this.editorConfig = editorConfig;
  }

  onStart({ container, value, referencePosition, endEdit }: EditContext) {
    this.container = container;
    this.successCallback = endEdit;
    const currentValue = String(value ?? '');
    const { options } = this.editorConfig;
    // 兼容 JSON 数组格式和旧版逗号分隔格式
    let parsed: string[] = [];
    if (currentValue) {
      try { const p = JSON.parse(currentValue); if (Array.isArray(p)) parsed = p.map(v => String(v)); } catch {}
      if (parsed.length === 0) parsed = currentValue.split(', ').filter(Boolean);
    }
    // 将值统一转换为 id（兼容旧数据中存储 name 的情况，避免与后续 id 比对不一致）
    this.selectedValues = parsed.map(v => {
      const found = options.find(o => o.id === v || o.name === v);
      return found ? found.id : v;
    }).filter(Boolean);
    this.createElement();
    if (referencePosition?.rect) this.adjustPosition(referencePosition.rect);
  }

  createElement() {
    const wrapper = document.createElement('div');
    wrapper.style.cssText = `
      position: absolute;
      background: #ffffff;
      border: 1px solid #d9d9d9;
      border-radius: 6px;
      box-shadow: 0 4px 16px rgba(0,0,0,0.15);
      z-index: 99999;
      max-height: 260px;
      overflow-y: auto;
      min-width: 160px;
      padding: 6px 0;
      box-sizing: border-box;
    `;

    // 搜索/新增输入行
    if (this.editorConfig.allowAddOption) {
      wrapper.appendChild(this.createSearchRow());
    }

    // 选项列表容器（支持搜索过滤与新增后重建）
    this.listContainer = document.createElement('div');
    wrapper.appendChild(this.listContainer);
    this.rebuildList();

    // Enter 键确认
    const keydownHandler = (e: KeyboardEvent) => {
      if (e.key === 'Enter' && e.target !== this.searchInput) {
        document.removeEventListener('keydown', keydownHandler);
        this.successCallback?.();
      }
    };
    wrapper.addEventListener('keydown', keydownHandler);

    // 点击外部退出
    const outsideHandler = (e: MouseEvent) => {
      if (wrapper && !wrapper.contains(e.target as Node)) {
        document.removeEventListener('mousedown', outsideHandler, true);
        setTimeout(() => {
          try {
            this.successCallback?.();
          } catch (err) {
            console.warn('Editor exit error:', err);
          }
        }, 0);
      }
    };
    setTimeout(() => document.addEventListener('mousedown', outsideHandler, true), 0);

    this.element = wrapper;
    this.container?.appendChild(wrapper);
  }

  // 重建选项列表（新增选项后调用，保持已勾选状态）
  private rebuildList() {
    if (!this.listContainer) return;
    this.listContainer.innerHTML = '';
    const { options } = this.editorConfig;
    if (options && options.length > 0) {
      options.forEach(opt => this.listContainer!.appendChild(this.createOptionItem(opt)));
    } else {
      const emptyHint = document.createElement('div');
      emptyHint.style.cssText = 'padding: 12px; color: #999; font-size: 12px; text-align: center;';
      emptyHint.textContent = t('view.selectNoOptions');
      this.listContainer.appendChild(emptyHint);
    }
  }

  // 搜索/新增输入行：输入过滤选项，无精确匹配时显示"新增选项"入口
  private createSearchRow(): HTMLElement {
    const row = document.createElement('div');
    row.style.cssText = 'padding: 4px 10px 6px; border-bottom: 1px solid #f0f0f0; margin-bottom: 2px;';

    const input = document.createElement('input');
    input.type = 'text';
    input.placeholder = t('common.searchOrCreateOption');
    input.style.cssText = `
      width: 100%;
      box-sizing: border-box;
      border: 1px solid #d9d9d9;
      border-radius: 4px;
      padding: 4px 8px;
      font-size: 12px;
      outline: none;
    `;
    input.addEventListener('focus', () => { input.style.borderColor = '#409eff'; });
    input.addEventListener('blur', () => { input.style.borderColor = '#d9d9d9'; });
    // 阻止按键冒泡到 VTable 的键盘导航
    input.addEventListener('keydown', (e) => {
      e.stopPropagation();
      if (e.key === 'Enter') {
        e.preventDefault();
        if (this.createEntry && this.createEntry.style.display !== 'none') {
          this.handleCreateOption();
        }
      }
    });
    input.addEventListener('input', () => this.applyFilter());
    this.searchInput = input;
    row.appendChild(input);

    // "新增选项"入口（搜索无精确匹配时显示）
    this.createEntry = document.createElement('div');
    this.createEntry.style.cssText = `
      display: none;
      align-items: center;
      padding: 5px 4px;
      cursor: pointer;
      font-size: 12px;
      color: #409eff;
      user-select: none;
    `;
    this.createEntry.addEventListener('mouseenter', () => { this.createEntry!.style.backgroundColor = '#ecf5ff'; });
    this.createEntry.addEventListener('mouseleave', () => { this.createEntry!.style.backgroundColor = ''; });
    this.createEntry.addEventListener('click', () => this.handleCreateOption());
    row.appendChild(this.createEntry);

    return row;
  }

  // 按输入过滤选项列表，并切换"新增选项"入口的可见性
  private applyFilter() {
    const query = (this.searchInput?.value || '').trim().toLowerCase();
    const { options } = this.editorConfig;

    if (this.listContainer) {
      const items = Array.from(this.listContainer.children) as HTMLElement[];
      items.forEach((item) => {
        const name = (item.dataset.optionName || '').toLowerCase();
        // 选项项为 flex 布局：恢复显示时必须显式写回 'flex'，
        // 置空 '' 会清掉 cssText 中的 display:flex 导致布局错乱
        item.style.display = !query || name.includes(query) ? 'flex' : 'none';
      });
    }

    if (this.createEntry) {
      const exactExists = options.some(o => o.name.toLowerCase() === query);
      const show = !!query && !exactExists;
      this.createEntry.style.display = show ? 'flex' : 'none';
      this.createEntry.textContent = show ? `＋ ${t('common.createOption', { name: this.searchInput!.value.trim() })}` : '';
    }
  }

  // 即时创建选项并勾选（多选保持编辑器打开）
  private async handleCreateOption() {
    const name = (this.searchInput?.value || '').trim();
    if (!name || this.creatingOption) return;
    this.creatingOption = true;
    try {
      const opt = await this.editorConfig.onAddOption?.(name);
      if (opt) {
        if (!this.editorConfig.options.some(o => o.id === opt.id)) {
          this.editorConfig.options.push(opt);
        }
        if (!this.selectedValues.includes(opt.id)) this.selectedValues.push(opt.id);
        if (this.searchInput) this.searchInput.value = '';
        this.rebuildList();
        this.applyFilter();
      }
    } finally {
      this.creatingOption = false;
    }
  }

  private createOptionItem(opt: {id: string, name: string, color?: string}): HTMLElement {
    const color = opt.color || '#6B7280';
    const isChecked = this.selectedValues.includes(opt.id);

    const item = document.createElement('label');
    item.dataset.optionName = opt.name;
    item.style.cssText = `
      display: flex;
      align-items: center;
      padding: 6px 14px;
      cursor: pointer;
      font-size: 13px;
      transition: background-color 0.15s;
    `;
    item.addEventListener('mouseenter', () => { item.style.backgroundColor = '#f5f7fa'; });
    item.addEventListener('mouseleave', () => { item.style.backgroundColor = ''; });

    const checkbox = document.createElement('input');
    checkbox.type = 'checkbox';
    checkbox.value = opt.id;
    checkbox.checked = isChecked;
    checkbox.style.cssText = 'margin-right: 10px; cursor: pointer; accent-color: #409eff; flex-shrink: 0;';
    checkbox.addEventListener('change', () => {
      if (checkbox.checked) {
        if (!this.selectedValues.includes(opt.id)) this.selectedValues.push(opt.id);
      } else {
        this.selectedValues = this.selectedValues.filter(v => v !== opt.id);
      }
    });

    // 彩色标签样式，与单元格 customLayout 一致
    const tag = document.createElement('span');
    tag.textContent = opt.name;
    tag.title = opt.name; // 长文本截断时显示完整内容
    tag.style.cssText = `
      display: inline-flex;
      align-items: center;
      background-color: ${color};
      color: white;
      padding: 2px 10px;
      border-radius: 12px;
      font-size: 12px;
      line-height: 1.6;
      white-space: nowrap;
      user-select: none;
      max-width: 240px;
      overflow: hidden;
      text-overflow: ellipsis;
    `;

    item.appendChild(checkbox);
    item.appendChild(tag);
    return item;
  }

  adjustPosition(rect: RectProps) {
    if (!this.element) return;

    const dropdownHeight = this.element.offsetHeight || 260;
    const cellBottom = rect.top + (rect.height || 40);
    const offsetParent = this.element.offsetParent as HTMLElement | null;
    const containerHeight = offsetParent?.clientHeight || window.innerHeight;

    let top: number;
    if (cellBottom + 4 + dropdownHeight > containerHeight) {
      top = Math.max(0, rect.top - dropdownHeight - 2);
    } else {
      top = rect.top - 1;
    }

    const left = rect.left - 1;
    const width = Math.max(rect.width + 2, 160);
    this.element.style.top = `${top}px`;
    this.element.style.left = `${left}px`;
    this.element.style.width = `${width}px`;
  }

  getValue() {
    return this.selectedValues.length > 0 ? JSON.stringify(this.selectedValues) : '';
  }

  onEnd() {
    if (this.element && this.element.parentNode) {
      this.element.parentNode.removeChild(this.element);
    }
    this.element = undefined;
  }

  isEditorElement(target: HTMLElement) {
    return this.element?.contains(target) ?? false;
  }
}

registerVTable.editor('multi-select', new MultiSelectEditor({ options: [] }));

// SingleSelectEditor - 单选编辑器（选择列表，支持清空已选内容；
// 字段开启"填写时允许添加选项"时，顶部提供"搜索或输入新选项名称"，
// 无精确匹配时可即时创建并选中）
// 每个选项以彩色标签样式渲染，与单元格内的显示风格一致
class SingleSelectEditor implements IEditor {
  editorType = 'SingleSelect';
  container?: HTMLElement;
  element?: HTMLElement;
  editorConfig: SelectEditorConfig;
  successCallback?: () => void;
  selectedValue: string | null = null;
  private searchInput?: HTMLInputElement;
  private listContainer?: HTMLElement;
  private createEntry?: HTMLElement;
  private creatingOption = false;

  constructor(editorConfig: SelectEditorConfig) {
    this.editorConfig = editorConfig;
  }

  onStart({ container, value, referencePosition, endEdit }: EditContext) {
    this.container = container;
    this.successCallback = endEdit;
    const rawValue = String(value ?? '') || null;
    // 将值统一转换为 id（兼容旧数据中存储 name 的情况，避免与后续 id 比对不一致）
    if (rawValue) {
      const found = this.editorConfig.options.find(o => o.id === rawValue || o.name === rawValue);
      this.selectedValue = found ? found.id : rawValue;
    } else {
      this.selectedValue = null;
    }
    this.createElement();
    if (referencePosition?.rect) this.adjustPosition(referencePosition.rect);
  }

  createElement() {
    const wrapper = document.createElement('div');
    wrapper.style.cssText = `
      position: absolute;
      background: #ffffff;
      border: 1px solid #d9d9d9;
      border-radius: 6px;
      box-shadow: 0 4px 16px rgba(0,0,0,0.15);
      z-index: 999999;
      max-height: 260px;
      overflow-y: auto;
      min-width: 160px;
      padding: 6px 0;
      box-sizing: border-box;
    `;

    // 搜索/新增输入行
    if (this.editorConfig.allowAddOption) {
      wrapper.appendChild(this.createSearchRow());
    }

    // 清空选项（置顶显示）
    wrapper.appendChild(this.createClearItem());

    // 选项列表容器（支持搜索过滤）
    this.listContainer = document.createElement('div');
    wrapper.appendChild(this.listContainer);
    this.rebuildList();

    // 点击外部退出编辑
    const outsideHandler = (e: MouseEvent) => {
      if (wrapper && !wrapper.contains(e.target as Node)) {
        document.removeEventListener('mousedown', outsideHandler, true);
        setTimeout(() => {
          try {
            this.successCallback?.();
          } catch (err) {
            console.warn('Editor exit error:', err);
          }
        }, 0);
      }
    };
    setTimeout(() => document.addEventListener('mousedown', outsideHandler, true), 0);

    this.element = wrapper;
    this.container?.appendChild(wrapper);
  }

  // 重建选项列表
  private rebuildList() {
    if (!this.listContainer) return;
    this.listContainer.innerHTML = '';
    const { options } = this.editorConfig;
    if (options && options.length > 0) {
      options.forEach(opt => this.listContainer!.appendChild(this.createOptionItem(opt)));
    } else {
      const emptyHint = document.createElement('div');
      emptyHint.style.cssText = 'padding: 12px; color: #999; font-size: 12px; text-align: center;';
      emptyHint.textContent = t('view.selectNoOptions');
      this.listContainer.appendChild(emptyHint);
    }
  }

  // 搜索/新增输入行：输入过滤选项，无精确匹配时显示"新增选项"入口
  private createSearchRow(): HTMLElement {
    const row = document.createElement('div');
    row.style.cssText = 'padding: 4px 10px 6px; border-bottom: 1px solid #f0f0f0; margin-bottom: 2px;';

    const input = document.createElement('input');
    input.type = 'text';
    input.placeholder = t('common.searchOrCreateOption');
    input.style.cssText = `
      width: 100%;
      box-sizing: border-box;
      border: 1px solid #d9d9d9;
      border-radius: 4px;
      padding: 4px 8px;
      font-size: 12px;
      outline: none;
    `;
    input.addEventListener('focus', () => { input.style.borderColor = '#409eff'; });
    input.addEventListener('blur', () => { input.style.borderColor = '#d9d9d9'; });
    // 阻止按键冒泡到 VTable 的键盘导航
    input.addEventListener('keydown', (e) => {
      e.stopPropagation();
      if (e.key === 'Enter') {
        e.preventDefault();
        if (this.createEntry && this.createEntry.style.display !== 'none') {
          this.handleCreateOption();
        }
      }
    });
    input.addEventListener('input', () => this.applyFilter());
    this.searchInput = input;
    row.appendChild(input);

    // "新增选项"入口（搜索无精确匹配时显示）
    this.createEntry = document.createElement('div');
    this.createEntry.style.cssText = `
      display: none;
      align-items: center;
      padding: 5px 4px;
      cursor: pointer;
      font-size: 12px;
      color: #409eff;
      user-select: none;
    `;
    this.createEntry.addEventListener('mouseenter', () => { this.createEntry!.style.backgroundColor = '#ecf5ff'; });
    this.createEntry.addEventListener('mouseleave', () => { this.createEntry!.style.backgroundColor = ''; });
    this.createEntry.addEventListener('click', () => this.handleCreateOption());
    row.appendChild(this.createEntry);

    return row;
  }

  // 按输入过滤选项列表，并切换"新增选项"入口的可见性
  private applyFilter() {
    const query = (this.searchInput?.value || '').trim().toLowerCase();
    const { options } = this.editorConfig;

    if (this.listContainer) {
      const items = Array.from(this.listContainer.children) as HTMLElement[];
      items.forEach((item) => {
        const name = (item.dataset.optionName || '').toLowerCase();
        // 选项项为 flex 布局：恢复显示时必须显式写回 'flex'，
        // 置空 '' 会清掉 cssText 中的 display:flex 导致布局错乱
        item.style.display = !query || name.includes(query) ? 'flex' : 'none';
      });
    }

    if (this.createEntry) {
      const exactExists = options.some(o => o.name.toLowerCase() === query);
      const show = !!query && !exactExists;
      this.createEntry.style.display = show ? 'flex' : 'none';
      this.createEntry.textContent = show ? `＋ ${t('common.createOption', { name: this.searchInput!.value.trim() })}` : '';
    }
  }

  // 即时创建选项并选中（单选创建成功后关闭编辑器）
  private async handleCreateOption() {
    const name = (this.searchInput?.value || '').trim();
    if (!name || this.creatingOption) return;
    this.creatingOption = true;
    try {
      const opt = await this.editorConfig.onAddOption?.(name);
      if (opt) {
        this.selectedValue = opt.id;
        try {
          this.successCallback?.();
        } catch (err) {
          console.warn('Editor exit error:', err);
        }
      }
    } finally {
      this.creatingOption = false;
    }
  }

  adjustPosition(rect: RectProps) {
    if (!this.element) return;

    const dropdownHeight = this.element.offsetHeight || 260;
    const cellBottom = rect.top + (rect.height || 40);
    // offsetParent 是 VTable 容器（position: relative），其 clientHeight 为可见高度
    const offsetParent = this.element.offsetParent as HTMLElement | null;
    const containerHeight = offsetParent?.clientHeight || window.innerHeight;

    let top: number;
    // 如果单元格下方剩余空间不足以容纳下拉列表 → 向上弹出
    if (cellBottom + 4 + dropdownHeight > containerHeight) {
      top = Math.max(0, rect.top - dropdownHeight - 2);
    } else {
      top = rect.top - 1;
    }

    const left = rect.left - 1;
    const width = Math.max(rect.width + 2, 160);
    this.element.style.top = `${top}px`;
    this.element.style.left = `${left}px`;
    this.element.style.width = `${width}px`;
  }

  private createClearItem(): HTMLElement {
    const item = document.createElement('div');
    item.style.cssText = `
      display: flex;
      align-items: center;
      padding: 8px 14px;
      cursor: pointer;
      font-size: 13px;
      color: #999;
      border-bottom: 1px solid #f0f0f0;
      margin-bottom: 4px;
      transition: background-color 0.15s;
    `;
    item.addEventListener('mouseenter', () => { item.style.backgroundColor = '#fafafa'; });
    item.addEventListener('mouseleave', () => { item.style.backgroundColor = ''; });
    item.addEventListener('click', () => {
      this.selectedValue = null;
      try {
        this.successCallback?.();
      } catch (err) {
        console.warn('Editor exit error:', err);
      }
    });

    const icon = document.createElement('span');
    icon.textContent = '✕';
    icon.style.cssText = 'margin-right: 8px; font-size: 12px; color: #bbb;';
    item.appendChild(icon);
    item.appendChild(document.createTextNode(t('view.filter.clearAll')));
    return item;
  }

  private createOptionItem(opt: {id: string, name: string, color?: string}): HTMLElement {
    const color = opt.color || '#6B7280';
    const isSelected = this.selectedValue === opt.id;

    const item = document.createElement('div');
    item.dataset.optionName = opt.name;
    item.style.cssText = `
      display: flex;
      align-items: center;
      padding: 6px 14px;
      cursor: pointer;
      font-size: 13px;
      transition: background-color 0.15s;
    `;
    item.addEventListener('mouseenter', () => { item.style.backgroundColor = '#e5f7fa'; });
    item.addEventListener('mouseleave', () => { item.style.backgroundColor = ''; });
    item.addEventListener('click', () => {
      this.selectedValue = opt.id;
      try {
        this.successCallback?.();
      } catch (err) {
        console.warn('Editor exit error:', err);
      }
    });

    // 彩色标签样式，与单元格 customLayout 一致
    const tag = document.createElement('span');
    tag.title = opt.name; // 长文本截断时显示完整内容
    tag.style.cssText = `
      display: inline-flex;
      align-items: center;
      background-color: ${color};
      color: white;
      padding: 2px 10px;
      border-radius: 12px;
      font-size: 12px;
      line-height: 1.6;
      white-space: nowrap;
      user-select: none;
      max-width: 240px;
      overflow: hidden;
      text-overflow: ellipsis;
    `;

    // 已选中项显示 ✓ 标记
    if (isSelected) {
      const check = document.createElement('span');
      check.textContent = '✓ ';
      check.style.cssText = 'font-size: 11px; margin-right: 1px;';
      tag.appendChild(check);
    }

    tag.appendChild(document.createTextNode(opt.name));
    item.appendChild(tag);
    return item;
  }

  getValue() {
    return this.selectedValue ?? '';
  }

  onEnd() {
    if (this.element && this.element.parentNode) {
      this.element.parentNode.removeChild(this.element);
    }
    this.element = undefined;
  }

  isEditorElement(target: HTMLElement) {
    return this.element?.contains(target) ?? false;
  }
}

/**
 * 地理位置字段自定义编辑器
 * 以浮层形式挂载 Vue 组件 GeoField，提供「取消 / 确定」底部按钮提交。
 * 由于 GeoField 内部包含 teleport 到 body 的 Popover / Dialog（地图选点），
 * 点击浮层外部时仅对真实页面区域关闭，忽略 el-popper / el-dialog 内的点击。
 */
class GeoLocationEditor implements IEditor {
  editorType = 'GeoLocation';
  container?: HTMLElement;
  element?: HTMLElement;
  editorConfig: { field: FieldEntity };
  successCallback?: (value: any) => void;
  originalValue: any = null;
  selectedValue: any = null;
  private app: any = null;
  private outsideHandler?: (e: MouseEvent) => void;

  constructor(editorConfig: { field: FieldEntity }) {
    this.editorConfig = editorConfig;
  }

  onStart({ container, value, referencePosition, endEdit }: EditContext) {
    this.container = container;
    this.successCallback = endEdit;
    this.originalValue = value ?? null;
    this.selectedValue = value ?? null;
    this.createElement();
    if (referencePosition?.rect) this.adjustPosition(referencePosition.rect);
  }

  createElement() {
    if (!this.container) return;
    const host = document.createElement('div');
    host.className = 'vtable-geo-editor';
    host.style.cssText = `
      position: absolute;
      background: #ffffff;
      border: 1px solid #d9d9d9;
      border-radius: 8px;
      box-shadow: 0 6px 20px rgba(0,0,0,0.15);
      // 地理字段使用 inline 模式直接把面板渲染在宿主内部（不 teleport），因此面板是
      // this.element 的子节点，VTable 的 isEditorElement 判定为编辑器内部点击，不会
      // 穿透到表格。z-index: 1500 保证编辑器宿主位于 VTable 画布(0)之上。
      z-index: 1500;
      min-width: 300px;
      max-width: 600px;
      padding: 10px;
      box-sizing: border-box;
    `;

    const geoFormat = (this.editorConfig.field?.options?.geoFormat ??
      "province_city_district") as GeoFormat;
    // 这些格式选到最后一级即可直接提交，不需要确认/取消按钮；其余格式（详情、经纬度、地图选点）保留按钮
    const autoCommitFormats: GeoFormat[] = [
      "province",
      "province_city",
      "province_city_district",
      "country_region",
    ];
    const isAutoCommit = autoCommitFormats.includes(geoFormat);

    const isCompleteValue = (v: GeoValue | null | undefined, fmt: GeoFormat): boolean => {
      if (!v) return false;
      switch (fmt) {
        case "province":
          return !!v.province;
        case "province_city":
          return !!v.province && !!v.city;
        case "province_city_district":
          return !!v.province && !!v.city && !!v.district;
        case "country_region":
          return !!v.country;
        default:
          return false;
      }
    };

    const commit = (v: GeoValue | null | undefined) => {
      this.selectedValue = v ?? null;
      try {
        this.successCallback?.(v ?? "");
      } catch (err) {
        console.warn('Geo editor commit error:', err);
      }
    };
    const cancel = () => {
      try {
        this.successCallback?.(this.originalValue);
      } catch (err) {
        console.warn('Geo editor cancel error:', err);
      }
    };

    const HostComp = defineComponent({
      setup: () => {
        const val = ref<GeoValue | null>(this.originalValue);
        const onUpdate = (v: GeoValue | null) => {
          val.value = v;
          this.selectedValue = v;
          if (isAutoCommit && isCompleteValue(v, geoFormat)) {
            commit(v);
          }
        };
        return () => {
          const children: any[] = [
            h(GeoField, {
              modelValue: val.value,
              field: this.editorConfig.field,
              readonly: false,
              inline: true,
              'onUpdate:modelValue': onUpdate,
            }),
          ];
          if (!isAutoCommit) {
            children.push(
              h('div', { class: 'vtable-geo-editor__footer' }, [
                h('button', { class: 'vtable-geo-editor__btn', onClick: cancel }, t('common.cancel')),
                h(
                  'button',
                  {
                    class: 'vtable-geo-editor__btn vtable-geo-editor__btn--primary',
                    onClick: () => commit(val.value),
                  },
                  t('common.confirm'),
                ),
              ]),
            );
          }
          return h('div', {}, children);
        };
      },
    });

    this.app = createApp(HostComp);
    this.app.use(ElementPlus);
    this.app.mount(host);

    // 点击浮层外部关闭（忽略 el-popper / el-popover / el-dialog / el-select 等 teleport 内容）
    this.outsideHandler = (e: MouseEvent) => {
      const target = e.target as HTMLElement;
      const inside =
        host.contains(target) ||
        !!target.closest?.(
          '.el-popper, .el-popover, .geo-popover, .el-dialog, .el-select__popper, .vtable-geo-editor, .geo-map-overlay',
        );
      if (!inside) {
        if (this.outsideHandler) {
          document.removeEventListener('mousedown', this.outsideHandler, true);
        }
        cancel();
      }
    };
    setTimeout(() => {
      if (this.outsideHandler) document.addEventListener('mousedown', this.outsideHandler, true);
    }, 0);

    this.element = host;
    this.container.appendChild(host);
  }

  adjustPosition(rect: RectProps) {
    if (!this.element) return;

    const dropdownHeight = this.element.offsetHeight || 360;
    const cellBottom = rect.top + (rect.height || 40);
    const offsetParent = this.element.offsetParent as HTMLElement | null;
    const containerHeight = offsetParent?.clientHeight ?? window.innerHeight;
    const containerWidth = offsetParent?.clientWidth ?? window.innerWidth;
    const margin = 8;

    // 垂直方向：下方放不下就向上翻转
    let top: number;
    if (cellBottom + 4 + dropdownHeight > containerHeight) {
      top = Math.max(0, rect.top - dropdownHeight - 2);
    } else {
      top = rect.top - 1;
    }

    // 水平方向：先让宽度随内容自然展开（受 min/max 约束），渲染完成后再根据真实宽度调整
    this.element.style.top = `${top}px`;
    this.element.style.left = `${rect.left - 1}px`;
    this.element.style.width = 'auto';
    this.element.style.minWidth = '300px';
    this.element.style.maxWidth = '600px';

    requestAnimationFrame(() => {
      if (!this.element) return;
      let width = this.element.offsetWidth;

      // 若内容过宽超出容器，优先整体缩放到容器内
      if (width > containerWidth - 2 * margin) {
        width = Math.max(280, containerWidth - 2 * margin);
        this.element.style.width = `${width}px`;
      }

      const cellRight = rect.left + (rect.width || 0);
      // 若右侧会溢出，则以单元格右边缘为锚点向左展开；左侧顶到容器边缘则保留 margin
      if (rect.left - 1 + width + margin > containerWidth) {
        let left = cellRight - width - 1;
        left = Math.max(margin, left);
        this.element.style.left = `${left}px`;
      }
    });
  }

  getValue() {
    return this.selectedValue ?? '';
  }

  onEnd() {
    if (this.outsideHandler) {
      document.removeEventListener('mousedown', this.outsideHandler, true);
      this.outsideHandler = undefined;
    }
    if (this.app) {
      this.app.unmount();
      this.app = null;
    }
    if (this.element && this.element.parentNode) {
      this.element.parentNode.removeChild(this.element);
    }
    this.element = undefined;
  }

  isEditorElement(target: HTMLElement) {
    if (this.element?.contains(target)) return true;
    // 地图选点弹窗(el-dialog)经 append-to-body teleport 到 body，不在 this.element 内。
    // 若不显式判为编辑器内部点击，VTable 会结束编辑并在底层单元格重新开启（点击穿透到表格）。
    return !!target.closest?.('.geo-map-overlay, .geo-map-dialog');
  }
}

/**
 * 长文本 / 富文本浮窗编辑器需要"留在编辑器内部"的按键集合。
 *
 * VTable 在表格容器（table.getElement()）上以冒泡阶段监听 keydown，默认将
 * 方向键解释为"移动/切换单元格"、Tab 解释为"移动到右侧单元格"，
 * 导致多行编辑器里的光标移动、Tab 缩进被吞掉。
 * 因此在编辑器自身的 DOM 上截断这些按键的冒泡，交还给 textarea / Quill 处理。
 *
 * 注意：监听必须在冒泡阶段（不能用捕获阶段），否则事件无法到达编辑器内部的输入元素。
 */
const TEXT_EDITOR_INNER_KEYS = new Set([
  'ArrowLeft', 'ArrowRight', 'ArrowUp', 'ArrowDown',
  'Home', 'End', 'PageUp', 'PageDown', 'Tab',
]);

/** 长文本编辑器的缩进宽度（空格数） */
const TEXTAREA_INDENT = '    ';

/**
 * 替换 textarea 中指定区间的文本。
 * 优先使用 execCommand('insertText')，以便保留浏览器原生的撤销栈；失败时直接改 value。
 */
function replaceTextareaRange(
  textarea: HTMLTextAreaElement,
  start: number,
  end: number,
  text: string
): void {
  textarea.focus();
  textarea.setSelectionRange(start, end);

  let done = false;
  try {
    done = document.execCommand('insertText', false, text);
  } catch {
    done = false;
  }

  if (!done) {
    const value = textarea.value;
    textarea.value = value.slice(0, start) + text + value.slice(end);
    textarea.setSelectionRange(start + text.length, start + text.length);
  }
}

/**
 * textarea 的 Tab / Shift+Tab 缩进处理（不切换单元格）。
 * - Tab：无选区时在光标处插入缩进；有选区时为选区涉及的每一行行首追加缩进。
 * - Shift+Tab：删除选区涉及行的行首缩进（最多 4 个空格或 1 个制表符）。
 */
function applyTextareaIndent(textarea: HTMLTextAreaElement, outdent: boolean): void {
  const { selectionStart, selectionEnd, value } = textarea;

  // 只按整行处理：取光标/选区所在文本块 [blockStart, blockEnd)
  const blockStart = value.lastIndexOf('\n', selectionStart - 1) + 1;
  const lineEnd = value.indexOf('\n', selectionEnd);
  const blockEnd = lineEnd === -1 ? value.length : lineEnd;
  const block = value.slice(blockStart, blockEnd);

  // 光标（无选区）且为缩进 → 直接插入固定缩进即可
  if (!outdent && selectionStart === selectionEnd) {
    replaceTextareaRange(textarea, selectionStart, selectionEnd, TEXTAREA_INDENT);
    return;
  }

  let removedFromFirstLine = 0;
  const nextBlock = block
    .split('\n')
    .map((line, index) => {
      if (outdent) {
        const matched = /^(\t| {1,4})/.exec(line);
        if (!matched) return line;
        if (index === 0) removedFromFirstLine = matched[0].length;
        return line.slice(matched[0].length);
      }
      return TEXTAREA_INDENT + line;
    })
    .join('\n');

  if (nextBlock === block) return;

  replaceTextareaRange(textarea, blockStart, blockEnd, nextBlock);

  // 整块替换后光标会落到末尾，按增删的字符数把选区还原回去
  const delta = nextBlock.length - block.length;
  const nextStart = Math.max(
    blockStart,
    selectionStart + (outdent ? -removedFromFirstLine : TEXTAREA_INDENT.length)
  );
  const nextEnd = Math.max(nextStart, selectionEnd + delta);
  textarea.setSelectionRange(nextStart, nextEnd);
}

/**
 * 阻断剪贴板事件冒泡。
 * VTable 在表格容器上监听 copy / cut / paste（本项目开启了 copySelected / pasteValueToCell），
 * 会把"整表复制粘贴"套用到浮窗编辑器上，覆盖编辑器内选区文本的复制、并把粘贴内容写进多个单元格。
 */
function stopClipboardEventsBubbling(element: HTMLElement): void {
  (['copy', 'cut', 'paste'] as const).forEach((type) => {
    element.addEventListener(type, (e) => e.stopPropagation());
  });
}

// TextAreaEditor - 多行文本编辑器（浮窗 textarea，5行高，可拖动调整大小）
class TextAreaEditor implements IEditor {
  editorType = 'TextArea';
  container?: HTMLElement;
  element?: HTMLElement;
  value: string = '';
  successCallback?: () => void;

  onStart({ container, value, referencePosition, endEdit }: EditContext) {
    this.container = container;
    this.successCallback = endEdit;
    this.value = String(value ?? '') || '';
    this.createElement();
    if (referencePosition?.rect) this.adjustPosition(referencePosition.rect);
  }

  createElement() {
    const wrapper = document.createElement('div');
    wrapper.style.cssText = `
      position: absolute;
      z-index: 99999;
      background: #fff;
      border: 1px solid #d9d9d9;
      border-radius: 8px;
      box-shadow: 0 6px 20px rgba(0,0,0,0.18);
      padding: 10px;
      box-sizing: border-box;
      min-width: 260px;
      min-height: 120px;
    `;

    const textarea = document.createElement('textarea');
    textarea.value = this.value;
    textarea.rows = 5;
    textarea.style.cssText = `
      width: 100%;
      height: 100%;
      border: 1px solid #d9d9d9;
      border-radius: 4px;
      padding: 8px 10px;
      font-size: 14px;
      line-height: 1.6;
      resize: both;
      box-sizing: border-box;
      outline: none;
      font-family: inherit;
    `;

    // 聚焦/失焦边框色
    textarea.addEventListener('focus', () => { textarea.style.borderColor = '#4A90E2'; });
    textarea.addEventListener('blur', () => { textarea.style.borderColor = '#d9d9d9'; });

    // 实时同步输入内容到 this.value，确保 VTable 调用 getValue() 时能拿到最新值
    textarea.addEventListener('input', () => {
      this.value = textarea.value;
    });

    // 键盘事件：
    //   - Ctrl+Enter / Cmd+Enter → 保存并退出编辑
    //   - 纯 Enter → 阻止冒泡，防止 VTable 拦截，让 textarea 正常换行
    //   - Tab / Shift+Tab → 在文本内缩进 / 反缩进，不再切换单元格
    //   - 方向键 / Home / End / PageUp / PageDown → 阻止冒泡，在文本内移动光标而非切换单元格
    //   - Escape → 不拦截，交由 VTable 取消编辑并关闭浮窗（与表格其它单元格一致）
    textarea.addEventListener('keydown', (e) => {
      if (e.key === 'Enter') {
        if (e.ctrlKey || e.metaKey) {
          // Ctrl+Enter → 保存退出
          e.preventDefault();
          this.value = textarea.value;
          this.successCallback?.();
        } else {
          // 纯 Enter → 阻止 VTable 拦截，让 textarea 插入换行
          e.stopPropagation();
        }
        return;
      }

      if (e.key === 'Tab') {
        // Tab → 缩进（Shift+Tab 反缩进），并阻止 VTable 切换到相邻单元格
        e.preventDefault();
        e.stopPropagation();
        applyTextareaIndent(textarea, e.shiftKey);
        this.value = textarea.value;
        return;
      }

      if (TEXT_EDITOR_INNER_KEYS.has(e.key)) {
        // 光标移动 / 翻页类按键留在编辑器内部，不冒泡到 VTable
        e.stopPropagation();
      }
    });

    // 复制 / 剪切 / 粘贴留在编辑器内部，不被 VTable 的整表剪贴板逻辑覆盖
    stopClipboardEventsBubbling(textarea);

    wrapper.appendChild(textarea);
    this.element = wrapper;
    this.container?.appendChild(wrapper);

    // 自动聚焦
    setTimeout(() => textarea.focus(), 0);
  }

  adjustPosition(rect: RectProps) {
    if (!this.element) return;

    const popupHeight = 170;
    const cellBottom = rect.top + (rect.height || 40);
    const offsetParent = this.element.offsetParent as HTMLElement | null;
    const containerHeight = offsetParent?.clientHeight || window.innerHeight;

    let top: number;
    if (cellBottom + 4 + popupHeight > containerHeight) {
      top = Math.max(0, rect.top - popupHeight - 2);
    } else {
      top = rect.top - 1;
    }

    const left = rect.left - 1;
    const width = Math.max(rect.width + 2, 300);
    this.element.style.top = `${top}px`;
    this.element.style.left = `${left}px`;
    this.element.style.width = `${width}px`;
    this.element.style.height = `${popupHeight}px`;
  }

  getValue() {
    return this.value;
  }

  onEnd() {
    if (this.element && this.element.parentNode) {
      this.element.parentNode.removeChild(this.element);
    }
    this.element = undefined;
  }

  isEditorElement(target: HTMLElement) {
    return this.element?.contains(target) ?? false;
  }
}

// RichTextEditor - 富文本编辑器（浮窗弹出，集成 @opentiny/fluent-editor）
class RichTextEditor implements IEditor {
  editorType = 'RichText';
  container?: HTMLElement;
  element?: HTMLElement;
  editor: any = null;
  value: string = '';
  /** 用户是否有过操作（输入文本 / 格式变更），区分用户操作与 Quill API 加载 */
  dirty: boolean = false;
  successCallback?: () => void;

  onStart({ container, value, referencePosition, endEdit }: EditContext) {
    this.container = container;
    this.successCallback = endEdit;
    this.value = String(value ?? '') || '';
    this.dirty = false;
    this.createElement();
    if (referencePosition?.rect) this.adjustPosition(referencePosition.rect);
    this.initEditorAsync();
  }

  createElement() {
    const wrapper = document.createElement('div');
    wrapper.style.cssText = `
      position: absolute;
      z-index: 99999;
      background: #fff;
      border: 1px solid #d9d9d9;
      border-radius: 8px;
      box-shadow: 0 6px 20px rgba(0,0,0,0.18);
      padding: 0;
      box-sizing: border-box;
      overflow: hidden;
    `;

    const editorContainer = document.createElement('div');
    editorContainer.style.cssText = `
      min-height: 180px;
    `;
    editorContainer.className = 'rich-text-editor-container';
    wrapper.appendChild(editorContainer);

    // 键盘事件：浮窗内的按键不应触发 VTable 的单元格跳转。
    // 监听挂在浮窗层并使用冒泡阶段，保证事件先被 Quill 的 root 监听器处理，
    // 再在这里截断冒泡，使 VTable 容器上的 keydown 监听器收不到这些按键。
    //   - Ctrl+Enter / Cmd+Enter → 保存并退出编辑
    //   - 纯 Enter → 换行（列表续行等由 Quill 处理）
    //   - 方向键 / Home / End / PageUp / PageDown → 在富文本内移动光标
    //   - Tab / Shift+Tab → Quill 默认的缩进 / 反缩进绑定
    //   - Escape → 不拦截，交由 VTable 取消编辑并关闭浮窗
    wrapper.addEventListener('keydown', (e: KeyboardEvent) => {
      if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) {
        e.preventDefault();
        e.stopPropagation();
        this.successCallback?.();
        return;
      }
      if (e.key === 'Enter' || TEXT_EDITOR_INNER_KEYS.has(e.key)) {
        // 仅阻止冒泡，不阻止默认行为，交给 Quill / contenteditable 正常处理
        e.stopPropagation();
      }
    });

    // 复制 / 剪切 / 粘贴留在编辑器内部，不被 VTable 的整表剪贴板逻辑覆盖
    stopClipboardEventsBubbling(wrapper);

    this.element = wrapper;
    this.container?.appendChild(wrapper);
  }

  async initEditorAsync() {
    try {
      const { default: FluentEditor } = await import('@opentiny/fluent-editor');

      const editorContainer = this.element?.querySelector('.rich-text-editor-container');
      if (!editorContainer) return;

      this.editor = new FluentEditor(editorContainer as unknown as HTMLElement, {
        theme: 'snow',
        modules: {
          toolbar: [
            ['bold', 'italic', 'underline', 'strike'],
            [{ 'list': 'ordered' }, { 'list': 'bullet' }],
            ['clean'],
          ],
        },
      });

      // 加载已有内容（HTML → Delta）
      if (this.value) {
        const delta = this.editor.clipboard.convert({ html: this.value });
        this.editor.setContents(delta);
      }

      // 监听用户操作：source === 'user' 表示用户主动编辑（输入文本、加粗、列表等）
      // 设置 dirty 标记以在 getValue() 时区分"有改动"和"无改动"
      this.editor.on('text-change', (_delta: any, _oldDelta: any, source: string) => {
        if (source === 'user') {
          this.dirty = true;
        }
      });

      // 注意：编辑器内的按键拦截统一在 createElement() 的浮窗 keydown 监听里处理，
      // 这里不再单独拦截，避免捕获阶段截断导致 Quill 自身的按键绑定（列表续行等）失效
    } catch (e) {
      console.error('[RichTextEditor] 初始化失败:', e);
    }
  }

  adjustPosition(rect: RectProps) {
    if (!this.element) return;

    const popupHeight = 280;
    const cellBottom = rect.top + (rect.height || 40);
    const offsetParent = this.element.offsetParent as HTMLElement | null;
    const containerHeight = offsetParent?.clientHeight || window.innerHeight;

    let top: number;
    if (cellBottom + 4 + popupHeight > containerHeight) {
      top = Math.max(0, rect.top - popupHeight - 2);
    } else {
      top = rect.top - 1;
    }

    const left = rect.left - 1;
    const width = Math.max(rect.width + 2, 420);
    this.element.style.top = `${top}px`;
    this.element.style.left = `${left}px`;
    this.element.style.width = `${width}px`;
    this.element.style.height = `${popupHeight}px`;
  }

  getValue() {
    if (this.editor) {
      const html = (this.editor.root as HTMLElement).innerHTML;
      // Quill 空内容为 <p><br></p>，视为空
      if (html === '<p><br></p>' || html === '<br>') {
        return '';
      }

      // 用户无任何操作（输入文本/格式变更）→ 返回原始值，不触发保存
      if (!this.dirty) {
        return this.value;
      }

      // 用户有操作 → 返回编辑器的实际 HTML（含文本变更和格式变更如加粗/列表等）
      return html;
    }
    return this.value;
  }

  onEnd() {
    this.editor = null;
    if (this.element && this.element.parentNode) {
      this.element.parentNode.removeChild(this.element);
    }
    this.element = undefined;
  }

  isEditorElement(target: HTMLElement) {
    // 包含编辑器内部所有子元素（工具栏、编辑区域等）
    return this.element?.contains(target) ?? false;
  }
}

// RatingEditor - 评分编辑器（星星选择）
class RatingEditor implements IEditor {
  editorType = 'Rating';
  container?: HTMLElement;
  element?: HTMLElement;
  value: number = 0;
  successCallback?: () => void;

  onStart({ container, value, referencePosition, endEdit }: EditContext) {
    this.container = container;
    this.successCallback = endEdit;
    this.value = Number(value) || 0;
    this.createElement();
    if (referencePosition?.rect) this.adjustPosition(referencePosition.rect);
  }

  createElement() {
    const wrapper = document.createElement('div');
    wrapper.style.cssText = `
      display: flex;
      padding: 8px;
      gap: 4px;
      background: #fff;
    `;

    for (let i = 1; i <= 5; i++) {
      const star = document.createElement('span');
      star.textContent = '★';
      star.style.cssText = `
        cursor: pointer;
        font-size: 24px;
        color: ${this.value >= i ? '#F59E0B' : '#e5e7eb'};
        transition: transform 0.15s, color 0.15s;
        user-select: none;
      `;
      star.addEventListener('mouseenter', () => {
        star.style.transform = 'scale(1.2)';
      });
      star.addEventListener('mouseleave', () => {
        star.style.transform = 'scale(1)';
      });
      star.addEventListener('click', () => {
        this.value = i;
        this.successCallback?.();
      });
      wrapper.appendChild(star);
    }

    this.element = wrapper;
    this.container?.appendChild(wrapper);
  }

  adjustPosition(rect: RectProps) {
    if (!this.element) return;
    this.element.style.position = 'absolute';
    this.element.style.top = `${rect.top}px`;
    this.element.style.left = `${rect.left}px`;
    this.element.style.width = `${rect.width}px`;
  }

  getValue() {
    return this.value;
  }

  onEnd() {
    if (this.element && this.element.parentNode) {
      this.element.parentNode.removeChild(this.element);
    }
    this.element = undefined;
  }

  isEditorElement(target: HTMLElement) {
    return this.element?.contains(target) ?? false;
  }
}

// MemberEditor - 成员选择编辑器（带搜索、已选标签、选择即保存）
interface MemberInfo {
  id: string;
  name: string;
  email?: string;
  avatar?: string;
}

class MemberEditor implements IEditor {
  editorType = 'Member';
  container?: HTMLElement;
  element?: HTMLElement;
  editorConfig: {
    allowMultiple?: boolean;
    baseId?: string;
  };
  successCallback?: () => void;
  value?: unknown; // 原始值引用，用于 getValue() 中比较是否变化
  selectedIds: string[] = [];
  selectedMembers: MemberInfo[] = [];
  outsideHandler?: (e: MouseEvent) => void;
  searchTimer?: ReturnType<typeof setTimeout>;
  searchQuery = '';
  searchResults: MemberInfo[] = [];
  isLoading = false;

  // DOM 引用
  selectedTagsEl?: HTMLElement;
  searchInputEl?: HTMLInputElement;
  resultsListEl?: HTMLElement;

  constructor(editorConfig: {
    allowMultiple?: boolean;
    baseId?: string;
  }) {
    this.editorConfig = editorConfig;
  }

  onStart({ container, value, referencePosition, endEdit }: EditContext) {
    this.container = container;
    this.successCallback = endEdit;
    this.value = value; // 保存原始值引用，供 getValue() 比较
    this.selectedIds = this.extractMemberIds(value);
    this.loadSelectedMembers().then(() => {
      this.createElement();
      if (referencePosition?.rect) this.adjustPosition(referencePosition.rect);
      // 聚焦搜索框
      setTimeout(() => this.searchInputEl?.focus(), 50);
    });
  }

  extractMemberIds(value: unknown): string[] {
    if (!value) return [];
    if (Array.isArray(value)) {
      return value.map(v => typeof v === 'string' ? v : (v as any)?.id || '').filter(Boolean);
    }
    if (typeof value === 'string') {
      try { const p = JSON.parse(value); if (Array.isArray(p)) return p.map((v: any) => typeof v === 'string' ? v : v?.id || '').filter(Boolean); } catch {}
      return value ? [value] : [];
    }
    return [];
  }

  async loadSelectedMembers() {
    if (!userCacheStore || this.selectedIds.length === 0) {
      this.selectedMembers = [];
      return;
    }
    try {
      const users = await userCacheStore.fetchUsers(this.selectedIds);
      this.selectedMembers = users.map((u: any) => ({
        id: u.id,
        name: u.name || u.nickname || t('view.unknown'),
        email: u.email,
        avatar: u.avatar,
      }));
    } catch {
      this.selectedMembers = this.selectedIds.map(id => ({ id, name: t('view.unknownMember') }));
    }
  }

  createElement() {
    const wrapper = document.createElement('div');
    wrapper.style.cssText = `
      position: absolute;
      background: #ffffff;
      border: 1px solid #dcdfe6;
      border-radius: 6px;
      box-shadow: 0 4px 20px rgba(0,0,0,0.12);
      z-index: 1000;
      width: 320px;
      max-height: 360px;
      overflow: hidden;
      display: flex;
      flex-direction: column;
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
      font-size: 13px;
    `;

    // ===== 已选成员标签区域 =====
    const tagsArea = document.createElement('div');
    tagsArea.style.cssText = `
      display: flex; flex-wrap: wrap; align-items: center;
      gap: 6px; padding: 10px 12px; border-bottom: 1px solid #ebeef5;
      min-height: 40px; max-height: 90px; overflow-y: auto;
    `;
    this.selectedTagsEl = tagsArea;
    this.renderSelectedTags();
    wrapper.appendChild(tagsArea);

    // ===== 搜索输入框 =====
    const searchBox = document.createElement('div');
    searchBox.style.cssText = 'padding: 8px 12px; border-bottom: 1px solid #ebeef5;';

    const searchInput = document.createElement('input');
    searchInput.type = 'text';
    searchInput.placeholder = t('view.searchMemberPlaceholder');
    searchInput.style.cssText = `
      width: 100%; height: 32px; padding: 0 10px;
      border: 1px solid #dcdfe6; border-radius: 4px;
      font-size: 13px; outline: none; box-sizing: border-box;
    `;
    searchInput.addEventListener('focus', () => { searchInput.style.borderColor = '#409eff'; });
    searchInput.addEventListener('blur', () => { searchInput.style.borderColor = '#dcdfe6'; });
    searchInput.addEventListener('input', (e) => {
      const query = (e.target as HTMLInputElement).value;
      this.handleSearch(query);
    });
    searchInput.addEventListener('keydown', (e) => {
      if (e.key === 'Enter') {
        e.stopPropagation();
        if (!this.editorConfig.allowMultiple) {
          // 单选模式下 Enter 不保存（由点击触发）
        } else {
          // 多选模式下 Enter 保存并关闭
          this.successCallback?.();
        }
      } else if (e.key === 'Escape') {
        this.successCallback?.();
      }
    });
    this.searchInputEl = searchInput;
    searchBox.appendChild(searchInput);
    wrapper.appendChild(searchBox);

    // ===== 搜索结果列表 =====
    const resultsList = document.createElement('div');
    resultsList.style.cssText = `
      flex: 1; overflow-y: auto; min-height: 60px; padding: 4px 0;
    `;
    this.resultsListEl = resultsList;
    this.renderResults();
    wrapper.appendChild(resultsList);

    // ===== 底部提示（多选模式） =====
    if (this.editorConfig.allowMultiple) {
      const tip = document.createElement('div');
      tip.style.cssText = `
        padding: 6px 12px; font-size: 11px; color: #909399;
        text-align: center; border-top: 1px solid #ebeef5;
      `;
      tip.textContent = t('view.selectDoneHint');
      wrapper.appendChild(tip);
    }

    // 点击外部保存
    this.outsideHandler = (e: MouseEvent) => {
      if (wrapper && !wrapper.contains(e.target as Node)) {
        document.removeEventListener('mousedown', this.outsideHandler!, true);
        setTimeout(() => this.successCallback?.(), 0);
      }
    };
    setTimeout(() => document.addEventListener('mousedown', this.outsideHandler!, true), 0);

    this.element = wrapper;
    this.container?.appendChild(wrapper);
  }

  // 渲染已选成员标签
  renderSelectedTags() {
    if (!this.selectedTagsEl) return;
    this.selectedTagsEl.innerHTML = '';

    if (this.selectedMembers.length === 0) {
      const placeholder = document.createElement('span');
      placeholder.style.cssText = 'color: #c0c4cc; font-size: 13px;';
      placeholder.textContent = t('view.noMembersSelected');
      this.selectedTagsEl.appendChild(placeholder);
      return;
    }

    this.selectedMembers.forEach(member => {
      const tag = document.createElement('div');
      tag.style.cssText = `
        display: inline-flex; align-items: center; gap: 4px;
        padding: 2px 8px; background: #f5f7fa;
        border-radius: 4px; font-size: 12px;
        color: #303133; user-select: none;
      `;

      // 头像
      const avatar = document.createElement('div');
      const color = this.getAvatarColor(member.name);
      avatar.style.cssText = `
        width: 18px; height: 18px; border-radius: 50%;
        background-color: ${member.avatar ? 'transparent' : color};
        color: #fff; font-size: 9px; font-weight: 500;
        display: flex; align-items: center; justify-content: center;
        flex-shrink: 0; overflow: hidden;
      `;
      if (member.avatar) {
        const img = document.createElement('img');
        img.src = member.avatar;
        img.style.cssText = 'width: 100%; height: 100%; object-fit: cover;';
        avatar.appendChild(img);
      } else {
        avatar.textContent = (member.name || '?').charAt(0).toUpperCase();
      }

      const nameSpan = document.createElement('span');
      nameSpan.textContent = member.name;
      nameSpan.style.cssText = 'max-width: 80px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap;';

      // 删除按钮
      const removeBtn = document.createElement('span');
      removeBtn.textContent = '×';
      removeBtn.style.cssText = `
        cursor: pointer; color: #909399; font-size: 14px;
        line-height: 1; padding: 0 2px; margin-left: 2px;
      `;
      removeBtn.addEventListener('mouseenter', () => { removeBtn.style.color = '#f56c6c'; });
      removeBtn.addEventListener('mouseleave', () => { removeBtn.style.color = '#909399'; });
      removeBtn.addEventListener('click', (e) => {
        e.stopPropagation();
        this.removeMember(member.id);
      });

      tag.appendChild(avatar);
      tag.appendChild(nameSpan);
      tag.appendChild(removeBtn);
      this.selectedTagsEl!.appendChild(tag);
    });
  }

  // 渲染搜索结果
  renderResults() {
    if (!this.resultsListEl) return;
    this.resultsListEl.innerHTML = '';

    if (this.isLoading) {
      const loadingEl = document.createElement('div');
      loadingEl.style.cssText = `
        display: flex; align-items: center; justify-content: center;
        gap: 8px; padding: 24px; color: #909399; font-size: 13px;
      `;
      loadingEl.textContent = t('view.searching');
      this.resultsListEl.appendChild(loadingEl);
      return;
    }

    if (!this.searchQuery.trim()) {
      const emptyEl = document.createElement('div');
      emptyEl.style.cssText = `
        display: flex; flex-direction: column; align-items: center;
        justify-content: center; gap: 8px; padding: 32px 16px;
        color: #909399; font-size: 13px;
      `;
      emptyEl.innerHTML = `
        <svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" style="opacity:0.5">
          <circle cx="11" cy="11" r="8"></circle>
          <path d="m21 21-4.35-4.35"></path>
        </svg>
        <span>${t("view.searchPlaceholder")}</span>
      `;
      this.resultsListEl.appendChild(emptyEl);
      return;
    }

    if (this.searchResults.length === 0) {
      const emptyEl = document.createElement('div');
      emptyEl.style.cssText = `
        display: flex; flex-direction: column; align-items: center;
        justify-content: center; gap: 8px; padding: 32px 16px;
        color: #909399; font-size: 13px;
      `;
      emptyEl.innerHTML = `
        <svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" style="opacity:0.5">
          <circle cx="11" cy="11" r="8"></circle>
          <path d="m21 21-4.35-4.35"></path>
        </svg>
        <span>${t("view.noMemberFound")}</span>
      `;
      this.resultsListEl.appendChild(emptyEl);
      return;
    }

    this.searchResults.forEach(member => {
      const isSelected = this.selectedIds.includes(member.id);
      const row = document.createElement('div');
      row.style.cssText = `
        display: flex; align-items: center; gap: 10px;
        padding: 10px 12px; cursor: pointer;
        transition: background-color 0.15s;
        ${isSelected ? 'background-color: rgba(64,158,255,0.08);' : ''}
      `;

      // 头像
      const avatar = document.createElement('div');
      const color = this.getAvatarColor(member.name);
      avatar.style.cssText = `
        width: 28px; height: 28px; border-radius: 50%;
        background-color: ${member.avatar ? 'transparent' : color};
        color: #fff; font-size: 11px; font-weight: 600;
        display: flex; align-items: center; justify-content: center;
        flex-shrink: 0; overflow: hidden;
      `;
      if (member.avatar) {
        const img = document.createElement('img');
        img.src = member.avatar;
        img.style.cssText = 'width: 100%; height: 100%; object-fit: cover;';
        avatar.appendChild(img);
      } else {
        avatar.textContent = this.getInitials(member.name);
      }

      // 信息区域
      const info = document.createElement('div');
      info.style.cssText = 'flex: 1; min-width: 0; display: flex; flex-direction: column; gap: 2px;';

      const nameDiv = document.createElement('div');
      nameDiv.textContent = member.name;
      nameDiv.style.cssText = 'font-size: 13px; color: #303133; font-weight: 500; overflow: hidden; text-overflow: ellipsis; white-space: nowrap;';

      const emailDiv = document.createElement('div');
      emailDiv.textContent = member.email || '';
      emailDiv.style.cssText = 'font-size: 11px; color: #909399; overflow: hidden; text-overflow: ellipsis; white-space: nowrap;';

      info.appendChild(nameDiv);
      if (member.email) info.appendChild(emailDiv);

      // 勾选标记
      const checkMark = document.createElement('span');
      checkMark.textContent = '✓';
      checkMark.style.cssText = `
        color: #409eff; font-size: 16px; font-weight: bold;
        width: 20px; text-align: center; flex-shrink: 0;
        opacity: ${isSelected ? '1' : '0'}; transition: opacity 0.15s;
      `;

      row.appendChild(avatar);
      row.appendChild(info);
      row.appendChild(checkMark);

      row.addEventListener('mouseenter', () => { if (!isSelected) row.style.backgroundColor = '#f5f7fa'; });
      row.addEventListener('mouseleave', () => { if (!isSelected) row.style.backgroundColor = ''; });

      row.addEventListener('click', () => {
        this.toggleMember(member);
      });

      this.resultsListEl!.appendChild(row);
    });
  }

  // 搜索处理（防抖 300ms）
  handleSearch(query: string) {
    this.searchQuery = query;
    if (this.searchTimer) clearTimeout(this.searchTimer);

    if (!query.trim()) {
      this.searchResults = [];
      this.isLoading = false;
      this.renderResults();
      return;
    }

    this.isLoading = true;
    this.renderResults();

    this.searchTimer = setTimeout(async () => {
      try {
        const response = await userApi.searchUsers({
          query: query.trim(),
          per_page: 20,
        });
        this.searchResults = response.users.map((u: any) => ({
          id: u.id,
          name: u.name || u.nickname || t('view.unknown'),
          email: u.email,
          avatar: u.avatar,
        }));
      } catch (error) {
        console.error('[MemberEditor] 搜索用户失败:', error);
        this.searchResults = [];
      } finally {
        this.isLoading = false;
        this.renderResults();
      }
    }, 300);
  }

  // 选择/取消选择成员
  toggleMember(member: MemberInfo) {
    const { allowMultiple = false } = this.editorConfig;

    // 缓存成员信息到 userCacheStore，确保保存后 transformRecords 能解析到名称
    if (userCacheStore && member.name) {
      userCacheStore.cacheUser({
        id: member.id,
        name: member.name,
        email: member.email || '',
        avatar: member.avatar,
      });
    }

    if (allowMultiple) {
      // 多选：切换选择状态
      if (this.selectedIds.includes(member.id)) {
        this.selectedIds = this.selectedIds.filter(id => id !== member.id);
        this.selectedMembers = this.selectedMembers.filter(m => m.id !== member.id);
      } else {
        this.selectedIds.push(member.id);
        this.selectedMembers.push(member);
      }
      this.renderSelectedTags();
      this.renderResults();
    } else {
      // 单选：直接选中并保存
      this.selectedIds = [member.id];
      this.selectedMembers = [member];
      this.successCallback?.();
    }
  }

  // 移除已选成员（通过标签上的 x 按钮）
  removeMember(memberId: string) {
    this.selectedIds = this.selectedIds.filter(id => id !== memberId);
    this.selectedMembers = this.selectedMembers.filter(m => m.id !== memberId);
    this.renderSelectedTags();
    this.renderResults();
  }

  getAvatarColor(name: string): string {
    const colors = ['#409eff', '#67c23a', '#e6a23c', '#f56c6c', '#909399', '#8e44ad', '#16a085', '#d35400'];
    let hash = 0;
    for (let i = 0; i < (name || '').length; i++) hash = name.charCodeAt(i) + ((hash << 5) - hash);
    return colors[Math.abs(hash) % colors.length];
  }

  getInitials(name: string): string {
    if (!name) return '?';
    return name.split(' ').map(n => n[0]).join('').toUpperCase().slice(0, 2);
  }

  adjustPosition(rect: RectProps) {
    if (!this.element) return;

    const popupHeight = this.element.offsetHeight || 300;
    const cellBottom = rect.top + (rect.height || 40);
    const offsetParent = this.element.offsetParent as HTMLElement | null;
    const containerHeight = offsetParent?.clientHeight || window.innerHeight;

    let top: number;
    // 如果单元格下方剩余空间不足以容纳浮窗 → 向上弹出
    if (cellBottom + 4 + popupHeight > containerHeight) {
      top = Math.max(0, rect.top - popupHeight - 2);
    } else {
      top = rect.top - 1;
    }

    this.element.style.top = `${top}px`;
    this.element.style.left = `${rect.left - 1}px`;
    this.element.style.width = '320px';
  }

  getValue() {
    const original = this.value;

    // 提取原始值中的成员 ID 列表（支持字符串 JSON、数组、null 等多种格式）
    let originalIds: string[] = [];
    if (typeof original === 'string' && original) {
      try {
        const parsed = JSON.parse(original);
        if (Array.isArray(parsed)) {
          originalIds = parsed.map((m: any) => typeof m === 'string' ? m : m?.id || '').filter(Boolean);
        }
      } catch {
        // 不是 JSON，视为单个 ID
        originalIds = [original];
      }
    } else if (Array.isArray(original)) {
      originalIds = original.map((v: any) => typeof v === 'string' ? v : v?.id || '').filter(Boolean);
    }

    // 如果成员 ID 列表完全一致，返回原始值引用
    // 这样 VTable 的 === 比较会认为值无变化，不会用 ID 数组覆盖单元格显示
    if (originalIds.length === this.selectedIds.length &&
        originalIds.every((id, i) => id === this.selectedIds[i])) {
      return original;
    }

    return this.selectedIds;
  }

  onEnd() {
    if (this.searchTimer) clearTimeout(this.searchTimer);
    if (this.outsideHandler) {
      document.removeEventListener('mousedown', this.outsideHandler, true);
      this.outsideHandler = undefined;
    }
    if (this.element && this.element.parentNode) {
      this.element.parentNode.removeChild(this.element);
    }
    this.element = undefined;
  }

  isEditorElement(target: HTMLElement) {
    return this.element?.contains(target) ?? false;
  }
}

registerVTable.editor('text-area', new TextAreaEditor());
registerVTable.editor('rating', new RatingEditor());

const selectedRows = ref<string[]>([]);
const checkboxSelectedRows = ref<string[]>([]);

// 合并行选择与复选框选择，作为右键菜单“删除选中记录”的计数/操作依据
const selectedRecordIds = computed(() => {
  const recordIdSet = new Set<string>();
  selectedRows.value.forEach(id => { if (id) recordIdSet.add(id); });
  checkboxSelectedRows.value.forEach(id => { if (id) recordIdSet.add(id); });
  return Array.from(recordIdSet);
});

// 选中单元格范围求和（类 Excel 交互）：拖动鼠标左键框选一片数值单元格时，
// 实时统计各数值列的合计/均值，推送到底部状态栏展示
interface TableSelectionSummaryValue {
  cellCount: number; // 选中单元格总数
  fields: {
    id: string;
    name: string;
    sum: number;
    avg: number;
    count: number; // 该列被选中且为数值的单元格数
    formattedSum: string;
    formattedAvg: string;
  }[];
}

const selectionSummary = ref<TableSelectionSummaryValue | null>(null);

/** 由列索引解析对应字段：首选 orderedVisibleFields[col-1]（与 click_cell 验证过的列映射一致：col 0=序号/复选框，col 1=首数据列），getHeaderField 仅作回退 */
function fieldForCell(col: number): FieldEntity | undefined {
  if (typeof col !== 'number') return undefined;
  const byIndex = orderedVisibleFields.value[col - 1];
  if (byIndex) return byIndex;
  try {
    const fieldId = (tableInstance as any)?.getHeaderField?.(col)?.field;
    if (fieldId) return orderedVisibleFields.value.find((f) => f.id === fieldId);
  } catch {
    /* ignore */
  }
  return undefined;
}

/** 读取单元格原始值：与 click_cell 取值方式一致（兼容 values / 顶层字段 / _originalRecord.values 多种存储形态） */
function getCellRawValue(record: any, fieldId: string): any {
  if (!record || !fieldId) return undefined;
  if (record.values && record.values[fieldId] !== undefined) return record.values[fieldId];
  if (record[fieldId] !== undefined) return record[fieldId];
  if (record._originalRecord?.values && record._originalRecord.values[fieldId] !== undefined)
    return record._originalRecord.values[fieldId];
  return undefined;
}

/** 将一组 {col,row,record} 单元格转为各数值列的合计/均值 */
function computeSummaryFromCellList(cellList: { col: number; row?: number; record: any }[] | null): TableSelectionSummaryValue | null {
  if (!cellList || cellList.length === 0) return null;

  const sums: Record<string, number> = {};
  const counts: Record<string, number> = {};
  const fieldMap: Record<string, FieldEntity> = {};
  let valuedCells = 0;

  for (const { col, record } of cellList) {
    // 仅对真实数据记录求和（跳过表头/新增行：无 _recordId 或为 addButton）
    if (!record || !record._recordId || record._rowType === 'addButton') continue;
    const field = fieldForCell(col);
    if (!field || !NUMERIC_FIELD_TYPES.has(field.type as FieldTypeValue)) continue;
    const raw = getCellRawValue(record, field.id);
    if (raw === null || raw === undefined || raw === '') continue;
    const n = Number(raw);
    if (Number.isNaN(n)) continue;
    if (!sums[field.id]) {
      sums[field.id] = 0;
      counts[field.id] = 0;
      fieldMap[field.id] = field;
    }
    sums[field.id] += n;
    counts[field.id] += 1;
    valuedCells++;
  }

  // 字段按可见顺序输出
  const fieldIds = orderedVisibleFields.value.map((f) => f.id).filter((id) => fieldMap[id]);
  const fields = fieldIds.map((id) => {
    const f = fieldMap[id];
    const opts = (f.options || {}) as NumberFormatOptions;
    const formatOpts: NumberFormatOptions = { ...opts };
    if (f.type === FieldType.CURRENCY) {
      formatOpts.format = 'currency';
      if (formatOpts.precision === undefined) formatOpts.precision = 2;
    } else if (f.type === FieldType.PERCENT) {
      formatOpts.format = 'percent';
      if (formatOpts.precision === undefined) formatOpts.precision = 2;
    } else {
      formatOpts.format = 'number';
      if (formatOpts.precision === undefined) formatOpts.precision = opts.precision ?? 0;
    }
    const cnt = counts[id];
    const sum = sums[id];
    return {
      id,
      name: f.name,
      sum,
      avg: cnt > 0 ? sum / cnt : 0,
      count: cnt,
      formattedSum: formatNumberField(sum, formatOpts),
      formattedAvg: formatNumberField(cnt > 0 ? sum / cnt : 0, formatOpts),
    };
  });

  if (fields.length === 0) return null;
  return { cellCount: cellList.length, fields };
}

/** 由 VTable 选区 range（{startRow,startCol,endRow,endCol}）展开为 {col,row,record} 列表（分组表需经 subTable 取原始记录） */
function cellsFromRange(range: any): { col: number; row: number; record: any }[] {
  if (!range) return [];
  const startCol = Math.min(range.startCol, range.endCol);
  const endCol = Math.max(range.startCol, range.endCol);
  const startRow = Math.min(range.startRow, range.endRow);
  const endRow = Math.max(range.startRow, range.endRow);
  const list: { col: number; row: number; record: any }[] = [];
  for (let r = startRow; r <= endRow; r++) {
    for (let c = startCol; c <= endCol; c++) {
      let record: any = null;
      try {
        // 与 click_cell 一致：用顶层实例以全局坐标取原始记录（不经 subTable，避免坐标错位）
        record = (tableInstance as any)?.getCellOriginRecord?.(c, r);
      } catch {
        record = null;
      }
      list.push({ col: c, row: r, record });
    }
  }
  return list;
}

// 拖拽过程中按帧节流，避免高频重算
let selectionRaf: number | null = null;
let pendingCellList: { col: number; row: number; record: any }[] | null = null;
function scheduleSelectionSummary(cellList: { col: number; row: number; record: any }[]) {
  pendingCellList = cellList;
  if (selectionRaf !== null) return;
  selectionRaf = requestAnimationFrame(() => {
    selectionRaf = null;
    selectionSummary.value = computeSummaryFromCellList(pendingCellList);
    pendingCellList = null;
  });
}

/**
 * 兜底触发：VTable 不同版本对拖拽框选事件的暴露不一致（部分版本不触发
 * mouseSelectionEnd / selected 带选区）。这里在容器 mouseup 时主动读取当前选区
 * getSelectedRange()，确保拖动结束后一定重新计算求和。
 */
function onTableMouseUp() {
  const t = tableInstance as any;
  const range = t?.getSelectedRange?.();
  if (
    range &&
    typeof range.startRow === 'number' &&
    typeof range.endRow === 'number' &&
    range.startRow >= 0 &&
    range.startCol >= 0
  ) {
    selectionSummary.value = computeSummaryFromCellList(cellsFromRange(range));
  }
}

/**
 * 兜底（关键）：VTable 可能在内部 mouseup 上 stopPropagation，导致容器上的
 * DOM mouseup 收不到；且不同版本对 selected / mouseSelectionEnd 的暴露不一致。
 * 这里用 window 捕获阶段（capture=true，早于任何 stopPropagation）监听 mouseup，
 * 主动读取 tableInstance.getSelectedRange() 重新计算求和，确保拖拽框选一定生效。
 */
let dragStartCell: { col: number; row: number } | null = null;

// 通过鼠标事件坐标定位单元格（兜底，不依赖 VTable 选区）
function getCellFromEvent(e: MouseEvent): { col: number; row: number } | null {
  const t = tableInstance as any;
  const container = tableContainerRef.value;
  if (!t || !container || typeof t.getCellAt !== 'function') return null;
  const rect = container.getBoundingClientRect();
  try {
    const cell = t.getCellAt(e.clientX - rect.left, e.clientY - rect.top);
    if (cell && typeof cell.col === 'number' && cell.col >= 0 && typeof cell.row === 'number' && cell.row >= 0) return cell;
    return null;
  } catch {
    return null;
  }
}

// 由起点/终点单元格计算矩形选区并求和（不依赖 VTable 选区是否触发）
function computeRangeSummary(endCell: { col: number; row: number } | null) {
  if (dragStartCell && endCell) {
    const range = {
      startRow: Math.min(dragStartCell.row, endCell.row),
      endRow: Math.max(dragStartCell.row, endCell.row),
      startCol: Math.min(dragStartCell.col, endCell.col),
      endCol: Math.max(dragStartCell.col, endCell.col),
    };
    selectionSummary.value = computeSummaryFromCellList(cellsFromRange(range));
  }
  dragStartCell = null;
}

function onWindowMouseDownCapture(e: MouseEvent) {
  const target = e.target as HTMLElement | null;
  if (target && tableContainerRef.value && tableContainerRef.value.contains(target)) {
    dragStartCell = getCellFromEvent(e);
  }
}

function onWindowMouseUpCapture(e: MouseEvent) {
  const endCell = getCellFromEvent(e);
  computeRangeSummary(endCell);
}

let windowSelectionListenersBound = false;
function bindWindowSelectionListeners() {
  if (windowSelectionListenersBound || typeof window === 'undefined') return;
  window.addEventListener('mouseup', onWindowMouseUpCapture, true);
  window.addEventListener('mousedown', onWindowMouseDownCapture, true);
  windowSelectionListenersBound = true;
}

// 将求和摘要通过事件推送给父组件（Base.vue 底部状态栏），保证跨组件响应式可靠
watch(
  selectionSummary,
  (val) => {
    emit('selection-summary-change', val);
  },
  { immediate: true },
);

const columnWidths = ref<Record<string, number>>({});
const frozenDataRowCount = ref<number>(0); // 冻结数据行数（用于响应式更新右键菜单状态）
const deleteLoading = ref(false);

// 右键菜单相关
const contextMenuVisible = ref(false);
const contextMenuX = ref(0);
const contextMenuY = ref(0);
const contextMenuColumn = ref<FieldEntity | null>(null);
const contextMenuTarget = ref<"row" | "header" | "cell">("cell");
const contextMenuRecord = ref<RecordEntity | null>(null);
const contextMenuRow = ref<number>(-1); // 右键点击的行号（VTable 内部行索引）

// 字段属性对话框相关
const fieldDialogVisible = ref(false);
const editingFieldId = ref<string | null>(null);

// 记录详情对话框相关
const expandDialogVisible = ref(false);
const expandedRecord = ref<RecordEntity | null>(null);
// 抽屉展示的字段列表：主表记录用主表字段，子表记录用子表（目标表）字段
// 默认使用主表字段；点击子表放大按钮时切换为子表字段
const expandedFields = ref<FieldEntity[]>([]);
// 抽屉对应的表格 ID（用于保存等后端调用）
const expandedTableId = ref<string>('');

// 选中单元格相关 - 用于显示悬浮图标
const selectedCell = ref<{col: number, row: number, record: any, x: number, y: number} | null>(null);
const actionIconVisible = ref(false);

// URL 字段点击导航定时器（延时区分单击和双击）
let urlClickTimer: ReturnType<typeof setTimeout> | null = null;

// Drawer 抽屉大小（响应式）
const drawerSize = computed(() => {
  const width = window.innerWidth;
  if (width < 768) return "100%";
  if (width < 1024) return "70%";
  if (width < 1440) return "50%";
  return "600px";
});

// 获取列宽本地存储键（按表格+视图隔离，避免不同视图互相覆盖）
const getColumnWidthsStorageKey = () => {
  return `columnWidths_${props.tableId || 'default'}_${props.viewId || 'default'}`;
};

// 从 localStorage 恢复列宽
const initColumnWidths = () => {
  try {
    const key = getColumnWidthsStorageKey();
    const saved = localStorage.getItem(key);
    console.log(`[VTableView] 恢复列宽 key=${key}, saved=${saved}`);
    if (saved) {
      const parsed = JSON.parse(saved);
      if (parsed && typeof parsed === 'object' && !Array.isArray(parsed)) {
        // 只保留字段 ID -> number 的有效映射
        const valid: Record<string, number> = {};
        for (const [key, value] of Object.entries(parsed)) {
          if (typeof value === 'number' && value > 0) {
            valid[key] = value;
          }
        }
        columnWidths.value = valid;
        console.log('[VTableView] 已恢复列宽映射:', valid);
      } else {
        columnWidths.value = {};
      }
    } else {
      columnWidths.value = {};
    }
  } catch (e) {
    console.warn('[VTableView] 恢复列宽失败:', e);
    columnWidths.value = {};
  }
};

// 保存列宽到 localStorage
const saveColumnWidths = () => {
  try {
    const key = getColumnWidthsStorageKey();
    localStorage.setItem(
      key,
      JSON.stringify(columnWidths.value)
    );
    console.log(`[VTableView] 列宽已保存 key=${key}:`, columnWidths.value);
  } catch (e) {
    console.warn('[VTableView] 保存列宽失败:', e);
  }
};

// 将已缓存的列宽应用到 VTable 实例
const applyColumnWidths = () => {
  if (!tableInstance) return;

  const tableAny = tableInstance as any;
  const widths = { ...columnWidths.value };
  console.log('[VTableView] 开始应用列宽:', widths);
  orderedVisibleFields.value.forEach((field, index) => {
    const savedWidth = widths[field.id];
    if (savedWidth && typeof savedWidth === 'number') {
      const colIndex = index + 1; // 第 0 列为行号列
      try {
        const targetWidth = Math.max(60, savedWidth);
        console.log(`[VTableView] 应用列宽 col=${colIndex}, field=${field.id}, width=${targetWidth}`);
        tableAny.setColWidth(colIndex, targetWidth);
        // 部分场景下 setColWidth 不会立即生效，通过 _setColWidth 再写入一次
        if (typeof tableAny._setColWidth === 'function') {
          tableAny._setColWidth(colIndex, targetWidth, true, true);
        }
      } catch (e) {
        console.warn(`[VTableView] 应用列宽失败 col=${colIndex}:`, e);
      }
    }
  });
};

// 构建右键菜单
const contextMenuItems = computed(() => {
  const items: Array<{
    id: string;
    label: string;
    icon?: string;
    hint?: string;
    disabled?: boolean;
    divider?: boolean;
    danger?: boolean;
    action?: () => void;
  }> = [];

  if (contextMenuTarget.value === "row") {
    // 行菜单
    // items.push({ id: "view-detail", label: "查看详情", icon: "search", action: () => {
    //   if (contextMenuRecord.value) {
    //     handleExpandRecord(contextMenuRecord.value);
    //   }
    // }});

    // 冻结行功能 - 使用响应式变量 frozenDataRowCount 确保菜单状态实时更新
    const tableInstanceAny = tableInstance as any;
    const headerRowCount = tableInstanceAny?.headerRowCount ?? 1;
    // 使用响应式变量进行判断（Vue computed 会自动追踪变化）
    const frozenDataRows = frozenDataRowCount.value;
    // 当前数据行索引（从 0 开始）
    const currentDataRow = contextMenuRow.value - headerRowCount;
    // 当前行是否在冻结区（使用响应式变量判断）
    const isFrozen = frozenDataRows > 0 && currentDataRow >= 0 && currentDataRow < frozenDataRows;

    // 根据状态显示不同的菜单项
    if (isFrozen) {
      // 当前行在冻结区 → 显示取消冻结
      items.push({
        id: 'unfreeze-row',
        label: t('view.unfreezeRow'),
        icon: 'freeze',
        hint: t('view.unfreezeRowHint'),
        action: () => handleFreezeRow(true),
      });
    } else {
      // 当前行不在冻结区 → 显示冻结到此行
      const freezeCount = currentDataRow + 1;
      items.push({
        id: 'freeze-row',
        label: t('view.freezeToRow', { count: freezeCount }),
        icon: 'freeze',
        hint: t('view.freezeRowHint'),
        action: () => handleFreezeRow(false, freezeCount),
      });
    }

    items.push({ divider: true, id: "divider-freeze", label: "" });

    // 树形视图操作
    if (isTreeView.value && !props.readonly) {
      items.push({
        id: "add-child-record",
        label: t("view.addChildRecord"),
        icon: "circle-plus",
        hint: t("view.addChildRecordHint"),
        action: () => {
          handleAddChildRecord();
        },
      });

      items.push({
        id: "promote",
        label: t("view.promoteLevel"),
        icon: "promote",
        hint: t("view.promoteLevelHint"),
        action: () => handlePromoteRecord(),
      });

      items.push({
        id: "demote",
        label: t("view.demoteLevel"),
        icon: "demote",
        hint: t("view.demoteLevelHint"),
        action: () => handleDemoteRecord(),
      });

      items.push({ divider: true, id: "divider-tree", label: "" });
    }

    if (!props.readonly) {
      items.push({ id: "edit", label: t("view.editCurrentRecord"), icon: "edit", hint: t("view.editCurrentRecordHint"), action: () => handleEditRecord() });
      items.push({ id: "duplicate", label: t("view.duplicateCurrentRecord"), icon: "copy", hint: t("view.duplicateCurrentRecordHint"), action: () => handleDuplicateRecord() });
      items.push({ divider: true, id: "divider1", label: "" });

      // 始终显示"删除当前记录"
      items.push({
        id: "delete",
        label: t("view.deleteCurrentRecord"),
        icon: "delete",
        danger: true,
        hint: t("view.deleteCurrentRecordHint"),
        action: () => handleDeleteRecord(),
      });

      // 只要有选中的记录（行选择或复选框选择），就显示"删除选中的x条记录"
      const selectedCount = selectedRecordIds.value.length;
      if (selectedCount >= 1) {
        items.push({
          id: "delete-selected",
          label: t("view.deleteSelectedRecords", { count: selectedCount }),
          icon: "delete",
          danger: true,
          hint: t("view.deleteSelectedRecordsHint", { count: selectedCount }),
          action: () => handleDeleteSelectedRecords(),
        });
      }
    }
  } else if (contextMenuTarget.value === "header" && contextMenuColumn.value) {
    // 表头菜单
    const field = contextMenuColumn.value;
    const isFrozen = currentView.value?.frozenFields.includes(field.id) || false;
    const currentSort = currentSorts.value.find(s => s.fieldId === field.id);

    // 排序相关
    items.push({
      id: 'sort-asc',
      label: t('view.sortAsc'),
      icon: 'sort',
      hint: t('view.sortAscHint'),
      action: () => handleSort('asc'),
    });

    items.push({
      id: 'sort-desc',
      label: t('view.sortDesc'),
      icon: 'sort',
      hint: t('view.sortDescHint'),
      action: () => handleSort('desc'),
    });

    if (currentSort) {
      items.push({
        id: 'sort-clear',
        label: t('view.cancelSort'),
        hint: t('view.cancelSortHint'),
        action: () => handleSort(null),
      });
    }

    items.push({ id: 'divider-1', divider: true, label: '' });

    // 冻结相关
    items.push({
      id: isFrozen ? 'unfreeze' : 'freeze',
      label: isFrozen ? t('view.unfreezeColumn') : t('view.freezeColumn'),
      icon: 'freeze',
      hint: isFrozen ? t('view.unfreezeColumnHint') : t('view.freezeColumnHint'),
      action: () => handleFreeze(!isFrozen),
    });

    // 隐藏该列和字段属性需要 ADMIN 权限
    if (canManage.value) {
      items.push({
        id: 'hide',
        label: t('view.hideColumn'),
        icon: 'hide',
        hint: t('view.hideColumnHint'),
        action: () => handleHideColumn(),
      });

      items.push({ id: 'divider-2', divider: true, label: '' });

      // 字段属性
      items.push({
        id: 'field-settings',
        label: t('view.fieldSettings'),
        icon: 'settings',
        hint: t('view.fieldSettingsHint'),
        action: () => handleFieldSettings(),
      });
    }
  }

  return items;
});

// 处理排序（右键菜单触发）
// 与 sortClick 一致：同步应用层状态 + 让 VTable 内置排序通过自定义比较函数执行
const handleSort = async (direction: 'asc' | 'desc' | null) => {
  if (!currentView.value || !contextMenuColumn.value) return;

  const field = contextMenuColumn.value;
  const newSorts = direction ? [{ fieldId: field.id, direction }] : [];

  if (direction) {
    ElMessage.success(t("view.sortedByDirection", { name: field.name, direction: direction === 'asc' ? t("view.asc") : t("view.desc") }));
  } else {
    ElMessage.success(t("view.sortCancelled", { name: field.name }));
  }

  // 同步应用层排序状态
  await viewStore.updateSorts(currentView.value.id, newSorts);

  // 通知 VTable 执行内置排序（使用自定义比较函数，addButton 行自动保持在末尾）
  if (tableInstance) {
    const vTableSortState = direction ? { field: field.id, order: direction } : null;
    (tableInstance as any).updateSortState(vTableSortState); // 默认 executeSort=true
  }

  contextMenuVisible.value = false;
};

// 处理冻结/取消冻结
const handleFreeze = async (freeze: boolean) => {
  if (!currentView.value || !contextMenuColumn.value) return;

  const field = contextMenuColumn.value;
  const currentFrozen = currentView.value.frozenFields;

  // 找到该列在可见字段数组中的索引
  const fieldIndex = visibleFields.value.findIndex(f => f.id === field.id);
  if (fieldIndex === -1) return;

  let newFrozen: string[];
  if (freeze) {
    // 冻结：冻结该列及其左侧所有列
    newFrozen = visibleFields.value
      .slice(0, fieldIndex + 1)
      .map(f => f.id);
    ElMessage.success(t("view.columnFrozenLeft", { name: field.name }));
  } else {
    // 取消冻结：取消该列及其右侧所有列的冻结
    newFrozen = currentFrozen.filter(frozenId => {
      const frozenIndex = visibleFields.value.findIndex(f => f.id === frozenId);
      return frozenIndex !== -1 && frozenIndex < fieldIndex;
    });
    ElMessage.success(t("view.columnUnfrozenRight", { name: field.name }));
  }

  await viewStore.updateFrozenFields(currentView.value.id, newFrozen);
  contextMenuVisible.value = false;
};

// 处理冻结行（数据行冻结）
const handleFreezeRow = (isFrozen: boolean, freezeCount?: number) => {
  if (!tableInstance) return;

  const tableInstanceAny = tableInstance as any;
  const headerRowCount = tableInstanceAny.headerRowCount ?? 1;

  // 计算新的冻结行数
  let newFrozenRowCount: number;
  if (isFrozen) {
    // 取消冻结行：只保留表头冻结
    newFrozenRowCount = headerRowCount;
    // 更新响应式变量（取消冻结，数据行冻结数变为 0）
    frozenDataRowCount.value = 0;
    ElMessage.success(t("view.rowUnfrozen"));
  } else {
    // 冻结行：表头行数 + 数据行数
    newFrozenRowCount = headerRowCount + (freezeCount ?? 1);
    // 更新响应式变量（冻结指定数据行数）
    frozenDataRowCount.value = freezeCount ?? 1;
    ElMessage.success(t("view.rowsFrozen", { count: freezeCount ?? 1 }));
  }

  // 同时更新配置和内部状态，确保状态一致性
  tableInstanceAny.frozenRowCount = newFrozenRowCount;
  if (tableInstanceAny.internalProps) {
    tableInstanceAny.internalProps.frozenRowCount = newFrozenRowCount;
  }

  // 刷新表格渲染
  tableInstanceAny.renderWithRecreateCells();
  contextMenuVisible.value = false;
};

// 处理隐藏列
const handleHideColumn = async () => {
  if (!currentView.value || !contextMenuColumn.value) return;

  const field = contextMenuColumn.value;

  // 索引列（主键字段）不允许隐藏
  if (field.isPrimary === true) {
    ElMessage.warning(t("view.primaryColumnCannotHide"));
    contextMenuVisible.value = false;
    return;
  }

  const currentHidden = currentView.value.hiddenFields;
  const newHidden = [...currentHidden, field.id];

  await viewStore.updateHiddenFields(currentView.value.id, newHidden);
  ElMessage.success(t("view.fieldHidden", { name: field.name }));
  contextMenuVisible.value = false;
};

// 处理字段属性
const handleFieldSettings = () => {
  if (!contextMenuColumn.value) return;
  editingFieldId.value = contextMenuColumn.value.id;
  fieldDialogVisible.value = true;
  contextMenuVisible.value = false;
};

// 处理字段创建
const handleFieldCreated = async (field: any) => {
  if (!tableStore.fields.find((f) => f.id === field.id)) {
    tableStore.fields.push(field);
  }
  // 清除关联缓存并刷新记录，确保新增字段立即生效
  if (props.tableId) {
    linkApiService.clearCache();
    await tableStore.refreshRecords(props.tableId);
  }
};

// 处理字段更新
const handleFieldUpdated = async (field: any) => {
  const index = tableStore.fields.findIndex((f) => f.id === field.id);
  if (index !== -1) {
    Object.assign(tableStore.fields[index], field);
  }
  // 清除关联缓存并刷新记录，确保字段更新后关联数据显示正确
  if (props.tableId) {
    linkApiService.clearCache();
    await tableStore.refreshRecords(props.tableId);
  }
};

// 处理字段删除
const handleFieldDeleted = (fieldId: string) => {
  const index = tableStore.fields.findIndex((f) => f.id === fieldId);
  if (index !== -1) {
    tableStore.fields.splice(index, 1);
  }
};

// 处理字段重排序
const handleFieldsReordered = (fieldIds: string[]) => {
  const sortedFields = fieldIds
    .map((id) => tableStore.fields.find((f) => f.id === id))
    .filter((f): f is FieldEntity => f !== undefined);

  sortedFields.forEach((field, index) => {
    field.order = index;
  });

  tableStore.fields = sortedFields;
};

// 处理字段可见性变化（视图级隐藏/显示）
const handleFieldVisibilityChanged = async (fieldId: string, isVisible: boolean) => {
  if (!viewStore.currentView) return;

  const newHiddenFields = isVisible
    ? viewStore.currentView.hiddenFields.filter((id) => id !== fieldId)
    : [...viewStore.currentView.hiddenFields, fieldId];

  await viewStore.updateHiddenFields(viewStore.currentView.id, newHiddenFields);
};

// 处理放大按钮点击 - 打开记录详情
const handleExpandRecord = (record: RecordEntity) => {
  expandedRecord.value = record;
  // 主表记录使用主表字段和主表 ID
  expandedFields.value = tableStore.fields;
  expandedTableId.value = props.tableId;
  expandDialogVisible.value = true;
};

/**
 * 处理子表记录的放大按钮点击 - 打开记录详情抽屉
 * 与主表不同：需使用子表（目标表）的字段和 table ID
 */
const handleSubTableExpandRecord = async (cellRecord: any) => {
  if (!cellRecord) return;
  const original = cellRecord._originalRecord;
  if (!original) return;

  // 获取当前关联字段对应的目标表 ID
  const fieldId = currentLinkFieldId.value;
  if (!fieldId) return;
  const linkField = masterDetailLinkFields.value.find((f: any) => f.fieldId === fieldId);
  if (!linkField) return;
  const targetTableId = linkField.targetTableId;
  if (!targetTableId) return;

  // 获取子表字段定义
  let subFields: any[] = [];
  try {
    subFields = await masterDetailService.getTargetTableFields(targetTableId);
  } catch (e) {
    console.warn('[VTableView] 获取子表字段定义失败:', e);
  }

  // 后端返回的 LinkedRecordDetail 字段为 snake_case（created_at/updated_at），
  // 需转换为 RecordEntity 期望的 camelCase
  const recordEntity: RecordEntity = {
    id: original.id,
    tableId: targetTableId,
    values: { ...original.values },
    createdAt: original.created_at ? new Date(original.created_at).getTime() : Date.now(),
    updatedAt: original.updated_at ? new Date(original.updated_at).getTime() : Date.now(),
  };

  expandedRecord.value = recordEntity;
  expandedFields.value = subFields as FieldEntity[];
  expandedTableId.value = targetTableId;
  expandDialogVisible.value = true;
};

// 处理编辑记录
const handleEditRecord = () => {
  if (!contextMenuRecord.value) return;
  handleExpandRecord(contextMenuRecord.value);
  contextMenuVisible.value = false;
};

// 在表格末尾添加一条新记录（非分组模式「+ 添加记录」按钮点击逻辑）
// 实现策略：
// - 通过 API 创建记录后，直接追加到 store，由 watcher 统一触发 updateTableData 完成渲染
// - 这样避免了直接操作 CachedDataSource.length 导致的兼容性问题（CachedDataSource 的 length
//   在构造后不可变，appendRecords 的 Object.defineProperty 无法可靠同步），
//   同时 watcher 路径已确保 addButton 行始终追加在数据末尾（见 updateTableData）
let isAddingRecord = false;
let addRecordCooldownTimer: ReturnType<typeof setTimeout> | null = null;

// 防止 change_cell_value 事件重复处理
let processingCellKey: string | null = null;
let processingCellTimer: ReturnType<typeof setTimeout> | null = null;

const handleAddNewRecord = async () => {
  if (!props.tableId || isAddingRecord) return;
  isAddingRecord = true;
  if (addRecordCooldownTimer) {
    clearTimeout(addRecordCooldownTimer);
    addRecordCooldownTimer = null;
  }
  try {
    // F2 关键：必须走 tableStore.createRecord，它内部会：
    // 1) 调 recordService.createRecord 创建记录
    // 2) records.value.push(record)
    // 3) _bumpRecordsVersion('append', record.id) — 触发 watch 走 F3 增量 append 路径
    // 之前直接调 recordService + 手动赋值 tableStore.records = [...old, new]
    // 完全绕过了 recordsVersion bump → watch 没被触发 → VTable 看不到新行
    const newRecord = await tableStore.createRecord({
      tableId: props.tableId,
      values: {},
    });
    if (!newRecord) return;

    // createRecord 内部已经 push + bump，不需要再手动操作 records
    // 实时协作监听器（onRecordCreated）也会通过同一个 recordsVersion bump 感知

    emit('record-create');
    ElMessage.success(t('view.recordAdded'));
  } catch (error) {
    console.error('[VTableView] 添加记录失败:', error);
    ElMessage.error(t('view.addRecordFailed'));
  } finally {
    // 添加短暂冷却期，避免 VTable 事件重复触发导致一次点击添加多条记录
    addRecordCooldownTimer = setTimeout(() => {
      isAddingRecord = false;
      addRecordCooldownTimer = null;
    }, 300);
  }
};

// 处理复制记录
const handleDuplicateRecord = async () => {
  if (!contextMenuRecord.value) return;
  try {
    // 使用 tableStore.createRecord 创建记录（与删除逻辑保持一致）
    // tableId 兜底为当前视图表格 ID：实时新增等场景下记录的 tableId 可能缺失，
    // 否则会请求 /tables/undefined/fields 导致复制失败
    const newRecord = await tableStore.createRecord({
      tableId: contextMenuRecord.value.tableId || props.tableId,
      values: { ...contextMenuRecord.value.values },
    });
    if (newRecord) {
      ElMessage.success(t("view.recordDuplicated"));
    }
  } catch (error) {
    console.error("复制记录失败:", error);
    ElMessage.error(t("view.duplicateFailed"));
  }
  contextMenuVisible.value = false;
};

// 处理删除记录
const handleDeleteRecord = async () => {
  if (!contextMenuRecord.value) return;
  try {
    await ElMessageBox.confirm(
      t("view.deleteRecordConfirm"),
      t("view.deleteRecordTitle"),
      {
        confirmButtonText: t("view.confirmDelete"),
        cancelButtonText: t("view.cancel"),
        type: "warning",
        confirmButtonClass: "el-button--danger",
      },
    );
    if (contextMenuRecord.value && contextMenuRecord.value.id) {
      const recordId = contextMenuRecord.value.id;
      await tableStore.deleteRecord(recordId);
      selectedRows.value = [];
      checkboxSelectedRows.value = checkboxSelectedRows.value.filter(id => id !== recordId);
      emit("record-delete", [recordId]);
      ElMessage.success(t("view.recordDeleted"));
    }
  } catch (error: any) {
    if (error !== "cancel") {
      console.error("删除记录失败:", error);
      ElMessage.error(t("view.deleteFailed"));
    }
  }
  contextMenuVisible.value = false;
};

// 处理删除选中的记录 - 删除行选择或复选框勾选的记录
const handleDeleteSelectedRecords = async () => {
  const ids = [...selectedRecordIds.value];
  const count = ids.length;
  if (count === 0) return;
  try {
    await ElMessageBox.confirm(
      t("view.deleteSelectedConfirm", { count }),
      t("view.deleteSelectedTitle"),
      {
        confirmButtonText: t("view.confirmDelete"),
        cancelButtonText: t("view.cancel"),
        type: "warning",
        confirmButtonClass: "el-button--danger",
      },
    );
    deleteLoading.value = true;
    try {
      await tableStore.batchDeleteRecords(ids);
      emit("record-delete", ids);
      selectedRows.value = selectedRows.value.filter(id => !ids.includes(id));
      checkboxSelectedRows.value = checkboxSelectedRows.value.filter(id => !ids.includes(id));
      ElMessage.success(t("view.recordsDeleted", { count }));
    } finally {
      deleteLoading.value = false;
    }
  } catch (error: any) {
    if (error !== "cancel") {
      console.error("删除记录失败:", error);
      ElMessage.error(t("view.deleteFailed"));
    }
  }
  contextMenuVisible.value = false;
};

// 提升层级：将记录的父级设为祖父级（即上移一层）
const handlePromoteRecord = async () => {
  if (!contextMenuRecord.value || !parentFieldId.value) return;
  const record = contextMenuRecord.value;
  const currentParentIds = record.values?.[parentFieldId.value];
  if (!currentParentIds || !Array.isArray(currentParentIds) || currentParentIds.length === 0) {
    ElMessage.warning(t("view.alreadyTopLevel"));
    contextMenuVisible.value = false;
    return;
  }
  const currentParentId = currentParentIds[0];
  // 遍历树形记录，查找父记录的父级
  const findParent = (records: any[]): any => {
    for (const r of records) {
      if (r.id === currentParentId || r._recordId === currentParentId) {
        // 返回父记录，其 _originalRecord.values 包含父级字段值
        // 但我们实际上需要父记录自身的 values，所以用 _originalRecord
        return r._originalRecord || r;
      }
      if (r.children && Array.isArray(r.children)) {
        const found = findParent(r.children);
        if (found) return found;
      }
    }
    return null;
  };
  const parentRecord = findParent(treeRecords.value);
  if (!parentRecord || !parentRecord.values) {
    ElMessage.warning(t("view.parentNotFound"));
    contextMenuVisible.value = false;
    return;
  }
  const grandParentIds = parentRecord.values[parentFieldId.value];
  const newParentId = (Array.isArray(grandParentIds) && grandParentIds.length > 0) ? grandParentIds[0] : null;
  try {
    await recordService.updateRecord(record.id, {
      values: { [parentFieldId.value]: newParentId ? [newParentId] : [] },
    });
    await loadTreeRecords();
    ElMessage.success(t("view.levelPromoted"));
  } catch (error) {
    console.error("[VTableView] 提升层级失败:", error);
    ElMessage.error(t("view.promoteFailed"));
  }
  contextMenuVisible.value = false;
};

// 降低层级：将记录设为上一个兄弟节点的子级（下移一层）
const handleDemoteRecord = async () => {
  if (!contextMenuRecord.value || !parentFieldId.value) return;
  ElMessage.info(t("view.demoteWip"));
  contextMenuVisible.value = false;
};

// 处理添加子记录（树形视图）
const handleAddChildRecord = async () => {
  if (!contextMenuRecord.value || !parentFieldId.value) return;
  try {
    await recordApiService.createChildRecord(contextMenuRecord.value.id, parentFieldId.value);
    await loadTreeRecords();
    ElMessage.success(t("view.childRecordCreated"));
  } catch (error) {
    console.error("创建子记录失败:", error);
    ElMessage.error(t("view.createChildFailed"));
  }
  contextMenuVisible.value = false;
};

// 处理索引列 "+" 按钮点击（树形视图）
const handleTreeAddChildClick = async () => {
  if (!treeAddChildIcon.value || !parentFieldId.value) return;
  if (treeAddChildLoading.value) return;
  const recordId = treeAddChildIcon.value.recordId;
  clearHideTreeAddChildIconTimer();
  treeAddChildLoading.value = true;
  try {
    await recordApiService.createChildRecord(recordId, parentFieldId.value);
    await loadTreeRecords();
    ElMessage.success(t("view.childRecordCreated"));
  } catch (error) {
    console.error("创建子记录失败:", error);
    ElMessage.error(t("view.createChildFailed"));
  } finally {
    treeAddChildLoading.value = false;
    treeAddChildIconVisible.value = false;
    treeAddChildIcon.value = null;
  }
};

// 处理记录保存
// 单元格编辑撤销命令：undo 写回旧值，redo 重新提交新值（base 取编辑时的记录值快照）
const pushCellEditCommand = (
  tableId: string,
  recordId: string,
  fieldId: string,
  baseValues: Record<string, unknown>,
  oldValue: unknown,
  newValue: unknown,
) => {
  undoRedoManager.push({
    label: 'cell-edit',
    undo: async () => {
      await recordService.updateRecord(recordId, {
        values: { ...baseValues, [fieldId]: oldValue } as Record<string, CellValue>,
      });
      await tableStore.refreshRecords(tableId);
    },
    redo: async () => {
      await recordService.updateRecord(recordId, {
        values: { ...baseValues, [fieldId]: newValue } as Record<string, CellValue>,
      });
      await tableStore.refreshRecords(tableId);
    },
  });
};

const handleRecordSave = async (
  recordId: string,
  values: Record<string, unknown>,
) => {
  try {
    // 撤销快照：保存前捕获主表记录旧值（子表记录暂不接入撤销栈）
    const tableId = tableStore.currentTable?.id || "";
    const oldRecord = tableStore.records.find((r) => r.id === recordId);
    const oldValues = oldRecord ? { ...oldRecord.values } : null;

    await recordService.updateRecord(recordId, {
      values: values as Record<string, CellValue>,
    });

    // 主表记录保存：挂撤销/重做命令（undo 写回旧值，redo 重新提交新值）
    if (tableId && oldValues) {
      undoRedoManager.push({
        label: 'record-update',
        undo: async () => {
          await recordService.updateRecord(recordId, {
            values: oldValues as Record<string, CellValue>,
          });
          await tableStore.refreshRecords(tableId);
        },
        redo: async () => {
          await recordService.updateRecord(recordId, {
            values: values as Record<string, CellValue>,
          });
          await tableStore.refreshRecords(tableId);
        },
      });
    }
    // 判断保存的是主表记录还是子表记录
    // - 主表：expandedTableId === props.tableId，刷新主表记录列表
    // - 子表：expandedTableId 为目标表 ID，刷新对应子表（通过 linkApiService 清缓存 + 触发子表刷新）
    if (expandedTableId.value && expandedTableId.value !== props.tableId) {
      // 子表记录保存：清除关联缓存（关联显示值可能已变更）
      linkApiService.invalidateCacheByPattern('record_links:');
      // 若当前有展开的子表工具栏记录，触发子表数据刷新
      if (subTableToolbarRecordId.value && tableInstance) {
        await refreshSubTable(
          subTableToolbarRecordId.value,
          subTableToolbarCol.value,
          subTableToolbarRow.value,
          tableInstance,
        );
      }
    } else {
      // 主表记录保存：重新加载主表记录列表
      lastUpdatedRecordId.value = recordId; // 记录被更新的记录，刷新后滚动定位回该行
      await tableStore.refreshRecords(tableStore.currentTable?.id || "");
      // 树形视图下重新构建树（详情页中修改父级字段后层级需要重排）
      if (isTreeView.value) {
        await loadTreeRecords();
      }
    }
    ElMessage.success(t("view.saveSuccess"));
    expandDialogVisible.value = false;
    expandedRecord.value = null;
  } catch (error) {
    console.error("Error saving record-tv:", error);
    ElMessage.error(getApiErrorMessage(error, t("view.saveFailed")));
  }
};

const records = computed(() => props.records || tableStore.records);

// F4 去双层排序：Base.vue 的 filteredRecords 已经 filter + sort 完毕，
// VTableView 拿到 props.records 后不再重复排序，直接返回。
// 之前的内联 sort() 每次 recordsVersion bump 都会 O(N log N) 重排一遍，
// 而且 sort.ts 对系统字段取值有 bug（旧实现用 a.values[fieldId] 会拿到
// undefined），导致 Base.vue 系统字段排序本身就是错的 — 两层排结果才对。
// 修 sort.ts 后 Base.vue 排对，这里就不需要再排了。
const sortedRecords = computed(() => records.value);

/**
 * 数值型字段类型集合 —— 这些字段应按数值大小排序而非文本字典序
 */
const NUMERIC_FIELD_TYPES: Set<FieldTypeValue> = new Set([
  FieldType.NUMBER,
  FieldType.PROGRESS,
  FieldType.PERCENT,
  FieldType.RATING,
  FieldType.CURRENCY,
  // FieldType.AUTO_NUMBER,
  FieldType.DURATION,
]);

/**
 * 创建 VTable 列级自定义排序比较函数
 *
 * VTable 内置排序引擎对数据源（含 addButton 虚拟行）执行排序时，
 * 通过此函数确保：
 * 1. addButton 行始终排在末尾（值以 '__add_button_' 前缀标记）
 * 2. 数值型字段（number/progress/rating/currency 等）按数值大小排序
 * 3. 其他字段按文本字典序排序
 *
 * @param fieldType 字段类型，用于决定数值/文本比较策略
 * 函数签名与 VTable defaultOrderFn 一致：(v1, v2, order) => -1 | 0 | 1
 */
const ADD_BUTTON_PREFIX = '__add_button_';
const createSortComparator = (fieldType: FieldTypeValue | string): ((v1: any, v2: any, order: string) => number) => {
  const isNumeric = NUMERIC_FIELD_TYPES.has(fieldType as FieldTypeValue);

  return (v1: any, v2: any, order: string): number => {
    // addButton 虚拟行检测 —— 始终排到末尾
    const v1IsAdd = typeof v1 === 'string' && v1.startsWith(ADD_BUTTON_PREFIX);
    const v2IsAdd = typeof v2 === 'string' && v2.startsWith(ADD_BUTTON_PREFIX);
    if (v1IsAdd && v2IsAdd) return 0;
    if (v1IsAdd) return 1;
    if (v2IsAdd) return -1;

    // 根据字段类型选择比较策略
    if (isNumeric) {
      // 数值型字段：尝试解析为数字后比较，避免 "10" < "2" 的文本排序问题
      // null/undefined/空字符串视为 0（与 UI 显示一致：空进度显示为 0%）
      const n1 = v1 == null || v1 === '' ? 0 : Number(v1);
      const n2 = v2 == null || v2 === '' ? 0 : Number(v2);
      // 仍为 NaN（如纯文本 "abc"）则视为无效值，排到末尾
      if (isNaN(n1) && isNaN(n2)) return 0;
      if (isNaN(n1)) return 1;
      if (isNaN(n2)) return -1;
      if (order === 'desc') {
        return n1 === n2 ? 0 : n1 < n2 ? 1 : -1;
      }
      return n1 === n2 ? 0 : n1 > n2 ? 1 : -1;
    }

    // 文本型字段：使用默认排序逻辑（与 sortedRecords 应用层保持一致）
    if (order === 'desc') {
      return v1 === v2 ? 0 : v1 < v2 ? 1 : -1;
    }
    return v1 === v2 ? 0 : v1 > v2 ? 1 : -1;
  };
};
const fields = computed(() => tableStore.fields);
const currentView = computed(() => viewStore.currentView);

// 树形视图相关
const parentFieldId = computed(() => viewStore.currentView?.parentFieldId || null);
const isTreeView = computed(() => !!parentFieldId.value);
const treeRecords = ref<any[]>([]);
/** 组件是否已销毁（异步回调保护，避免卸载后仍触发加载） */
const isComponentDestroyed = ref(false);
/** 当前正在加载树形数据的视图 ID（防并发重复请求） */
let treeLoadingViewId = '';
/** 当前进行中的树形数据加载，供并发调用方等待同一份结果 */
let treeLoadingPromise: Promise<void> | null = null;

// 计算可见字段
const visibleFields = computed(() => {
  let result = fields.value.filter(
    (field) => (field as any).isVisible !== false,
  );
  if (currentView.value) {
    result = result.filter(
      (field) => !currentView.value!.hiddenFields.includes(field.id),
    );
  }
  return result;
});

// 计算冻结字段
const frozenFields = computed(() => {
  if (!currentView.value) return [];
  return fields.value.filter((field) =>
    currentView.value!.frozenFields.includes(field.id),
  );
});

// 获取当前排序配置
const currentSorts = computed(() => viewStore.currentSorts);

// 保持原始列顺序不变
const orderedVisibleFields = computed(() => visibleFields.value);

// ==================== 记录转换工具函数 ====================
// 将原始 RecordEntity 转换为 VTable 需要的行数据格式
// 从 buildTableConfig 中提取，供流式加载增量更新复用
// 转换记录缓存：避免流式完成后全量重转换
// key: recordId, value: 转换后的行对象
const transformedCache = new Map<string, any>();

/**
 * 构造公式整列引用（[表].[字段]）所需的表上下文：
 * 本表字段 + 全表记录（表格视图持有全表数据，无需额外请求）。
 * 跨表引用的权威值由后端 computed_values 提供，前端兜底仅支持本表。
 */
const buildFormulaTableContext = (): FormulaTableContext | undefined => {
  const tableName = tableStore.currentTable?.name;
  if (!tableName || !fields.value?.length) return undefined;
  return {
    tableName,
    tables: new Map([
      [
        tableName.toLowerCase(),
        { fields: fields.value, records: records.value },
      ],
    ]),
  };
};

/**
 * 公式单元格取值：优先后端 computed_values（权威值，含跨表引用等全量上下文计算结果），
 * 缺失时回退前端引擎实时计算（未保存行/IndexedDB 回读等场景）。
 * 返回可直接放入 VTable 行的展示值。
 */
const computeFormulaCellValue = (
  record: any,
  field: any,
  engine: FormulaEngine | null,
): string => {
  const formula = field.options?.formula as string;
  if (!formula) return '';

  // 优先后端预计算值（computed_values 以字段名为 key）
  const computedValues = record?.computed_values;
  if (computedValues && typeof computedValues === 'object') {
    const precomputed = computedValues[field.name];
    // 后端计算报错（"#ERROR: ..."）时回退前端引擎兜底计算，而非直接展示错误串
    const isBackendError =
      typeof precomputed === 'string' && precomputed.startsWith('#ERROR');
    if (precomputed !== null && precomputed !== undefined && !isBackendError) {
      // 配置了日期/日期时间显示格式时，严格按配置格式化
      const dateFormatted = formatFormulaDateByConfig(precomputed, field.options);
      if (dateFormatted !== null) return dateFormatted;
      if (typeof precomputed === 'number') {
        const resultType = FormulaEngine.inferResultType(formula);
        if (resultType === 'datetime') return formatDateTime(precomputed);
        if (resultType === 'date') return formatDate(precomputed);
        return formatNumberField(precomputed, {
          precision: (field.options?.precision as number) ?? 2,
          format: (field.options?.format as 'number' | 'currency' | 'percent') ?? 'number',
          currencySymbol: field.options?.currencySymbol as string | undefined,
          prefix: field.options?.prefix as string | undefined,
          suffix: field.options?.suffix as string | undefined,
          thousandsSeparator: field.options?.thousandsSeparator as boolean | undefined,
        });
      }
      return String(precomputed);
    }
  }

  // 回退前端实时计算
  if (!engine) return '';
  try {
    const result = engine.calculate(record, formula);
    // 引擎返回 FormulaError 对象时透出具体失败原因（如"未找到字段: xxx"）
    if (result && typeof result === 'object' && 'message' in result) {
      return String((result as FormulaError).message) || t('view.calcError');
    }
    if (result === '#ERROR') return t('view.calcError');
    // 配置了日期/日期时间显示格式时，严格按配置格式化
    const dateFormatted = formatFormulaDateByConfig(result, field.options);
    if (dateFormatted !== null) return dateFormatted;
    if (typeof result === 'number') {
      const resultType = FormulaEngine.inferResultType(formula);
      if (resultType === 'datetime') return formatDateTime(result);
      if (resultType === 'date') return formatDate(result);
      return formatNumberField(result, {
        precision: (field.options?.precision as number) ?? 2,
        format: (field.options?.format as 'number' | 'currency' | 'percent') ?? 'number',
        currencySymbol: field.options?.currencySymbol as string | undefined,
        prefix: field.options?.prefix as string | undefined,
        suffix: field.options?.suffix as string | undefined,
        thousandsSeparator: field.options?.thousandsSeparator as boolean | undefined,
      });
    }
    return String(result);
  } catch {
    return t('view.calcError');
  }
};

const transformRecords = (rawRecords: RecordEntity[]): any[] => {
  // 快速路径：所有记录已在缓存中，直接按原序返回
  if (rawRecords.length > 0 && rawRecords.every(r => r?.id && transformedCache.has(r.id))) {
    return rawRecords
      .map(r => transformedCache.get(r.id))
      .filter(Boolean) as any[];
  }

  const rows: any[] = [];
  const formulaFields = orderedVisibleFields.value.filter(f => f.type === FieldType.FORMULA);
  let formulaEngine: FormulaEngine | null = null;
  if (formulaFields.length > 0) {
    formulaEngine = new FormulaEngine(fields.value, buildFormulaTableContext());
  }

  for (const record of rawRecords) {
    // 主从表懒加载标识：仅当存在 LINK 字段且至少有一个 LINK 字段存在关联记录时才设置 children: true
    // 无关联记录的行不显示展开按钮，避免展开后显示空白
    let hasLinkedRecords = false;
    if (hasLinkFields.value) {
      for (const lf of masterDetailLinkFields.value) {
        const rawVal = record?.values?.[lf.fieldId];
        if (Array.isArray(rawVal) && rawVal.length > 0) {
          hasLinkedRecords = true;
          break;
        }
      }
    }
    // 预设 hierarchyState: CachedDataSource 模式下 dataSource.records 在 initialized 事件时为空，
    // MasterDetailPlugin.processRecordsHierarchyStates 无法遍历到记录设置 hierarchyState，
    // 需在此预设 'collapse' 确保 VTable tree-helper 能识别并显示展开按钮
    const row: any = {
      _recordId: record?.id || '',
      _originalRecord: record,
      ...(hasLinkedRecords ? { children: true, hierarchyState: 'collapse' } : {}),
    };
    orderedVisibleFields.value.forEach(field => {
      if (!field?.id || !record?.values) return;
      const rawVal = record.values[field.id];
      
      switch (field.type) {
        case FieldType.SINGLE_SELECT: {
          const opts = (field.options?.choices || field.options?.options || []) as Array<{id: string, name: string, color?: string}>;
          const selId = typeof rawVal === 'object' && rawVal !== null ? String((rawVal as any).id || '') : String(rawVal || '');
          const found = opts.find(o => o.id === selId || o.name === selId);
          row[field.id] = found?.name || selId;
          break;
        }
        case FieldType.MULTI_SELECT: {
          let items: any[] = [];
          if (Array.isArray(rawVal)) items = rawVal;
          else if (typeof rawVal === 'string') try { const p = JSON.parse(rawVal); if (Array.isArray(p)) items = p; } catch {}
          if (items.length === 0) { row[field.id] = ''; break; }
          const opts = (field.options?.choices || field.options?.options || []) as Array<{id: string, name: string}>;
          row[field.id] = items.map(v => {
            const vid = typeof v === 'object' ? String((v as any).id || '') : String(v);
            const vname = typeof v === 'object' ? String((v as any).name || '') : '';
            const of = opts.find(o => o.id === vid || o.name === vid);
            return vname || of?.name || vid;
          }).join(', ');
          break;
        }
        case FieldType.MEMBER: {
          let mems: any[] = [];
          if (Array.isArray(rawVal)) mems = rawVal;
          else if (typeof rawVal === 'string') try { const p = JSON.parse(rawVal); if (Array.isArray(p)) mems = p; } catch {}
          else if (typeof rawVal === 'object' && rawVal !== null) mems = [rawVal];
          const resolvedMembers = mems.map((m) => {
            let id = '';
            let name: string | undefined;
            if (typeof m === 'string') { id = m; }
            else if (typeof m === 'object' && m !== null) {
              id = String(m.user_id || m.id || '');
              name = m.name || undefined;
            } else { id = String(m); }
            if (!name) {
              const cached = userCacheStore.getCachedUser(id);
              name = cached?.name || id;
            }
            return { id, name: name || id };
          });
          row[field.id] = JSON.stringify(resolvedMembers);
          break;
        }
        case FieldType.ATTACHMENT: {
          if (!rawVal) { row[field.id] = ''; break; }
          if (Array.isArray(rawVal)) { row[field.id] = rawVal; break; }
          if (typeof rawVal === 'object' && rawVal !== null) {
            if ((rawVal as any).url) { row[field.id] = [rawVal]; break; }
            const arr = Object.values(rawVal);
            if (Array.isArray(arr)) { row[field.id] = arr; break; }
          }
          if (typeof rawVal === 'string') {
            try { const p = JSON.parse(rawVal); if (Array.isArray(p)) { row[field.id] = p; break; } } catch {}
            row[field.id] = rawVal; break;
          }
          row[field.id] = rawVal;
          break;
        }
        case FieldType.SIGNATURE: {
          // 签字字段：保持原始值（附件 ID string），渲染由 customLayout 处理
          row[field.id] = rawVal || '';
          break;
        }
        case FieldType.CREATED_BY:
        case FieldType.CREATED_TIME:
        case FieldType.UPDATED_BY:
        case FieldType.UPDATED_TIME:
          // 系统字段：直接读取记录元数据（records.created_by/updated_by/created_at/updated_at）
          row[field.id] = getSystemFieldDisplayValue(record, field.type, resolveSystemUserName);
          break;
        default:
          row[field.id] = rawVal;
      }
    });

    // 公式字段：优先后端 computed_values，缺失时回退前端引擎计算
    if (formulaFields.length > 0) {
      formulaFields.forEach(field => {
        row[field.id] = computeFormulaCellValue(record, field, formulaEngine);
      });
    }

    rows.push(row);
  }

  // 更新缓存（仅全量处理路径，增量路径已在快速路径命中）
  for (const row of rows) {
    if (row._recordId) {
      transformedCache.set(row._recordId, row);
    }
  }

  return rows;
};

/** 清除转换缓存（用户缓存变更、公式变更等场景需强制重转换） */
const clearTransformCache = (): void => {
  transformedCache.clear();
};

/** 转换树形记录为 VTable 分层格式 */
const transformTreeRecords = (records: any[], depth: number = 0): any[] => {
  const formulaFields = orderedVisibleFields.value.filter(f => f.type === FieldType.FORMULA);
  let formulaEngine: FormulaEngine | null = null;
  if (formulaFields.length > 0) {
    formulaEngine = new FormulaEngine(fields.value, buildFormulaTableContext());
  }

  return (records || []).map((record: any) => {
    const row: any = {
      _recordId: record?.id || '',
      _originalRecord: record,
      _depth: depth,
    };

    // 递归转换子节点
    if (record.children && record.children.length > 0) {
      row.children = transformTreeRecords(record.children, depth + 1);
      row.hierarchyState = 'expand';
    } else if (record.has_children) {
      // 有子节点标记但未加载子节点数据，设置占位
      row.children = true;
      row.hierarchyState = 'collapse';
    }

    // 映射字段值（与 transformRecords 逻辑一致）
    orderedVisibleFields.value.forEach(field => {
      if (!field?.id || !record?.values) return;
      const rawVal = record.values[field.id];

      switch (field.type) {
        case FieldType.SINGLE_SELECT: {
          const opts = (field.options?.choices || field.options?.options || []) as Array<{id: string, name: string, color?: string}>;
          const selId = typeof rawVal === 'object' && rawVal !== null ? String((rawVal as any).id || '') : String(rawVal || '');
          const found = opts.find(o => o.id === selId || o.name === selId);
          row[field.id] = found?.name || selId;
          break;
        }
        case FieldType.MULTI_SELECT: {
          let items: any[] = [];
          if (Array.isArray(rawVal)) items = rawVal;
          else if (typeof rawVal === 'string') try { const p = JSON.parse(rawVal); if (Array.isArray(p)) items = p; } catch {}
          if (items.length === 0) { row[field.id] = ''; break; }
          const opts = (field.options?.choices || field.options?.options || []) as Array<{id: string, name: string, color?: string}>;
          row[field.id] = items.map(v => {
            const vid = typeof v === 'object' ? String((v as any).id || '') : String(v);
            const vname = typeof v === 'object' ? String((v as any).name || '') : '';
            const of = opts.find(o => o.id === vid || o.name === vid);
            return vname || of?.name || vid;
          }).join(', ');
          break;
        }
        case FieldType.MEMBER: {
          let mems: any[] = [];
          if (Array.isArray(rawVal)) mems = rawVal;
          else if (typeof rawVal === 'string') try { const p = JSON.parse(rawVal); if (Array.isArray(p)) mems = p; } catch {}
          else if (typeof rawVal === 'object' && rawVal !== null) mems = [rawVal];
          const resolvedMembers = mems.map((m) => {
            let id = '';
            let name: string | undefined;
            if (typeof m === 'string') { id = m; }
            else if (typeof m === 'object' && m !== null) {
              id = String(m.user_id || m.id || '');
              name = m.name || undefined;
            } else { id = String(m); }
            if (!name) {
              const cached = userCacheStore.getCachedUser(id);
              name = cached?.name || id;
            }
            return { id, name: name || id };
          });
          row[field.id] = JSON.stringify(resolvedMembers);
          break;
        }
        case FieldType.ATTACHMENT: {
          // 附件字段：保持原始值，渲染由 customLayout 处理
          row[field.id] = rawVal;
          break;
        }
        case FieldType.SIGNATURE: {
          // 签字字段：保持原始值（附件 ID string），渲染由 customLayout 处理
          row[field.id] = rawVal || '';
          break;
        }
        case FieldType.FORMULA: {
          row[field.id] = computeFormulaCellValue(record, field, formulaEngine);
          break;
        }
        case FieldType.CREATED_BY:
        case FieldType.CREATED_TIME:
        case FieldType.UPDATED_BY:
        case FieldType.UPDATED_TIME:
          // 系统字段：直接读取记录元数据（records.created_by/updated_by/created_at/updated_at）
          row[field.id] = getSystemFieldDisplayValue(record, field.type, resolveSystemUserName);
          break;
        default: {
          row[field.id] = rawVal ?? '';
          break;
        }
      }
    });

    // 缓存转换结果
    if (row._recordId) {
      transformedCache.set(row._recordId, row);
    }

    return row;
  });
};

/** 加载树形视图记录 */
const loadTreeRecords = async () => {
  if (isComponentDestroyed.value) return;
  // 仅加载当前组件所绑定表格的视图树形数据，避免表格切换/初始化残留时误调其他表格接口
  const current = viewStore.currentView;
  if (!current || current.tableId !== props.tableId) {
    treeRecords.value = [];
    return;
  }
  const viewId = props.viewId;
  if (!isTreeView.value || !viewId) {
    treeRecords.value = [];
    return;
  }
  // 防并发重复：同一视图的加载仍在进行中时复用该次加载，
  // 保证调用方（如树形搜索）在数据真正就绪、表格重建完成后再执行后续操作
  if (treeLoadingViewId === viewId && treeLoadingPromise) {
    return treeLoadingPromise;
  }
  treeLoadingViewId = viewId;
  treeLoadingPromise = (async () => {
    treeLoading.value = true;
    try {
      // 传递搜索关键词，后端筛选时会包含匹配记录的父级上下文
      const searchParam = searchInput.value ? searchInput.value.trim() : '';
      const data = await viewApiService.getViewTreeRecords(viewId, searchParam);
      if (isComponentDestroyed.value) return;
      // 保存后端返回的原始树结构，筛选/排序与格式转换在 treeDisplayRecords 中按需进行
      treeRecords.value = data.tree || [];
      updateTable();
    } catch (error) {
      console.error('[VTableView] 加载树形记录失败:', error);
      if (!isComponentDestroyed.value) treeRecords.value = [];
    } finally {
      treeLoadingViewId = '';
      treeLoadingPromise = null;
      treeLoading.value = false;
    }
  })();
  return treeLoadingPromise;
};

/**
 * 树形视图的最终展示数据。
 *
 * 父组件已根据视图的筛选/排序配置计算出 props.records（扁平、已筛选并排序）。
 * 树形结构必须保留层级关系，因此这里只让「叶子节点」参与筛选与排序：
 * - 筛选：仅保留命中的叶子节点；父级节点只要存在命中的后代就保留，用于维持层级上下文。
 * - 排序：仅对每一层中的叶子节点排序；父级节点保持原有位置不变，避免打乱层级。
 */
const treeDisplayRecords = computed(() => {
  const raw = treeRecords.value;
  if (!isTreeView.value || raw.length === 0) return raw;

  const visible = props.records || [];
  // props.records 为空（数据尚未加载完成）时不参与筛选，避免整棵树被清空
  const hasVisible = visible.length > 0;
  // 记录 ID → 在已筛选/排序结果中的序号，用于筛选命中判断与叶子排序
  const orderMap = new Map<string, number>();
  if (hasVisible) {
    visible.forEach((record: any, index: number) => {
      if (record?.id) orderMap.set(String(record.id), index);
    });
  }

  // 1) 筛选：仅叶子节点参与
  const filterNodes = (nodes: any[]): any[] => {
    const result: any[] = [];
    for (const node of nodes) {
      const children = node?.children || [];
      if (children.length > 0) {
        const keptChildren = filterNodes(children);
        if (keptChildren.length > 0) {
          result.push({ ...node, children: keptChildren, has_children: true });
        }
        continue;
      }
      // 标记为有子节点但未加载子节点数据的节点：无法判断其后代，保留
      if (node?.has_children) {
        result.push(node);
        continue;
      }
      if (!hasVisible || orderMap.has(String(node?.id))) {
        result.push(node);
      }
    }
    return result;
  };

  const filtered = hasVisible ? filterNodes(raw) : raw;

  // 2) 排序：仅叶子节点参与，父级节点保持原有位置
  const sortLeafNodes = (nodes: any[]): any[] => {
    const withSortedChildren = nodes.map(node => (
      node?.children?.length ? { ...node, children: sortLeafNodes(node.children) } : node
    ));
    // 父级节点（有子节点的分支）位置固定，叶子节点在剩余位置按排序结果排列
    const branchFlags = withSortedChildren.map(node => !!(node?.children && node.children.length > 0));
    const leaves = withSortedChildren.filter((_, index) => !branchFlags[index]);
    if (leaves.length <= 1) return withSortedChildren;

    const sortedLeaves = [...leaves].sort((a, b) => {
      const aIndex = orderMap.get(String(a?.id));
      const bIndex = orderMap.get(String(b?.id));
      const ai = aIndex === undefined ? Number.MAX_SAFE_INTEGER : aIndex;
      const bi = bIndex === undefined ? Number.MAX_SAFE_INTEGER : bIndex;
      return ai - bi;
    });

    const result = new Array(withSortedChildren.length);
    branchFlags.forEach((isBranch, index) => {
      if (isBranch) result[index] = withSortedChildren[index];
    });
    let leafIndex = 0;
    for (let i = 0; i < withSortedChildren.length; i++) {
      if (!branchFlags[i]) result[i] = sortedLeaves[leafIndex++];
    }
    return result;
  };

  return transformTreeRecords(hasVisible ? sortLeafNodes(filtered) : filtered);
});

// ========== 关联字段分组：值归一化与组名映射 ==========

// 关联字段作为分组字段时的 ID → 显示名映射：fieldId -> { 记录ID: 名称 }
const linkGroupNameMaps = ref<Record<string, Record<string, string>>>({});

// 归一化关联字段值为 ID 数组：兼容数组、JSON 字符串（'["id"]'）、裸 ID
function normalizeLinkIds(val: unknown): string[] {
  let arr: unknown = val;
  if (typeof arr === 'string') {
    const s = arr.trim();
    if (s.startsWith('[') && s.endsWith(']')) {
      try {
        const p = JSON.parse(s);
        if (Array.isArray(p)) arr = p;
      } catch {
        // 非法 JSON，按单值处理
      }
    } else {
      return s ? [s] : [];
    }
  }
  if (!Array.isArray(arr)) {
    return arr === null || arr === undefined || arr === '' ? [] : [String(arr)];
  }
  return arr
    .map(v => (typeof v === 'object' && v !== null ? String((v as any).id || '') : String(v)))
    .map(s => s.trim())
    .filter(Boolean);
}

// 从关联记录提取显示文本（优先配置的显示字段，其次首个非空值）
function getLinkRecordLabel(record: { id: string; values: Record<string, unknown> }, field: any): string {
  const config = field?.config as Record<string, unknown> | undefined;
  const displayFieldId = String(config?.displayFieldId ?? '');
  const pick = (v: unknown): string => {
    if (v === null || v === undefined || v === '') return '';
    if (typeof v === 'object') {
      const name = (v as { name?: string }).name;
      return name ? String(name) : '';
    }
    return String(v);
  };
  if (displayFieldId) {
    const text = pick(record.values?.[displayFieldId]);
    if (text) return text;
  }
  for (const v of Object.values(record.values || {})) {
    const text = pick(v);
    if (text) return text;
  }
  return record.id;
}

// 需要投影归一化的分组字段（关联 + 查找）：值存在数组/JSON 串/单值多种存储形态
const getProjectedGroupFieldIds = (): string[] => {
  if (!props.groupBy || props.groupBy.length === 0) return [];
  return props.groupBy.filter(fid => {
    const f = fields.value.find((x: any) => x.id === fid);
    return f?.type === FieldType.LINK || f?.type === FieldType.LOOKUP;
  });
};

// 分组中的关联字段列表（需要 ID→名称映射、新记录预填关联数组）
const getLinkGroupFieldIds = (): string[] => {
  if (!props.groupBy || props.groupBy.length === 0) return [];
  return props.groupBy.filter(fid => {
    const f = fields.value.find((x: any) => x.id === fid);
    return f?.type === FieldType.LINK;
  });
};

// 为关联分组字段加载 ID→名称映射（目标表记录），完成后全量重建表格以刷新组名
let linkGroupNamesLoading = false;
async function ensureLinkGroupNames() {
  const linkGroupFieldIds = getLinkGroupFieldIds();
  if (linkGroupFieldIds.length === 0 || linkGroupNamesLoading) return;
  linkGroupNamesLoading = true;
  let updated = false;
  try {
    for (const fid of linkGroupFieldIds) {
      if (linkGroupNameMaps.value[fid]) continue;
      const field = fields.value.find((x: any) => x.id === fid);
      const targetTableId = String((field?.config as any)?.linkedTableId || '');
      if (!targetTableId) continue;
      try {
        const result = await linkApiService.searchLinkableRecords(targetTableId, {
          page: 1,
          per_page: 200,
        });
        const map: Record<string, string> = {};
        for (const r of result.items) {
          map[r.id] = getLinkRecordLabel(r, field);
        }
        linkGroupNameMaps.value = { ...linkGroupNameMaps.value, [fid]: map };
        updated = true;
      } catch (error) {
        console.error('[VTableView] 加载关联分组名称失败:', error);
      }
    }
  } finally {
    linkGroupNamesLoading = false;
  }
  if (updated) {
    // 映射就绪后重建表格，组名由 ID 串变为记录名称
    updateTable();
  }
}

// 将组名（归一化 ID 串）映射为关联记录名称
// vtableMergeName 类型不保证为字符串（可能为数组等），需做类型防御
function mapLinkGroupNames(groupName: unknown): string {
  if (groupName === null || groupName === undefined || groupName === '') return '';
  if (Array.isArray(groupName)) {
    return groupName
      .map(v => mapLinkGroupNames(v))
      .filter(Boolean)
      .join(', ');
  }
  if (typeof groupName !== 'string') {
    return String(groupName);
  }
  const mergedMap: Record<string, string> = {};
  for (const fid of getLinkGroupFieldIds()) {
    Object.assign(mergedMap, linkGroupNameMaps.value[fid] || {});
  }
  if (Object.keys(mergedMap).length === 0) return groupName;
  return groupName
    .split(',')
    .map(id => mergedMap[id.trim()] || id.trim())
    .join(', ');
}

// 为分组模式构建记录（在每个分组末尾插入虚拟「添加记录」行）
const buildGroupedRecords = (tableRecords: any[]): any[] => {
  if (!props.groupBy || props.groupBy.length === 0) return tableRecords;

  // 关联/查找字段作为分组字段：将值投影为归一化串（原始值备份到 __linkRaw_<fieldId>），
  // 使同一值（数组/JSON 串/单值等不同存储形态）得到相同分组键
  const projectedFieldIds = getProjectedGroupFieldIds();
  const linkGroupFieldIds = getLinkGroupFieldIds();
  if (projectedFieldIds.length > 0) {
    for (const row of tableRecords) {
      for (const fid of projectedFieldIds) {
        const rawKey = `__linkRaw_${fid}`;
        if (row[rawKey] !== undefined) continue; // 幂等：已投影过
        row[rawKey] = row[fid];
        row[fid] = normalizeLinkIds(row[fid]).join(',');
      }
    }
  }

  const groupToRecords = new Map<string, any[]>();
  for (const row of tableRecords) {
    const groupKey = props.groupBy.map(fieldId => {
      const val = row[fieldId];
      return val !== null && val !== undefined && val !== '' ? String(val) : '__empty__';
    }).join('||');
    if (!groupToRecords.has(groupKey)) {
      groupToRecords.set(groupKey, []);
    }
    groupToRecords.get(groupKey)!.push(row);
  }

  const rebuiltRecords: any[] = [];
  for (const [, records] of groupToRecords) {
    rebuiltRecords.push(...records);

    const groupValues: Record<string, any> = {};    // 新记录预填数据（emit 给父组件）：关联字段为原始 ID 数组
    const groupRowValues: Record<string, any> = {}; // addButton 行字段值：与真实记录的投影值一致，确保归入同一分组
    props.groupBy.forEach(fieldId => {
      // 查找字段为计算字段，不参与新记录预填
      if (linkGroupFieldIds.includes(fieldId)) {
        groupValues[fieldId] = normalizeLinkIds(records[0][`__linkRaw_${fieldId}`] ?? records[0][fieldId]);
      } else if (!projectedFieldIds.includes(fieldId)) {
        groupValues[fieldId] = records[0][fieldId] ?? null;
      }
      groupRowValues[fieldId] = records[0][fieldId] ?? null;
    });

    const addButtonRecord: any = {
      _recordId: '__add_button__',
      _originalRecord: null,
      _rowType: 'addButton',
      _groupValues: { ...groupValues },
    };

    for (const fieldId of props.groupBy) {
      addButtonRecord[fieldId] = groupRowValues[fieldId];
    }

    orderedVisibleFields.value.forEach(field => {
      if (!props.groupBy!.includes(field.id)) {
        // 为每个字段设置唯一值，避免与上面空行合并
        const uniqueMarker = `__add_button_${Date.now()}_${field.id}__`;
        addButtonRecord[field.id] = uniqueMarker;
      }
    });

    rebuiltRecords.push(addButtonRecord);
  }

  return rebuiltRecords;
};

// 生成五角星 SVG path 数据
const getStarPath = (cx: number, cy: number, outerR: number, points: number, innerRatio: number): string => {
  const innerR = outerR * innerRatio;
  const step = Math.PI / points;
  const startAngle = -Math.PI / 2;
  const parts: string[] = [];

  for (let i = 0; i < points * 2; i++) {
    const r = i % 2 === 0 ? outerR : innerR;
    const angle = startAngle + i * step;
    const x = cx + r * Math.cos(angle);
    const y = cy + r * Math.sin(angle);
    parts.push(`${i === 0 ? 'M' : 'L'}${x.toFixed(2)},${y.toFixed(2)}`);
  }
  parts.push('Z');
  return parts.join('');
};

// 按字段配置的日期格式格式化单元格显示值
const formatDateByConfig = (cellValue: any, fmt: string): string => {
  if (cellValue == null || cellValue === '') return '';
  if (fmt === 'YYYY-MM-DD') {
    return formatDate(cellValue);
  }
  let date: Date | null = null;
  if (cellValue instanceof Date) {
    date = cellValue;
  } else if (typeof cellValue === 'number') {
    const d = new Date(cellValue);
    if (!isNaN(d.getTime())) date = d;
  } else if (typeof cellValue === 'string') {
    const s = cellValue.trim();
    // 已是紧凑格式则直接展示，避免被重新解析导致偏移
    if (fmt === 'MMDD' && /^\d{4}$/.test(s)) return s;
    if (fmt === 'MM-DD' && /^\d{2}-\d{2}$/.test(s)) return s;
    if (fmt === 'YYYYMMDD' && /^\d{8}$/.test(s)) return s;
    if (fmt === 'YYYYMM' && /^\d{6}$/.test(s)) return s;
    if (fmt === 'YYYY-MM' && /^\d{4}-\d{2}$/.test(s)) return s;
    const ts = Date.parse(s);
    if (!isNaN(ts)) date = new Date(ts);
  }
  if (!date) return String(cellValue);
  const y = date.getFullYear();
  const m = String(date.getMonth() + 1).padStart(2, '0');
  const d = String(date.getDate()).padStart(2, '0');
  switch (fmt) {
    case 'YYYY-MM': return `${y}-${m}`;
    case 'YYYYMM': return `${y}${m}`;
    case 'MMDD': return `${m}${d}`;
    case 'MM-DD': return `${m}-${d}`;
    case 'YYYYMMDD': return `${y}${m}${d}`;
    default: return `${y}-${m}-${d}`;
  }
};

// 根据字段类型获取 VTable 列配置
const getCellTypeConfig = (field: any): Record<string, any> => {
  const config: Record<string, any> = {};
  
  switch (field.type) {
    case FieldType.PROGRESS:
      config.cellType = 'progressbar';
      config.min = 0;
      config.max = 100;
      config.fieldFormat = (record: any) => {
        const value = record?.[field.id];
        const num = Number(value);
        return isNaN(num) ? '0%' : `${Math.round(num)}%`;
      };
      config.style = {
        barColor: '#409eff',
        barBgColor: '#e5e7eb',
        barHeight: '20%',
        barBottom:'30%',
        textAlign: 'center',
        textBaseline: 'middle',
        fontSize: 12,
        color: '#374151',
        fontWeight: '500',
      };
      break;
    case FieldType.CHECKBOX:
      // 复选框使用内置开关控件（cellType:'switch'）。
      // 注意：VTable 的 switch 单元格会忽略 customLayout/customRender，
      // 导致“新增记录行”（_rowType === 'addButton'）的覆盖逻辑失效、开关控件仍被渲染。
      // 因此将该行的 cellType 动态切换为 'text'，使其与其它字段类型一致（显示占位背景、不渲染控件）。
      config.cellType = (args: any) => {
        const { table, col, row } = args;
        if (!table) return 'switch';
        try {
          const record = table.getCellOriginRecord(col, row);
          if (record && record._rowType === 'addButton') {
            return 'text';
          }
        } catch (_e) {
          // 单元格类型解析阶段记录尚未就绪时忽略异常，避免影响开关交互
        }
        return 'switch';
      };
      config.style = {
        textAlign: 'center'
      };
      break;
    case FieldType.RICH_TEXT:
      config.cellType = 'text';
      config.fieldFormat = (record: any) => {
        const value = record?.[field.id];
        if (value == null || value === '') return '';
        // 过滤 HTML 标签，仅保留纯文本
        const tmp = document.createElement('div');
        tmp.innerHTML = String(value);
        return tmp.textContent || tmp.innerText || '';
      };
      break;
    case FieldType.URL:
      config.cellType = 'link';
      config.editor = 'input';
      config.linkJump = false; // 禁用 VTable 自动跳转，由 click_cell 延时导航控制
      break;
    case FieldType.EMAIL:
      config.cellType = 'link';
      config.editor = 'input';
      break;
    case FieldType.DATE: {
      const dateFormat = (field.options?.dateFormat as string) || 'YYYY-MM-DD';
      config.cellType = 'text';
      config.style = {
        textAlign: 'center'
      };
      config.fieldFormat = (value: any) => {
        // fieldFormat 接收的是整条 record，需用 field.id 提取单元格值
        const cellValue = value?.[field.id];
        if (cellValue == null || cellValue === '') return '';
        return formatDateByConfig(cellValue, dateFormat);
      };
      // 按配置格式选择对应的 VTable 编辑器：年月 / 月日 / 完整日期
      if (dateFormat === 'YYYY-MM' || dateFormat === 'YYYYMM') {
        config.editor = 'date-month';
      } else if (dateFormat === 'MMDD' || dateFormat === 'MM-DD') {
        config.editor = 'date-month-day';
      } else {
        config.editor = 'date-only';
      }
      break;
    }
    case FieldType.DATE_TIME:
      config.cellType = 'text';
      config.fieldFormat = (value: any) => {
        // fieldFormat 接收的是整条 record，需用 field.id 提取单元格值
        const cellValue = value?.[field.id];
        if (cellValue == null || cellValue === '') return '';
        // 处理 Date 对象
        if (cellValue instanceof Date) {
          return formatDateTime(cellValue.getTime());
        }
        // 处理数字时间戳
        if (typeof cellValue === "number") {
          return formatDateTime(cellValue);
        }
        // 处理字符串
        if (typeof cellValue === "string") {
          return formatDateTime(cellValue);
        }
        return String(cellValue);
      };
      config.editor = 'date-time';
      break;
    case FieldType.SINGLE_SELECT:
      config.cellType = 'text';
      break;
    case FieldType.MULTI_SELECT:
      config.cellType = 'text';
      break;
    case FieldType.RATING:
      config.cellType = 'text';
      break;
    case FieldType.MEMBER:
      config.cellType = 'text';
      break;
    case FieldType.GEOLOCATION:
      config.cellType = 'text';
      config.fieldFormat = (record: any) =>
        formatGeoValue(record?.[field.id], field?.options?.geoFormat);
      break;
    case FieldType.LINK:
      config.cellType = 'text';
      config.fieldFormat = (record: any) => {
        // 分组模式下 LINK 分组字段值已被投影为 ID 串，原始值备份在 __linkRaw_<fieldId>
        const rawBackup = record?.[`__linkRaw_${field.id}`];
        const rawIds: string[] = rawBackup !== undefined ? rawBackup : record?.[field.id];
        if (!rawIds) return '';
        const recordId = record?._originalRecord?.id || record?._recordId || '';
        const cacheKey = recordId ? `${recordId}:${field.id}` : '';

        if (cacheKey && linkLoadingStates[cacheKey]) return t('common.loading');
        if (cacheKey && linkErrorStates[cacheKey]) return t('view.linkLoadFailed');

        const displayValues = cacheKey ? linkDisplayCache[cacheKey] : undefined;
        if (displayValues && displayValues.length > 0) {
          return displayValues.join(', ');
        }
        if (Array.isArray(rawIds) && rawIds.length > 0) {
          return t('view.linkCount', { count: rawIds.length });
        }
        return '';
      };
      break;
    case FieldType.NUMBER:
    case FieldType.PERCENT:
    case FieldType.CURRENCY:
    case FieldType.DURATION:
      config.cellType = 'text';
      config.editor = 'input';
      config.style = {
        textAlign: 'right'
      };
      config.fieldFormat = (record: any) => {
        const value = record?.[field.id];
        if (value === null || value === undefined || value === '') return '';
        const num = Number(value);
        if (Number.isNaN(num)) return String(value);

        const options = field.options || {};
        const format =
          field.type === FieldType.CURRENCY
            ? 'currency'
            : field.type === FieldType.PERCENT
              ? 'percent'
              : 'number';

        return formatNumberField(num, {
          precision: options.precision ?? 0,
          format,
          currencySymbol: options.currencySymbol,
          prefix: options.prefix,
          suffix: options.suffix,
          thousandsSeparator: options.thousandsSeparator,
        });
      };
      break;
    case FieldType.PHONE:
    case FieldType.BARCODE:
      config.cellType = 'text';
      config.editor = 'input';
      break;
    // 公式/只读字段，不绑定编辑器
    case FieldType.FORMULA:
    case FieldType.LOOKUP:
    case FieldType.AUTO_NUMBER:
    case FieldType.CREATED_BY:
    case FieldType.CREATED_TIME:
    case FieldType.UPDATED_BY:
    case FieldType.UPDATED_TIME:
      config.cellType = 'text';
      // 不设置 editor，保持只读
      break;
    default:
      // 文本类、数字类等使用默认 text 类型
      config.cellType = 'text';
      config.editor = 'input';
      break;
  }
  
  return config;
};

/**
 * 子表列增强器
 * 让子表字段渲染样式与主表保持一致：
 * - 复用主表 getCellTypeConfig 的 cellType / fieldFormat / style / editor 配置
 * - 为复杂类型字段（单选/多选/附件/成员/评分等）添加 customLayout，复用主表的渲染逻辑
 * - 为公式/自动编号等字段添加 customRender
 *
 * 该函数作为 useMasterDetail.setColumnEnhancer 的回调注入，在 preloadColumns 阶段执行
 */
const enhanceSubTableColumns = (columns: any[], targetFields: any[]): any[] => {
  return columns.map((col: any) => {
    const field = targetFields.find((f) => f.id === col.field);
    if (!field) return col;

    // 合并主表 getCellTypeConfig 的配置（cellType / fieldFormat / style / editor）
    const cellTypeConfig = getCellTypeConfig(field);
    const enhancedCol = { ...col, ...cellTypeConfig };

    // 为复杂类型字段添加 customLayout（复用主表的 VRender 渲染逻辑）
    const layoutTypes = [
      FieldType.SINGLE_SELECT,
      FieldType.MULTI_SELECT,
      FieldType.MEMBER,
      FieldType.RATING,
      FieldType.ATTACHMENT,
    ];
    if (layoutTypes.includes(field.type as typeof layoutTypes[number])) {
      enhancedCol.customLayout = (args: any) => {
        const { table, row, col: colIdx, rect } = args;
        if (!table) return { renderDefault: true };

        const value = table.getCellValue(colIdx, row);
        if (value === null || value === undefined) return { renderDefault: true };

        const cellHeight = rect?.height || table.getCellRect(colIdx, row).height || 40;
        const cellWidth = rect?.width || table.getCellRect(colIdx, row).width || 150;
        const fontFamily = 'system-ui, -apple-system, sans-serif';
        const fontSize = 12;

        const measureText = (text: string): number => {
          try {
            if (table && typeof table.measureText === 'function') {
              const result = table.measureText(text, { fontSize, fontFamily });
              if (result && typeof result.width === 'number') return result.width;
            }
          } catch (_) { /* ignore */ }
          return text.length * 7;
        };

        switch (field.type) {
          case FieldType.SINGLE_SELECT: {
            const val = String(value);
            const options = (field.options?.choices || field.options?.options || []) as Array<{id: string, name: string, color?: string}>;
            const found = options.find(o => o.id === val || o.name === val);
            const displayName = found?.name || val;
            const color = found?.color;

            const tagHeight = 26;
            const textWidth = measureText(displayName);
            const tagWidth = Math.min(textWidth + 16, cellWidth);
            const xOffset = Math.max(0, (cellWidth - tagWidth) / 2);
            const yOffset = Math.max(0, (cellHeight - tagHeight) / 2);

            const container = createGroup({ width: cellWidth, height: cellHeight });
            const bg = createRect({ x: xOffset, y: yOffset, width: tagWidth, height: tagHeight, cornerRadius: 12, fill: color });
            container.add(bg);
            const text = createText({ x: xOffset + 8, y: yOffset + tagHeight / 2, text: displayName, fontSize, fill: '#ffffff', textBaseline: 'middle' });
            container.add(text);
            return { rootContainer: container, renderDefault: false };
          }
          case FieldType.MULTI_SELECT: {
            let vals: string[] = [];
            if (Array.isArray(value)) {
              vals = value.map(v => typeof v === 'object' ? String((v as any).name || (v as any).id || '') : String(v));
            } else if (typeof value === 'string') {
              try { const p = JSON.parse(value); if (Array.isArray(p)) vals = p.map(v => String(v)); } catch {}
              if (vals.length === 0) vals = value.split(', ').filter(Boolean);
            }
            if (vals.length === 0) return { renderDefault: true };
            const options = (field.options?.choices || field.options?.options || []) as Array<{id: string, name: string, color?: string}>;

            const tagHeight = 26;
            const gap = 8;

            const container = createGroup({
              width: cellWidth, height: cellHeight,
              display: 'flex', flexDirection: 'row', flexWrap: 'wrap',
              alignContent: 'center', alignItems: 'center'
            });
            const spacerLeft = createRect({ x: 0, y: 0, width: 8, height: tagHeight, fill: 'transparent' });
            container.add(spacerLeft);

            vals.forEach((v) => {
              const opt = options.find(o => o.id === v || o.name === v);
              const displayName = opt?.name || v;
              const color = opt?.color || '#6B7280';
              const textWidth = measureText(displayName);
              const tagWidth = textWidth + 16;
              const tagGroup = createGroup({ width: tagWidth + gap, height: tagHeight, flexDirection: 'row' as const, alignItems: 'center' as const });
              const bg = createRect({ x: 0, y: 0, width: tagWidth, height: tagHeight, cornerRadius: 12, fill: color });
              tagGroup.add(bg);
              const text = createText({ x: 8, y: tagHeight / 2, text: displayName, fontSize, fill: '#ffffff', textBaseline: 'middle' });
              tagGroup.add(text);
              container.add(tagGroup);
            });
            return { rootContainer: container, renderDefault: false };
          }
          case FieldType.ATTACHMENT: {
            let files: any[] = [];
            if (Array.isArray(value)) {
              files = value;
            } else if (typeof value === 'string') {
              try { const p = JSON.parse(value); if (Array.isArray(p)) files = p; } catch {}
            } else if (value && typeof value === 'object') {
              if ((value as any).id || (value as any).url) files = [value];
            }
            files = files.filter((f: any) => f && (typeof f === 'string' || typeof f === 'object'));
            if (files.length === 0) return { renderDefault: true };

            const isImageFile = (name: string): boolean => {
              const ext = (name || '').split('.').pop()?.toLowerCase() || '';
              return ['jpg', 'jpeg', 'png', 'gif', 'webp', 'bmp', 'svg', 'ico'].includes(ext);
            };

            const isPdfFile = (name: string, type?: string): boolean => {
              if (type && /pdf/i.test(type)) return true;
              const ext = (name || '').split('.').pop()?.toLowerCase() || '';
              return ext === 'pdf';
            };

            const itemSize = 32;
            const gap = 6;
            const maxDisplay = 3;
            const displayFiles = files.slice(0, maxDisplay);
            const overflow = files.length > maxDisplay ? files.length - maxDisplay : 0;

            const container = createGroup({
              width: cellWidth, height: cellHeight,
              display: 'flex', flexDirection: 'row', alignItems: 'center', flexWrap: 'nowrap'
            });

            displayFiles.forEach((file: any) => {
              const fileName = file.name || '';
              // 单元格内优先使用缩略图，避免直接加载原图占用带宽与内存；无缩略图时回退原图
              const thumbCandidate = file.thumbnail || file.thumbnail_url || file.preview || '';
              const thumbUrl = (typeof thumbCandidate === 'string' && thumbCandidate) ? thumbCandidate : (file.url || '');
              const isImage = isImageFile(fileName);

              if (isImage && thumbUrl) {
                const img = createImage({ width: itemSize, height: itemSize, image: thumbUrl, cornerRadius: 4, cursor: 'pointer' });
                img.addEventListener('pointerdown', (e: any) => { e.stopPropagation?.(); });
                img.addEventListener('pointertap', (e: any) => {
                  e.stopPropagation?.();
                  // 收集当前单元格内全部图片（按附件顺序），从被点击图片开始预览；预览使用原图保证清晰度
                  const imageFileObjects = files
                    .filter((f: any) => isImageFile(f.name || '') && (f.thumbnail || f.thumbnail_url || f.url || f.preview));
                  const imageFiles = imageFileObjects.map((f: any) => ({
                    url: f.url || f.preview || f.thumbnail || f.thumbnail_url || '',
                    name: f.name || ''
                  }));
                  const idx = imageFileObjects.indexOf(file);
                  attachmentImagePreviewFiles.value = imageFiles;
                  attachmentImagePreviewIndex.value = idx >= 0 ? idx : 0;
                  attachmentImagePreviewVisible.value = true;
                });
                const itemGroup = createGroup({ width: itemSize + gap, height: itemSize, display: 'flex', alignItems: 'center' });
                itemGroup.add(img);
                container.add(itemGroup);
              } else if (isPdfFile(fileName, file.type)) {
                const fileId = typeof file === 'string' ? file : file.id;
                const pdfItemGroup = createGroup({ width: itemSize + gap, height: itemSize });
                const pdfRect = createRect({ x: 0, y: 0, width: itemSize, height: itemSize, cornerRadius: 4, fill: '#FDECEA', stroke: '#F56C6C', lineWidth: 1, cursor: 'pointer' });
                const pdfTextGroup = createGroup({ x: 0, y: 0, width: itemSize, height: itemSize, display: 'flex', alignItems: 'center', justifyContent: 'center', pickable: false });
                const pdfText = createText({ text: 'PDF', fontSize: 11, fontWeight: 'bold', fill: '#F56C6C', textBaseline: 'middle', textAlign: 'center', pickable: false });
                pdfTextGroup.add(pdfText);
                pdfItemGroup.add(pdfRect);
                pdfItemGroup.add(pdfTextGroup);
                pdfItemGroup.addEventListener('pointerdown', (e: any) => { e.stopPropagation?.(); });
                pdfItemGroup.addEventListener('pointertap', (e: any) => {
                  e.stopPropagation?.();
                  if (fileId) {
                    const href = router.resolve({ name: 'PdfPreview', query: { id: fileId, name: file.originalName || file.name || '' } }).href;
                    window.open(href, '_blank', 'noopener');
                  }
                });
                container.add(pdfItemGroup);
              } else {
                const itemGroup = createGroup({ width: itemSize + gap, height: itemSize, display: 'flex', alignItems: 'center' });
                const pinPath = createPath({
                  path: 'M21.44 11.05l-9.19 9.19a6 6 0 0 1-8.49-8.49l9.19-9.19a4 4 0 0 1 5.66 5.66l-9.2 9.19a2 2 0 0 1-2.83-2.83l8.49-8.48',
                  x: (itemSize - 14) / 2, y: (itemSize - 14) / 2,
                  stroke: '#9CA3AF', lineWidth: 1.5, lineCap: 'round', lineJoin: 'round', fill: 'none'
                });
                itemGroup.add(pinPath);
                container.add(itemGroup);
              }
            });

            if (overflow > 0) {
              const overflowGroup = createGroup({ width: itemSize, height: itemSize, display: 'flex', alignItems: 'center', justifyContent: 'center' });
              const overflowText = createText({ x: itemSize / 2, y: itemSize / 2, text: `+${overflow}`, fontSize: 15, fill: '#6B7280', textBaseline: 'middle', textAlign: 'center' });
              overflowGroup.add(overflowText);
              container.add(overflowGroup);
            }
            return { rootContainer: container, renderDefault: false };
          }
          case FieldType.RATING: {
            const maxRating = Number(field.options?.maxRating) || 5;
            const rating = Math.max(0, Math.min(Number(value) || 0, maxRating));
            const starSize = 16;
            const starSpacing = 4;
            const totalWidth = maxRating * (starSize + starSpacing) - starSpacing;
            const xOffset = Math.max(0, (cellWidth - totalWidth) / 2);
            const yOffset = Math.max(0, (cellHeight - starSize) / 2);

            const container = createGroup({ width: cellWidth, height: cellHeight });
            for (let i = 0; i < maxRating; i++) {
              const cx = xOffset + i * (starSize + starSpacing) + starSize / 2;
              const cy = yOffset + starSize / 2;
              const star = createPath({ path: getStarPath(cx, cy, starSize / 2, 5, 0.5), fill: '#e5e7eb' });
              container.add(star);
            }
            const fullStars = Math.floor(rating);
            for (let i = 0; i < fullStars; i++) {
              const cx = xOffset + i * (starSize + starSpacing) + starSize / 2;
              const cy = yOffset + starSize / 2;
              const star = createPath({ path: getStarPath(cx, cy, starSize / 2, 5, 0.5), fill: '#F59E0B' });
              container.add(star);
            }
            return { rootContainer: container, renderDefault: false };
          }
          case FieldType.MEMBER: {
            let memberData: Array<{id: string, name: string}> = [];
            try {
              const parsed = JSON.parse(String(value));
              if (Array.isArray(parsed) && parsed.length > 0) {
                memberData = parsed.map((m: any) => ({ id: String(m.id || ''), name: String(m.name || m.id || '') }));
              }
            } catch (_) {
              const parts = String(value).split(', ').filter(Boolean);
              memberData = parts.map(p => ({ id: p, name: p }));
            }
            if (memberData.length === 0) {
              // 空值显示占位符 -（与主表一致）
              const emptyLabel = createText({
                x: 8,
                y: cellHeight / 2,
                text: '-',
                fontSize,
                fill: '#999999',
                textBaseline: 'middle'
              });
              const container = createGroup({ width: cellWidth, height: cellHeight });
              container.add(emptyLabel);
              return { rootContainer: container, renderDefault: false };
            }

            const avatarColors = ['#2d7cfc', '#10B981', '#F59E0B', '#EF4444', '#8B5CF6', '#EC4899'];
            const avatarSize = 22;
            const radius = avatarSize / 2;
            const displayMembers = memberData.slice(0, 2);
            const overflow = memberData.length > 2 ? memberData.length - 2 : 0;

            const container = createGroup({ width: cellWidth, height: cellHeight });
            let currentX = 8;
            const yOffset = Math.max(0, (cellHeight - avatarSize) / 2);
            const nameSpacing = 4;
            const memberSpacing = 12;

            displayMembers.forEach((m) => {
              const hash = m.name.split('').reduce((acc, c) => acc + c.charCodeAt(0), 0);
              const avatarColor = avatarColors[Math.abs(hash) % avatarColors.length];
              const initial = m.name.charAt(0).toUpperCase();
              const circle = createCircle({ x: currentX + radius, y: yOffset + radius, radius, fill: avatarColor });
              container.add(circle);
              const initialText = createText({ x: currentX + radius, y: yOffset + radius, text: initial, fontSize: 10, fontWeight: '600', fill: '#ffffff', textBaseline: 'middle', textAlign: 'center' });
              container.add(initialText);
              const nameTextX = currentX + avatarSize + nameSpacing;
              const nameText = createText({ x: nameTextX, y: yOffset + radius, text: m.name, fontSize: 12, fill: '#333333', textBaseline: 'middle' });
              container.add(nameText);
              const nameWidth = measureText(m.name);
              currentX += avatarSize + nameSpacing + nameWidth + memberSpacing;
            });

            if (overflow > 0) {
              const overflowText = `+${overflow}`;
              const overflowPadding = 6;
              const overflowTextWidth = measureText(overflowText);
              const overflowWidth = overflowTextWidth + overflowPadding * 2;
              const overflowHeight = 20;
              const overflowY = Math.max(0, (cellHeight - overflowHeight) / 2);
              const overflowBg = createRect({ x: currentX, y: overflowY, width: overflowWidth, height: overflowHeight, cornerRadius: 4, fill: '#e5e7eb' });
              container.add(overflowBg);
              const overflowLabel = createText({ x: currentX + overflowPadding, y: overflowY + overflowHeight / 2, text: overflowText, fontSize: 11, fill: '#6B7280', textBaseline: 'middle' });
              container.add(overflowLabel);
            }
            return { rootContainer: container, renderDefault: false };
          }
          case FieldType.SIGNATURE: {
            // 签字字段：值为空 → 默认渲染；有附件 ID → 渲染签名图片或 loading
            const sigId = typeof value === 'string' ? value : (value?.id ?? '');
            if (!sigId) return { renderDefault: true };

            const sigContainer = createGroup({
              width: cellWidth,
              height: cellHeight,
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'center',
              // gap 是 vrender flex 运行时支持的属性，类型定义 IGroupGraphicAttribute 暂未包含
            } as any);
            (sigContainer as any).gap = 4;
            (sigContainer as any).pickable = true;

            const cachedUrl = signatureUrlCache.get(sigId);
            const isLoading = signatureLoadingIds.has(sigId);

            if (cachedUrl) {
              // 图片已缓存 → 渲染缩略图
              const itemSize = 32;
              const imgGroup = createGroup({
                width: itemSize,
                height: itemSize,
                display: 'flex',
                alignItems: 'center',
                justifyContent: 'center',
              });
              const img = createImage({
                width: itemSize,
                height: itemSize,
                image: cachedUrl,
                cornerRadius: 4,
                cursor: 'pointer',
              });
              img.addEventListener('pointerdown', (e: any) => { e.stopPropagation?.(); });
              imgGroup.add(img);
              sigContainer.add(imgGroup);
            } else if (isLoading) {
              // 正在加载 → 显示 loading 图标
              const loadingSize = 20;
              const loadingGroup = createGroup({
                width: loadingSize,
                height: loadingSize,
                display: 'flex',
                alignItems: 'center',
                justifyContent: 'center',
              });
              const loadingCircle = createCircle({
                x: loadingSize / 2,
                y: loadingSize / 2,
                radius: loadingSize / 2 - 2,
                stroke: '#909399',
                lineWidth: 2,
                fill: 'none',
              });
              loadingGroup.add(loadingCircle);
              sigContainer.add(loadingGroup);
            } else {
              // 未开始加载 → 触发异步加载 + 显示绿色对勾占位
              loadSignatureUrl(sigId);
              const checkCircleSize = 20;
              const checkCircleGroup = createGroup({
                width: checkCircleSize,
                height: checkCircleSize,
                display: 'flex',
                alignItems: 'center',
                justifyContent: 'center',
              });
              const checkBg = createRect({
                x: 0, y: 0, width: checkCircleSize, height: checkCircleSize,
                cornerRadius: checkCircleSize / 2,
                fill: '#52C41A',
              });
              checkCircleGroup.add(checkBg);
              const checkIcon = createPath({
                path: 'M6 10.5l3.5 3.5L14 7',
                stroke: '#ffffff',
                lineWidth: 2.5,
                lineCap: 'round',
                lineJoin: 'round',
                fill: 'none',
                x: 1, y: 2,
              });
              checkCircleGroup.add(checkIcon);
              sigContainer.add(checkCircleGroup);
            }

            return { rootContainer: sigContainer, renderDefault: false };
          }
        }
        return { renderDefault: true };
      };
    }

    // 为公式/自动编号等字段添加 customRender（复用主表的渲染逻辑）
    const complexRenderTypes = [
      FieldType.FORMULA,
      FieldType.AUTO_NUMBER,
      FieldType.CREATED_BY,
      FieldType.CREATED_TIME,
      FieldType.UPDATED_BY,
      FieldType.UPDATED_TIME,
    ];
    if (complexRenderTypes.includes(field.type as typeof complexRenderTypes[number])) {
      enhancedCol.customRender = (args: any) => {
        if (!args || !args.record) return "";
        const value = args.record[field.id];
        if (value === null || value === undefined) return "";
        return String(value);
      };
    }

    return enhancedCol;
  });
};

/**
 * 子表记录转换器
 * 复用主表 transformRecords 中的字段值转换逻辑，让子表记录值与主表保持一致
 * - 单选：选项 ID -> 选项 name
 * - 多选：ID 数组 -> name 逗号分隔字符串
 * - 成员：解析为 JSON 字符串 [{id, name}]
 * - 附件：统一为数组格式
 */
const transformSubTableRecords = (records: any[], targetFields: any[]): any[] => {
  return records.map((row: any) => {
    const transformed: any = { ...row };
    targetFields.forEach((field: any) => {
      if (!field?.id) return;
      const rawVal = transformed[field.id];
      switch (field.type) {
        case FieldType.SINGLE_SELECT: {
          const opts = (field.options?.choices || field.options?.options || []) as Array<{id: string, name: string, color?: string}>;
          const selId = typeof rawVal === 'object' && rawVal !== null ? String((rawVal as any).id || '') : String(rawVal || '');
          const found = opts.find(o => o.id === selId || o.name === selId);
          transformed[field.id] = found?.name || selId;
          break;
        }
        case FieldType.MULTI_SELECT: {
          let items: any[] = [];
          if (Array.isArray(rawVal)) items = rawVal;
          else if (typeof rawVal === 'string') try { const p = JSON.parse(rawVal); if (Array.isArray(p)) items = p; } catch {}
          if (items.length === 0) { transformed[field.id] = ''; break; }
          const opts = (field.options?.choices || field.options?.options || []) as Array<{id: string, name: string}>;
          transformed[field.id] = items.map(v => {
            const vid = typeof v === 'object' ? String((v as any).id || '') : String(v);
            const vname = typeof v === 'object' ? String((v as any).name || '') : '';
            const of = opts.find(o => o.id === vid || o.name === vid);
            return vname || of?.name || vid;
          }).join(', ');
          break;
        }
        case FieldType.MEMBER: {
          let mems: any[] = [];
          if (Array.isArray(rawVal)) mems = rawVal;
          else if (typeof rawVal === 'string') try { const p = JSON.parse(rawVal); if (Array.isArray(p)) mems = p; } catch {}
          else if (typeof rawVal === 'object' && rawVal !== null) mems = [rawVal];
          const resolvedMembers = mems.map((m) => {
            let id = '';
            let name: string | undefined;
            if (typeof m === 'string') { id = m; }
            else if (typeof m === 'object' && m !== null) {
              id = String(m.user_id || m.id || '');
              name = m.name || undefined;
            } else { id = String(m); }
            if (!name) {
              const cached = userCacheStore.getCachedUser(id);
              name = cached?.name || id;
            }
            return { id, name: name || id };
          });
          transformed[field.id] = JSON.stringify(resolvedMembers);
          break;
        }
        case FieldType.ATTACHMENT: {
          if (!rawVal) { transformed[field.id] = ''; break; }
          if (Array.isArray(rawVal)) { transformed[field.id] = rawVal; break; }
          if (typeof rawVal === 'object' && rawVal !== null) {
            if ((rawVal as any).url) { transformed[field.id] = [rawVal]; break; }
            const arr = Object.values(rawVal);
            if (Array.isArray(arr)) { transformed[field.id] = arr; break; }
          }
          if (typeof rawVal === 'string') {
            try { const p = JSON.parse(rawVal); if (Array.isArray(p)) { transformed[field.id] = p; break; } } catch {}
            transformed[field.id] = rawVal; break;
          }
          transformed[field.id] = rawVal;
          break;
        }
        case FieldType.SIGNATURE: {
          transformed[field.id] = rawVal || '';
          break;
        }
        case FieldType.CREATED_BY:
        case FieldType.CREATED_TIME:
        case FieldType.UPDATED_BY:
        case FieldType.UPDATED_TIME: {
          // 系统字段：子表记录元数据可用时直接读取（与主表一致）
          transformed[field.id] = getSystemFieldDisplayValue(row, field.type, resolveSystemUserName);
          break;
        }
        default:
          // 其他字段保持原值
          break;
      }
    });
    return transformed;
  });
};

// 字段类型到 SVG 图标的映射（用于表头显示，路径数据与 Element Plus 图标保持一致）
function getFieldTypeSvg(type: string, color = '#9CA3AF'): string {
  const pathContent = fieldTypeSvgContentMap[type];
  if (!pathContent) return getFieldTypeSvg('single_line_text', color);
  return `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1024 1024" width="16" height="16" fill="${color}">${pathContent}</svg>`;
}

// 构建 VTable 配置
const buildTableConfig = (): any => {
  const columns = orderedVisibleFields.value.map((field) => {
    const sortInfo = currentSorts.value.find(s => s.fieldId === field.id);
    const cellTypeConfig = getCellTypeConfig(field);
    
    // 为 single_select 字段创建带选项的 SingleSelectEditor（支持选择或清空，选项以彩色标签显示；
    // 字段开启"填写时允许添加选项"时支持即时新增）
    if (field.type === FieldType.SINGLE_SELECT) {
      const options = (field.options?.choices || field.options?.options || []) as Array<{id: string, name: string, color?: string}>;
      cellTypeConfig.editor = new SingleSelectEditor({
        options,
        allowAddOption: isAllowAddOptions(field),
        onAddOption: async (name) => {
          const opt = await ensureSelectOption(field, name);
          if (opt && !options.some(o => o.id === opt.id)) options.push(opt);
          return opt;
        },
      });
    }

    // 为 multi_select 字段创建带选项的 MultiSelectEditor（选项以彩色标签显示；
    // 字段开启"填写时允许添加选项"时支持即时新增）
    if (field.type === FieldType.MULTI_SELECT) {
      const options = (field.options?.choices || field.options?.options || []) as Array<{id: string, name: string, color?: string}>;
      cellTypeConfig.editor = new MultiSelectEditor({
        options,
        allowAddOption: isAllowAddOptions(field),
        onAddOption: async (name) => {
          const opt = await ensureSelectOption(field, name);
          if (opt && !options.some(o => o.id === opt.id)) options.push(opt);
          return opt;
        },
      });
    }

    // 为 LONG_TEXT 分配 TextAreaEditor（浮窗多行编辑器）
    if (field.type === FieldType.LONG_TEXT) {
      cellTypeConfig.editor = new TextAreaEditor();
    }

    // 为 RICH_TEXT 分配 RichTextEditor（浮窗富文本编辑器，集成 @opentiny/fluent-editor）
    if (field.type === FieldType.RICH_TEXT) {
      cellTypeConfig.editor = new RichTextEditor();
    }

    // 为 PROGRESS 分配 InputEditor（整数输入 0-100）
    if (field.type === FieldType.PROGRESS) {
      cellTypeConfig.editor = new InputEditor();
    }

    // 为 RATING 分配 RatingEditor
    if (field.type === FieldType.RATING) {
      cellTypeConfig.editor = new RatingEditor();
    }

    // 为 MEMBER 分配 MemberEditor（带搜索、已选标签、选择即保存）
    if (field.type === FieldType.MEMBER) {
      const allowMultiple = (field.options as any)?.allowMultiple !== false;
      const baseId = tableStore.currentTable?.baseId;
      cellTypeConfig.editor = new MemberEditor({ allowMultiple, baseId });
    }

    // 为 GEOLOCATION 分配 GeoLocationEditor（浮层挂载 GeoField，支持级联/地图选点）
    if (field.type === FieldType.GEOLOCATION) {
      cellTypeConfig.editor = new GeoLocationEditor({ field });
    }

    // 附件类型字段不需要编辑器，由自定义双击浮窗 AttachmentManager 处理
    // 防止 VTable 内置 'input' 编辑器将数组值 toString 为 "[object Object]"
    if (field.type === FieldType.ATTACHMENT) {
      cellTypeConfig.editor = undefined;
    }

    return {
      field: field.id,
      title: field.name,
      description: field.description,
      width: columnWidths.value[field.id] || 150,
      minWidth: 60,
      // 使用自定义排序比较函数：根据字段类型选择数值/文本比较策略，
      // 同时确保 addButton 虚拟行（值以 __add_button_ 前缀标记）始终排到末尾
      sort: createSortComparator(field.type),
      sortState: sortInfo ? (sortInfo.direction === 'asc' ? 'asc' : 'desc') : 'normal',
      headerIcon: [{
        type: 'svg',
        svg: getFieldTypeSvg(field.type),
        positionType: 'inlineFront',
        name: 'field-type-icon',
        width: 16,
        height: 16,
        marginRight: 6,
      }],
      ...cellTypeConfig,
      // 单选/多选/成员字段由 customLayout 接管渲染，不设置 Canvas 层样式
      ...((field.type === FieldType.SINGLE_SELECT || field.type === FieldType.MULTI_SELECT) ? {
        style: {
          padding: [0, 8],
        }
      } : {}),
      // 自动编号字段使用偏灰的蓝色，与邮箱链接颜色类似，便于区分
      ...(field.type === FieldType.AUTO_NUMBER ? {
        style: {
          color: '#409eff',
          fontFamily: '"SF Mono", Monaco, monospace',
          fontWeight: 'bold',
        }
      } : {}),
      // 单元格合并配置：当字段的 options.mergeCell 为 true 时启用
      ...(field.options?.mergeCell ? {
        mergeCell: true
      } : {}),
    };
  });

  // 为需要自定义渲染的复杂类型添加 customRender
  // 注意：customRender 输出 Canvas 文本，不支持 HTML 标签
  const complexTypes = [
    FieldType.FORMULA,
    FieldType.AUTO_NUMBER,
    FieldType.CREATED_BY,
    FieldType.CREATED_TIME,
    FieldType.UPDATED_BY,
    FieldType.UPDATED_TIME,
  ];
  
  columns.forEach((col: any) => {
    const field = orderedVisibleFields.value.find(f => f.id === col.field);
    if (!field || !complexTypes.includes(field.type as typeof complexTypes[number])) return;
    
    col.customRender = (args: any) => {
      if (!args || !args.record) return "";
      const value = args.record[field.id];
      if (value === null || value === undefined) return "";

      let displayValue = "";
      switch (field.type) {
        case FieldType.SINGLE_SELECT: {
          // 支持：string ID | {id, name, color} 对象
          const options = (field.options?.choices || field.options?.options || []) as Array<{id: string, name: string, color?: string}>;
          let selectedId = '';
          let selectedName = '';
          let selectedColor = '#6B7280';
          if (typeof value === 'object' && value !== null) {
            selectedId = String((value as any).id || '');
            selectedName = String((value as any).name || '');
            selectedColor = String((value as any).color || '#6B7280');
          } else {
            selectedId = String(value);
          }
          const selectedOption = options.find(opt => opt.id === selectedId || opt.name === selectedName || opt.name === selectedId);
          const displayText = selectedName || selectedOption?.name || selectedId;
          const color = selectedOption?.color || selectedColor;
          return `<span style="background-color: ${color}; color: white; padding: 2px 8px; border-radius: 12px; font-size: 12px; line-height: 1.5; display: inline-flex; align-items: center; white-space: nowrap;">${displayText}</span>`;
        }
        case FieldType.MULTI_SELECT: {
          // 支持：string[] | {id, name}[] | JSON 字符串
          let items: any[] = [];
          if (Array.isArray(value)) {
            items = value;
          } else if (typeof value === 'string') {
            try { const p = JSON.parse(value); if (Array.isArray(p)) items = p; } catch {}
          }
          if (items.length === 0) return "";
          const multiOptions = (field.options?.choices || field.options?.options || []) as Array<{id: string, name: string, color?: string}>;
          return items.map(v => {
            const itemId = typeof v === 'object' && v !== null ? String((v as any).id || '') : String(v);
            const itemName = typeof v === 'object' && v !== null ? String((v as any).name || '') : '';
            const itemColor = typeof v === 'object' && v !== null ? String((v as any).color || '') : '';
            const opt = multiOptions.find(o => o.id === itemId || o.name === itemName || o.name === itemId);
            const color = opt?.color || itemColor || '#6B7280';
            const label = itemName || opt?.name || itemId;
            return `<span style="background-color: ${color}; color: white; padding: 2px 8px; border-radius: 12px; font-size: 12px; line-height: 1.5; display: inline-flex; align-items: center; white-space: nowrap; margin-right: 4px;">${label}</span>`;
          }).join("");
        }
        case FieldType.MEMBER: {
          // 支持：string[] | {id, name}[] | {id, name} 对象 | JSON 字符串
          let members: any[] = [];
          if (Array.isArray(value)) {
            members = value;
          } else if (typeof value === 'string') {
            try { const p = JSON.parse(value); if (Array.isArray(p)) members = p; } catch {}
          } else if (typeof value === 'object' && value !== null) {
            // 单个成员对象，包装为数组
            members = [value];
          }
          if (members.length === 0) return "";
          const colors = ['#2d7cfc', '#10B981', '#F59E0B', '#EF4444', '#8B5CF6', '#EC4899'];
          const displayMembers = members.slice(0, 2);
          const overflow = members.length > 2 ? members.length - 2 : 0;
          let html = '<div style="display: flex; align-items: center; gap: 4px;">';
          displayMembers.forEach((m: any) => {
            const memberId = typeof m === 'string' ? m : String((m as any).id || m);
            const memberName = typeof m === 'string' ? m : String((m as any).name || m);
            const hash = memberId.split('').reduce((acc: number, c: string) => acc + c.charCodeAt(0), 0);
            const avatarColor = colors[Math.abs(hash) % colors.length];
            const initial = memberName.charAt(0).toUpperCase();
            html += `<span style="width: 20px; height: 20px; border-radius: 50%; background-color: ${avatarColor}; color: white; display: inline-flex; align-items: center; justify-content: center; font-size: 10px; font-weight: 600; flex-shrink: 0;">${initial}</span>`;
          });
          if (overflow > 0) {
            html += `<span style="padding: 0 6px; background-color: #e5e7eb; border-radius: 4px; font-size: 11px; color: #6B7280; line-height: 20px;">+${overflow}</span>`;
          }
          html += '</div>';
          return html;
        }
        case FieldType.FORMULA:
        case FieldType.AUTO_NUMBER:
        case FieldType.CREATED_BY:
        case FieldType.CREATED_TIME:
        case FieldType.UPDATED_BY:
        case FieldType.UPDATED_TIME:
          displayValue = String(value);
          break;
        default:
          displayValue = String(value);
      }

      return displayValue;
    };
  });

  // 为需要 VRender 自定义布局的字段类型添加 customLayout
  // 返回 VRender Group 节点，支持 flex 布局和自动换行
  // 参考: https://visactor.io/vtable/demo/custom-render/cell-custom-reactive-layout
  const layoutTypes = [
    FieldType.SINGLE_SELECT,
    FieldType.MULTI_SELECT,
    FieldType.MEMBER,
    FieldType.RATING,
    FieldType.ATTACHMENT,
    FieldType.SIGNATURE,
  ];
  columns.forEach((col: any) => {
    const field = orderedVisibleFields.value.find(f => f.id === col.field);
    if (!field || !layoutTypes.includes(field.type as typeof layoutTypes[number])) return;

    col.customLayout = (args: any) => {
      const { table, row, col: colIdx, rect } = args;
      if (!table) return { renderDefault: true };

      const value = table.getCellValue(colIdx, row);
      // 仅对 null/undefined 回退到默认渲染，数值 0 应正常显示灰星星
      if (value === null || value === undefined) return { renderDefault: true };

      const cellHeight = rect?.height || table.getCellRect(colIdx, row).height || 40;
      const cellWidth = rect?.width || table.getCellRect(colIdx, row).width || 150;
      const fontFamily = 'system-ui, -apple-system, sans-serif';
      const fontSize = 12;

      // 测量文本宽度
      const measureText = (text: string): number => {
        try {
          if (table && typeof table.measureText === 'function') {
            const result = table.measureText(text, { fontSize, fontFamily });
            if (result && typeof result.width === 'number') return result.width;
          }
        } catch (_) { /* ignore */ }
        return text.length * 7;
      };

      switch (field.type) {
        case FieldType.SINGLE_SELECT: {
          const val = String(value);
          const options = (field.options?.choices || field.options?.options || []) as Array<{id: string, name: string, color?: string}>;
          const found = options.find(o => o.id === val || o.name === val);
          const displayName = found?.name || val;
          const color = found?.color;

          const tagHeight = 26;
          const textWidth = measureText(displayName);
          const tagWidth = Math.min(textWidth + 16, cellWidth);
          const xOffset = Math.max(0, (cellWidth - tagWidth) / 2);
          const yOffset = Math.max(0, (cellHeight - tagHeight) / 2);

          const container = createGroup({
            width: cellWidth,
            height: cellHeight
          });

          const bg = createRect({
            x: xOffset,
            y: yOffset,
            width: tagWidth,
            height: tagHeight,
            cornerRadius: 12,
            fill: color
          });
          container.add(bg);

          const text = createText({
            x: xOffset + 8,
            y: yOffset + tagHeight / 2,
            text: displayName,
            fontSize,
            fill: '#ffffff',
            textBaseline: 'middle'
          });
          container.add(text);

          return { rootContainer: container, renderDefault: false };
        }
        case FieldType.MULTI_SELECT: {
          // 兼容：string[] | JSON 数组字符串 | 旧版逗号分隔字符串
          let vals: string[] = [];
          if (Array.isArray(value)) {
            vals = value.map(v => typeof v === 'object' ? String((v as any).name || (v as any).id || '') : String(v));
          } else if (typeof value === 'string') {
            try { const p = JSON.parse(value); if (Array.isArray(p)) vals = p.map(v => String(v)); } catch {}
            if (vals.length === 0) vals = value.split(', ').filter(Boolean);
          }
          if (vals.length === 0) return { renderDefault: true };
          const options = (field.options?.choices || field.options?.options || []) as Array<{id: string, name: string, color?: string}>;

          const tagHeight = 26;
          const gap = 8;

          // 使用 flex 布局容器实现自动换行
          const container = createGroup({
            width: cellWidth,
            height: cellHeight,
            display: 'flex',
            flexDirection: 'row',
            flexWrap: 'wrap',
            alignContent: 'center',
            alignItems: 'center'
          });

          // 左留白 8px（flex 布局不支持 padding，用占位元素实现）
          const spacerLeft = createRect({
            x: 0,
            y: 0,
            width: 8,
            height: tagHeight,
            fill: 'transparent'
          });
          container.add(spacerLeft);

          vals.forEach((v) => {
            const opt = options.find(o => o.id === v || o.name === v);
            const displayName = opt?.name || v;
            const color = opt?.color || '#6B7280';
            const textWidth = measureText(displayName);
            const tagWidth = textWidth + 16;

            // 每个标签用一个子 Group 包裹（flex 布局下自动排列）
            const tagGroup = createGroup({
              width: tagWidth + gap,
              height: tagHeight,
              flexDirection: 'row' as const,
              alignItems: 'center' as const
            });

            const bg = createRect({
              x: 0,
              y: 0,
              width: tagWidth,
              height: tagHeight,
              cornerRadius: 12,
              fill: color
            });
            tagGroup.add(bg);

            const text = createText({
              x: 8,
              y: tagHeight / 2,
              text: displayName,
              fontSize,
              fill: '#ffffff',
              textBaseline: 'middle'
            });
            tagGroup.add(text);

            container.add(tagGroup);
          });

          return { rootContainer: container, renderDefault: false };
        }
        case FieldType.MEMBER: {
          // 解析结构化成员数据 [{"id":"...","name":"..."}]
          let memberData: Array<{id: string, name: string}> = [];
          try {
            const parsed = JSON.parse(String(value));
            if (Array.isArray(parsed) && parsed.length > 0) {
              memberData = parsed.map((m: any) => ({
                id: String(m.id || ''),
                name: String(m.name || m.id || '')
              }));
            }
          } catch (_) {
            // 降级：尝试逗号分隔的回退解析
            const parts = String(value).split(', ').filter(Boolean);
            memberData = parts.map(p => ({ id: p, name: p }));
          }
          if (memberData.length === 0) {
            // 空值显示占位符 -
            const emptyLabel = createText({
              x: 8,
              y: cellHeight / 2,
              text: '-',
              fontSize: 12,
              fill: '#999999',
              textBaseline: 'middle'
            });
            const container = createGroup({ width: cellWidth, height: cellHeight });
            container.add(emptyLabel);
            return { rootContainer: container, renderDefault: false };
          }

          const avatarColors = ['#2d7cfc', '#10B981', '#F59E0B', '#EF4444', '#8B5CF6', '#EC4899'];
          const avatarSize = 22;
          const radius = avatarSize / 2;
          const displayMembers = memberData.slice(0, 2);
          const overflow = memberData.length > 2 ? memberData.length - 2 : 0;

          const container = createGroup({
            width: cellWidth,
            height: cellHeight
          });

          let currentX = 8;
          const yOffset = Math.max(0, (cellHeight - avatarSize) / 2);
          const nameSpacing = 4; // 头像与名称间距
          const memberSpacing = 12; // 成员间间距

          displayMembers.forEach((m) => {
            const hash = m.name.split('').reduce((acc, c) => acc + c.charCodeAt(0), 0);
            const avatarColor = avatarColors[Math.abs(hash) % avatarColors.length];
            const initial = m.name.charAt(0).toUpperCase();

            // 圆形头像
            const circle = createCircle({
              x: currentX + radius,
              y: yOffset + radius,
              radius,
              fill: avatarColor
            });
            container.add(circle);

            // 首字母
            const initialText = createText({
              x: currentX + radius,
              y: yOffset + radius,
              text: initial,
              fontSize: 10,
              fontWeight: '600',
              fill: '#ffffff',
              textBaseline: 'middle',
              textAlign: 'center'
            });
            container.add(initialText);

            // 完整名称
            const nameTextX = currentX + avatarSize + nameSpacing;
            const nameText = createText({
              x: nameTextX,
              y: yOffset + radius,
              text: m.name,
              fontSize: 12,
              fill: '#333333',
              textBaseline: 'middle'
            });
            container.add(nameText);

            // 计算当前成员的宽度（头像+间距+名称宽度+成员间距）
            const nameWidth = measureText(m.name);
            currentX += avatarSize + nameSpacing + nameWidth + memberSpacing;
          });

          if (overflow > 0) {
            const overflowText = `+${overflow}`;
            const overflowPadding = 6;
            const overflowTextWidth = measureText(overflowText);
            const overflowWidth = overflowTextWidth + overflowPadding * 2;
            const overflowHeight = 20;
            const overflowY = Math.max(0, (cellHeight - overflowHeight) / 2);

            const overflowBg = createRect({
              x: currentX,
              y: overflowY,
              width: overflowWidth,
              height: overflowHeight,
              cornerRadius: 4,
              fill: '#e5e7eb'
            });
            container.add(overflowBg);

            const overflowLabel = createText({
              x: currentX + overflowPadding,
              y: overflowY + overflowHeight / 2,
              text: overflowText,
              fontSize: 11,
              fill: '#6B7280',
              textBaseline: 'middle'
            });
            container.add(overflowLabel);
          }

          return { rootContainer: container, renderDefault: false };
        }
        case FieldType.RATING: {
          const maxRating = Number(field.options?.maxRating) || 5;
          const rating = Math.max(0, Math.min(Number(value) || 0, maxRating));
          const starSize = 16;
          const starSpacing = 4;
          const totalWidth = maxRating * (starSize + starSpacing) - starSpacing;
          const xOffset = Math.max(0, (cellWidth - totalWidth) / 2);
          const yOffset = Math.max(0, (cellHeight - starSize) / 2);

          const container = createGroup({
            width: cellWidth,
            height: cellHeight
          });

          // 绘制灰色背景星星
          for (let i = 0; i < maxRating; i++) {
            const cx = xOffset + i * (starSize + starSpacing) + starSize / 2;
            const cy = yOffset + starSize / 2;
            const star = createPath({
              path: getStarPath(cx, cy, starSize / 2, 5, 0.5),
              fill: '#e5e7eb'
            });
            container.add(star);
          }

          // 绘制黄色前景星星（整星）
          const fullStars = Math.floor(rating);
          for (let i = 0; i < fullStars; i++) {
            const cx = xOffset + i * (starSize + starSpacing) + starSize / 2;
            const cy = yOffset + starSize / 2;
            const star = createPath({
              path: getStarPath(cx, cy, starSize / 2, 5, 0.5),
              fill: '#F59E0B'
            });
            container.add(star);
          }

          // 绘制半星（通过 Group clip 裁剪左侧一半）
          const halfStar = rating - fullStars;
          if (halfStar >= 0.5) {
            const cx = xOffset + fullStars * (starSize + starSpacing) + starSize / 2;
            const cy = yOffset + starSize / 2;
            const star = createPath({
              path: getStarPath(cx, cy, starSize / 2, 5, 0.5),
              fill: '#F59E0B'
            });
            const halfGroup = createGroup({
              x: xOffset + fullStars * (starSize + starSpacing),
              y: yOffset,
              width: starSize / 2,
              height: starSize,
              clip: true
            });
            halfGroup.add(star);
            container.add(halfGroup);
          }

          return { rootContainer: container, renderDefault: false };
        }
        case FieldType.ATTACHMENT: {
          // 解析附件数据，数据格式: [{id, url, name, type?}]
          let files: any[] = [];
          if (Array.isArray(value)) {
            files = value;
          } else if (typeof value === 'string') {
            try { const p = JSON.parse(value); if (Array.isArray(p)) files = p; } catch {}
          } else if (value && typeof value === 'object') {
            // 单个文件对象
            if ((value as any).id || (value as any).url) {
              files = [value];
            }
          }
          // 过滤掉无效条目，始终渲染空容器而非 renderDefault（避免数组被 toString 渲染为 "[object Object]"）
          files = files.filter((f: any) => f && (typeof f === 'string' || typeof f === 'object'));

          // 判断文件名是否为图片
          const isImageFile = (name: string): boolean => {
            const ext = (name || '').split('.').pop()?.toLowerCase() || '';
            return ['jpg', 'jpeg', 'png', 'gif', 'webp', 'bmp', 'svg', 'ico'].includes(ext);
          };

          const isPdfFile = (name: string, type?: string): boolean => {
            if (type && /pdf/i.test(type)) return true;
            const ext = (name || '').split('.').pop()?.toLowerCase() || '';
            return ext === 'pdf';
          };

          const itemSize = 32;
          const gap = 6;
          const maxDisplay = 3;
          const displayFiles = files.slice(0, maxDisplay);
          const overflow = files.length > maxDisplay ? files.length - maxDisplay : 0;

          const container = createGroup({
            width: cellWidth,
            height: cellHeight,
            display: 'flex',
            flexDirection: 'row',
            alignItems: 'center',
            flexWrap: 'nowrap'
          });

          displayFiles.forEach((file: any) => {
            const fileName = file.name || '';
            // 单元格内优先使用缩略图，避免直接加载原图占用带宽与内存；无缩略图时回退原图
            const thumbCandidate = file.thumbnail || file.thumbnail_url || file.preview || '';
            const thumbUrl = (typeof thumbCandidate === 'string' && thumbCandidate) ? thumbCandidate : (file.url || '');
            const isImage = isImageFile(fileName);

            if (isImage && thumbUrl) {
              // 图片缩略图
              const img = createImage({
                width: itemSize,
                height: itemSize,
                image: thumbUrl,
                cornerRadius: 4,
                cursor: 'pointer',
              });
              // 单击缩略图直接预览完整图片，阻止事件冒泡到单元格
              img.addEventListener('pointerdown', (e: any) => {
                e.stopPropagation?.();
              });
              img.addEventListener('pointertap', (e: any) => {
                e.stopPropagation?.();
                // 收集当前单元格内全部图片（按附件顺序），从被点击图片开始预览；预览使用原图保证清晰度
                const imageFileObjects = files
                  .filter((f: any) => isImageFile(f.name || '') && (f.thumbnail || f.thumbnail_url || f.url || f.preview));
                const imageFiles = imageFileObjects.map((f: any) => ({
                  url: f.url || f.preview || f.thumbnail || f.thumbnail_url || '',
                  name: f.name || ''
                }));
                const idx = imageFileObjects.indexOf(file);
                attachmentImagePreviewFiles.value = imageFiles;
                attachmentImagePreviewIndex.value = idx >= 0 ? idx : 0;
                attachmentImagePreviewVisible.value = true;
              });
              const itemGroup = createGroup({
                width: itemSize + gap,
                height: itemSize,
                display: 'flex',
                alignItems: 'center'
              });
              itemGroup.add(img);
              container.add(itemGroup);
            } else if (isPdfFile(fileName, file.type)) {
              const fileId = typeof file === 'string' ? file : file.id;
              const pdfItemGroup = createGroup({ width: itemSize + gap, height: itemSize });
              const pdfRect = createRect({ x: 0, y: 0, width: itemSize, height: itemSize, cornerRadius: 4, fill: '#FDECEA', stroke: '#F56C6C', lineWidth: 1, cursor: 'pointer' });
              const pdfTextGroup = createGroup({ x: 0, y: 0, width: itemSize, height: itemSize, display: 'flex', alignItems: 'center', justifyContent: 'center', pickable: false });
              const pdfText = createText({ text: 'PDF', fontSize: 11, fontWeight: 'bold', fill: '#F56C6C', textBaseline: 'middle', textAlign: 'center', pickable: false });
              pdfTextGroup.add(pdfText);
              pdfItemGroup.add(pdfRect);
              pdfItemGroup.add(pdfTextGroup);
              pdfItemGroup.addEventListener('pointerdown', (e: any) => { e.stopPropagation?.(); });
              pdfItemGroup.addEventListener('pointertap', (e: any) => {
                e.stopPropagation?.();
                if (fileId) {
                  const href = router.resolve({ name: 'PdfPreview', query: { id: fileId, name: file.originalName || file.name || '' } }).href;
                  window.open(href, '_blank', 'noopener');
                }
              });
              container.add(pdfItemGroup);
            } else {
            // 文件类型图标 - 仅显示回形针 SVG 图标
              const itemGroup = createGroup({
                width: itemSize + gap,
                height: itemSize,
                display: 'flex',
                alignItems: 'center'
              });

              // 回形针图标
              const pinPath = createPath({
                path: 'M21.44 11.05l-9.19 9.19a6 6 0 0 1-8.49-8.49l9.19-9.19a4 4 0 0 1 5.66 5.66l-9.2 9.19a2 2 0 0 1-2.83-2.83l8.49-8.48',
                x: (itemSize - 14) / 2,
                y: (itemSize - 14) / 2,
                stroke: '#9CA3AF',
                lineWidth: 1.5,
                lineCap: 'round',
                lineJoin: 'round',
                fill: 'none'
              });
              itemGroup.add(pinPath);
              container.add(itemGroup);
            }
          });

          if (overflow > 0) {
            const overflowGroup = createGroup({
              width: itemSize,
              height: itemSize,
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'center'
            });
            const overflowText = createText({
              x: itemSize / 2,
              y: itemSize / 2,
              text: `+${overflow}`,
              fontSize: 15,
              fill: '#6B7280',
              textBaseline: 'middle',
              textAlign: 'center'
            });
            overflowGroup.add(overflowText);
            container.add(overflowGroup);
          }

          return { rootContainer: container, renderDefault: false };
        }
        case FieldType.SIGNATURE: {
          // 签字字段：值为空 → 默认渲染；有附件 ID → 渲染签名图片或 loading
          const sigId = typeof value === 'string' ? value : (value?.id ?? '');
          if (!sigId) return { renderDefault: true };

          const sigContainer = createGroup({
            width: cellWidth,
            height: cellHeight,
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'center',
            // gap 是 vrender flex 运行时支持的属性，类型定义 IGroupGraphicAttribute 暂未包含
          } as any);
          (sigContainer as any).gap = 4;
          (sigContainer as any).pickable = true;

          const cachedUrl = signatureUrlCache.get(sigId);
          const isLoading = signatureLoadingIds.has(sigId);

          if (cachedUrl) {
            const itemSize = 32;
            const imgGroup = createGroup({
              width: itemSize,
              height: itemSize,
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'center',
            });
            const img = createImage({
              width: itemSize,
              height: itemSize,
              image: cachedUrl,
              cornerRadius: 4,
              cursor: 'pointer',
            });
            img.addEventListener('pointerdown', (e: any) => { e.stopPropagation?.(); });
            imgGroup.add(img);
            sigContainer.add(imgGroup);
          } else if (isLoading) {
            const loadingSize = 20;
            const loadingGroup = createGroup({
              width: loadingSize,
              height: loadingSize,
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'center',
            });
            const loadingCircle = createCircle({
              x: loadingSize / 2,
              y: loadingSize / 2,
              radius: loadingSize / 2 - 2,
              stroke: '#909399',
              lineWidth: 2,
              fill: 'none',
            });
            loadingGroup.add(loadingCircle);
            sigContainer.add(loadingGroup);
          } else {
            loadSignatureUrl(sigId);
            const checkCircleSize = 20;
            const checkCircleGroup = createGroup({
              width: checkCircleSize,
              height: checkCircleSize,
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'center',
            });
            const checkBg = createRect({
              x: 0, y: 0, width: checkCircleSize, height: checkCircleSize,
              cornerRadius: checkCircleSize / 2,
              fill: '#52C41A',
            });
            checkCircleGroup.add(checkBg);
            const checkIcon = createPath({
              path: 'M6 10.5l3.5 3.5L14 7',
              stroke: '#ffffff',
              lineWidth: 2.5,
              lineCap: 'round',
              lineJoin: 'round',
              fill: 'none',
              x: 1, y: 2,
            });
            checkCircleGroup.add(checkIcon);
            sigContainer.add(checkCircleGroup);
          }

          return { rootContainer: sigContainer, renderDefault: false };
        }
      }

      return { renderDefault: true };
    };
  });

  // 树形视图：启用 VTable 原生树形渲染，第一列自动显示展开/折叠图标和层级缩进
  if (isTreeView.value && columns.length > 0) {
    (columns[0] as any).tree = true;
  }

  // 分组与树形互斥：树形视图下忽略分组配置（工具栏已置灰分组入口）
  const isGrouped = !isTreeView.value && !!props.groupBy && props.groupBy.length > 0;
  const useDataSourceMode = !isGrouped && !isTreeView.value; // F5：非分组非树形走懒加载 dataSource

  let tableRecords: any[];

  if (useDataSourceMode) {
    // ============ F5 懒加载模式：不在 updateTable() 入口做 O(N) transform ============
    // transformRecords 改为按需 batch 触发 — VTable 只对可见 ~30 行调用 get(index)，
    // 只 transform 那一个 batch（~200 行）。内存 = batchSize × maxCachedBatches 常量。
    clearTransformCache(); // schema 变化时清 cache 强制重算

    // 预先构造 addButton 虚拟行（不在 source 里，作为独立 DataSourceRecord）
    let addButtonRow: any = null;
    const hasAddButton = !props.readonly;
    if (hasAddButton) {
      addButtonRow = Object.create(null);
      addButtonRow._recordId = '__add_button__';
      addButtonRow._originalRecord = null;
      addButtonRow._rowType = 'addButton';
      // 不使用 field.id 作为 key！
      // 根因：当 addButtonRow 使用与 RecordEntity.values 相同的 field.id key 时，
      // VTable 内部 dataSource 处理会意外把 addButtonRow 的 uniqueMarker 值
      // 写入 RecordEntity.values（Vue 深度响应式 Proxy + VTable 内部属性合并），
      // 导致"新增行里显示 __add_button_xxx__"的污染。
      // 使用占位 key 完全隔离 addButtonRow 和 RecordEntity 的 key 集。
      const uniqueMarker = `__add_button_${Date.now()}__`;
      orderedVisibleFields.value.forEach((_, i) => {
        addButtonRow[`_add_btn_f_${i}`] = uniqueMarker;
      });
    }

    // totalCount = 实际 records + 可选 addButton
    const totalCount = sortedRecords.value.length + (hasAddButton ? 1 : 0);

    // 创建或复用 SmartTableDataSource
    if (!smartDataSource || smartDataSource.totalCount !== totalCount) {
      smartDataSource = new SmartTableDataSource({
        totalCount,
        batchSize: 200,
        maxCachedBatches: 8,  // F5：8 批 × 200 = 1600 行缓存上限；LRU 真驱逐
      });
    } else {
      smartDataSource.clearCache();
    }

    // F5：配置懒加载源 — 不再全量 updateMemoryCache(tableRecords, 0)！
    smartDataSource.configureLazySource({
      getSource: () => sortedRecords.value,
      transformBatch: (rawBatch: RecordEntity[]) => transformRecords(rawBatch),
      addButtonRow: addButtonRow,
    }, totalCount);

    // F7-2：懒加载模式下，每个新 batch 加载完后渐进加载 LINK 显示数据
    // loadLinkDisplayData 内部会用 getCachedRecordIds() 筛选只扫缓存的 records
    // 必须 await 否则 renderWithRecreateCells 在 LINK 数据到来之前就执行 —— LINK 单元格会闪一下 raw ID
    smartDataSource.onBatchLoaded(async () => {
      await loadLinkDisplayData();
      try { (tableInstance as any)?.renderWithRecreateCells(); } catch {}
    });

    tableRecords = []; // dataSource 模式下不使用 tableRecords，占位
  } else {
    // ============ records 模式（分组 / 树形）：必须全量 transform ============
    // 分组需要遍历全部记录做 groupBy，树形需要全量 records 构建层级 — 无法懒加载
    clearTransformCache();
    tableRecords = isTreeView.value ? treeDisplayRecords.value : transformRecords(sortedRecords.value);

    // 分组末尾添加按钮行
    if (isGrouped && !props.readonly && tableRecords.length > 0) {
      tableRecords = buildGroupedRecords(tableRecords);
    }
  }

  // 冻结列数（独立于 dataSource/records 模式，始终需要）
  let frozenColCount = 1;
  if (frozenFields.value.length > 0) {
    const frozenFieldIds = new Set(frozenFields.value.map(f => f.id));
    let rightmostFrozenIndex = -1;
    visibleFields.value.forEach((field, index) => {
      if (frozenFieldIds.has(field.id)) {
        rightmostFrozenIndex = Math.max(rightmostFrozenIndex, index);
      }
    });
    if (rightmostFrozenIndex >= 0) {
      frozenColCount = 1 + rightmostFrozenIndex + 1;
    }
  }
  const allowFrozenColCount = visibleFields.value.length + 1;

  const config = {
    columns,
    ...(isTreeView.value
      ? { records: tableRecords }
      : (isGrouped
        ? { records: tableRecords }
        : { dataSource: smartDataSource!.dataSource })),
    // 主从表插件配置（树形视图 / 分组视图下不启用主从表）
    // 分组模式下若注册 MasterDetailPlugin，VTable 的 _setRecords 会检测到该插件，
    // 将 rowHierarchyType 强制置为 "grid"，导致分组树（vtableMerge）无法展平，
    // 分组内数据行会全部不可见（这是关联字段表格分组后看不到数据的根因）。
    // 与树形视图一致，分组模式下不启用主从表子表能力，保证分组数据正常显示。
    ...(!isTreeView.value && !isGrouped && hasLinkFields.value && masterDetailPlugin.value ? {
      plugins: [masterDetailPlugin.value],
      hierarchyExpandLevel: 1, // 默认折叠
    } : {}),
    // 树形视图配置
    ...(isTreeView.value ? {
      hierarchyExpandLevel: -1, // 展开所有层级
      enableTreeStickCell: true,
    } : {}),
    frozenColCount,
    showFrozenIcon: true,
    allowFrozenColCount,
    widthMode: 'standard',
    heightMode: 'standard',
    autoFillWidth: false,
    autoFillHeight: false,
    defaultRowHeight: 36,
    autoRowHeight: false,
    tooltip: {
      isShowOverflowTextTooltip: true
    },
    rowSeriesNumber: {
      title: '#',
      width: 'auto',
      cellType: 'checkbox',
      headerType: 'checkbox',
      // VTable 官方 rowSeriesNumber.format 签名：format(col, row, table, value)
      // - 分组视图下 VTable 在 getCellValue 中调用 getGroupSeriesNumber 计算 value
      //   （返回组内从 0 开始的序号），并作为第 4 个参数传入
      // - 非分组视图下 value = row - columnHeaderLevelCount + 1（从 1 开始）
      // 分组视图下 +1 使每个分组独立从 1 开始编号；VTable 已自行处理
      // vtableMerge 组标题 / 聚合行（这些行 getCellValue 不会调用 format）。
      format: (_col: number, row: number, table: any, value?: number) => {
        if (typeof value !== 'number') {
          return row;
        }
        // 新增行虚拟行（分组视图下每组末尾各一个、非分组视图下表格末尾一个）显示 '+'
        try {
          const record = table.getCellOriginRecord(_col, row);
          if (record && record._rowType === 'addButton') {
            return '+';
          }
        } catch (_e) {
          // 记录未就绪时按常规序号处理
        }
        if (!table.internalProps.groupBy) {
          return value;
        }
        return value;
      },
      // 禁用所有分组「+ 添加记录」虚拟行的复选框（分组下每组末尾各有一个）
      disable: (args: any) => {
        const { col, row, table } = args;
        try {
          const record = table.getCellOriginRecord(col, row);
          return !!(record && record._rowType === 'addButton');
        } catch (_e) {
          // 记录未就绪时回退到原逻辑（仅最末行禁用）
          return row === table.dataSource._sourceLength;
        }
      },
      // 不显示行序号列（最左侧 # 列）上的拖拽排序手柄按钮
      dragOrder: false,
    },
    allowCopy: true,
    editCellTrigger: 'click',
    keyboardOptions: {
      copySelected: true,
      pasteValueToCell: true,
      editCellOnEnter: true,
      moveFocusCellOnTab: true,
      moveEditCellOnArrowKeys: true,
      moveFocusCellOnEnter: true,
    },
    select: {
      mode: 'multiple',
      enable: true,
      highlightMode: 'row',
    },
    resize: {
      columnResizeMode: 'all',
    },
    containerFit: {
      width: true,
      height: true
    },
    // 分组配置：当设置分组条件时，使用 VTable 原生分组展示
    ...(isGrouped ? {
      groupConfig: {
        groupBy: props.groupBy,
        enableTreeStickCell: true,
        titleCheckbox: false,
        titleFieldFormat: (record: any) => {
          // 关联字段分组：组名为归一化 ID 串，映射为关联记录名称显示
          let groupName = mapLinkGroupNames(record?.vtableMergeName || '');
          const children = record?.vtableChildren || record?.children || [];
          const realCount = children.filter((c: any) => c._rowType !== 'addButton').length;
          return t('view.groupRecordCount', { name: groupName, count: realCount });
        },
      },
      enableCheckboxCascade: true,
    } : {}),
    theme: themes.DEFAULT.extends({
      scrollStyle: {
        barToSide: true,
        visible: 'always'
      },
      headerStyle: {
        color: '#646A73',
        fontSize: 13,
      },
      bodyStyle: {
        color: '#374151'
      },
      ...(isGrouped ? {
        groupTitleStyle: {
          fontWeight: 'bold',
          fontSize: 13,
          color: '#1f2937',
          textAlign: 'left',
          bgColor: (args: any) => {
            const { col, row, table } = args;
            if (!table) return '#f3f4f6';
            const level = table.getGroupTitleLevel(col, row);
            const colors = ['#eef2ff', '#f5f3ff', '#fefce8'];
            return level !== undefined ? colors[level % colors.length] : '#f3f4f6';
          },
        }
      } : {}),
    }),
  };

  // 为所有数据列添加 addButton 行处理：覆盖单元格内容，隐藏分组字段值
  // customMergeCell 与 groupBy 不兼容，故使用每列 customLayout 方式
  if (isGrouped) {
    columns.forEach((col: any) => {
      const origCustomLayout = col.customLayout;
      col.customLayout = (args: any) => {
        const { table, row, col: colIdx, rect } = args;
        if (!table) return { renderDefault: true };
        const record = table.getCellOriginRecord(colIdx, row);
        if (record && record._rowType === 'addButton') {
          const cellHeight = rect?.height || table.getCellRect(colIdx, row).height || 36;
          const cellWidth = rect?.width || table.getCellRect(colIdx, row).width || 150;
          const container = createGroup({ width: cellWidth, height: cellHeight });
          const bg = createRect({ x: 0, y: 0, width: cellWidth, height: cellHeight, fill: '#f9fafb' });
          container.add(bg);
          const topBorder = createRect({ x: 0, y: 0, width: cellWidth, height: 1, fill: '#e5e7eb' });
          container.add(topBorder);
          if (row < 0 || !table) return undefined;
          // 在第一个数据列（colIdx 2，col 0=行号，col 1=复选框）居中渲染文字
          if (colIdx % 2 === 1) {
            const text = createText({
              x: cellWidth / 2,
              y: cellHeight / 2,
              text: `+ ${t("view.addRecord")}`,
              fontSize: 13,
              fill: '#c0c0c0',
              textBaseline: 'middle',
              textAlign: 'center',
            });
            container.add(text);
          }
          return { rootContainer: container, renderDefault: false };
        }
        if (origCustomLayout) return origCustomLayout(args);
        return { renderDefault: true };
      };
    });
  }

  // 非分组模式下为所有数据列添加 addButton 行处理
  if ((!props.groupBy || props.groupBy.length === 0) && !props.readonly) {
    columns.forEach((col: any) => {
      const origCustomLayout = col.customLayout;
      col.customLayout = (args: any) => {
        const { table, row, col: colIdx, rect } = args;
        if (!table) return { renderDefault: true };
        const record = table.getCellOriginRecord(colIdx, row);
        if (record && record._rowType === 'addButton') {
          const cellHeight = rect?.height || table.getCellRect(colIdx, row).height || 36;
          const cellWidth = rect?.width || table.getCellRect(colIdx, row).width || 150;
          const container = createGroup({ width: cellWidth, height: cellHeight });
          const bg = createRect({ x: 0, y: 0, width: cellWidth, height: cellHeight, fill: '#f9fafb' });
          container.add(bg);
          const topBorder = createRect({ x: 0, y: 0, width: cellWidth, height: 1, fill: '#e5e7eb' });
          container.add(topBorder);
          // col 0=rowSeriesNumber，col 1=第一数据列
          if (colIdx % 2 === 1) {
            const text = createText({
              x: cellWidth / 2,
              y: cellHeight / 2,
              text: `+ ${t("view.addRecord")}`,
              fontSize: 13,
              fill: '#c0c0c0',
              textBaseline: 'middle',
              textAlign: 'center',
            });
            container.add(text);
          }
          return { rootContainer: container, renderDefault: false };
        }
        if (origCustomLayout) return origCustomLayout(args);
        return { renderDefault: true };
      };
    });
  }

  return config;
};

// 处理悬浮操作图标点击 - 打开记录详情
const handleActionIconClick = () => {
  const cellRecord = selectedCell.value?.record;
  if (cellRecord && cellRecord._originalRecord) {
    // 区分主表与子表记录：
    // 子表行由 useMasterDetail 构建时带 _isSubTableRecord 显式标记。
    // 不再通过 created_at/updated_at 字段嗅探判断——实时广播新增的主表记录
    // 在未转换前同样携带 snake_case 字段，嗅探会误判为子表记录，
    // 导致打开错误抽屉并把数据保存到错误表的字段
    if ((cellRecord as any)._isSubTableRecord) {
      // 子表记录：使用子表字段和目标表 ID
      handleSubTableExpandRecord(cellRecord);
    } else {
      // 主表记录
      handleExpandRecord(cellRecord._originalRecord as RecordEntity);
    }
  }
  actionIconVisible.value = false;
  selectedCell.value = null;
};

// 初始化表格
const initTable = () => {
  if (!tableContainerRef.value) return;

  // 检测 LINK 字段并创建主从表插件（树形视图下禁用主从表）
  detectLinkFields(fields.value);
  if (hasLinkFields.value && !isTreeView.value) {
    // 注入子表列增强器和记录转换器：让子表字段渲染样式和数据转换与主表保持一致
    setColumnEnhancer(enhanceSubTableColumns);
    setRecordTransformer(transformSubTableRecords);
    // 使用与主表一致的定制主题（包含 headerStyle/bodyStyle/scrollStyle 等）
    const subTableTheme = themes.DEFAULT.extends({
      scrollStyle: { barToSide: true, visible: 'always' },
      headerStyle: { color: '#646A73', fontSize: 13 },
      bodyStyle: { color: '#374151' },
    });
    createPluginInstance(subTableTheme);
  }

  // 树形视图：异步加载树形记录后重建表格
  if (isTreeView.value) {
    loadTreeRecords();
  }

  const config = buildTableConfig();
  tableInstance = new ListTable(tableContainerRef.value, config);

  bindTableEvents();

  // 应用缓存的列宽
  applyColumnWidths();
};

// 绑定表格事件
const bindTableEvents = () => {
  if (!tableInstance) return;

  const tableInstanceAny = tableInstance as any;

  // 表格初始化完成后应用缓存列宽（确保渲染完成后再设置）
  tableInstanceAny.on('initialized', () => {
    console.log('[VTableView] initialized 事件触发，准备应用缓存列宽');
    // 延迟到下一帧，确保 VTable 内部布局完成
    nextTick(() => {
      setTimeout(() => applyColumnWidths(), 0);
    });
  });

  // 选择单元格/行
  tableInstanceAny.on('selected', (args: any) => {
    if (args.cells && args.cells.length > 0) {
      const selectedRecordIds: string[] = [];
      args.cells.forEach((cell: any) => {
        if (cell.record && cell.record._recordId) {
          selectedRecordIds.push(cell.record._recordId);
        }
      });
      
      const newIds = Array.from(new Set(selectedRecordIds));
      const oldIds = selectedRows.value;
      const changed = newIds.length !== oldIds.length || newIds.some(id => !oldIds.includes(id));
      
      if (changed) {
        selectedRows.value = newIds;
      }
      
      if (newIds.length > 0) {
        const firstSelectedRecord = sortedRecords.value.find(r => r.id === newIds[0]);
        emit('record-select', firstSelectedRecord || null);
      } else {
        emit('record-select', null);
      }
      // 注：records-select 统一由 selectedRecordIds 的 watcher 上报（覆盖行选/复选框/全选）

      // 拖拽框选/行选数值单元格时，实时计算各数值列合计/均值（兼容 args.cells 与 args.ranges 两种结构）
      const cellList =
        args.cells && args.cells.length
          ? args.cells.map((c: any) => ({ col: c.col, row: c.row, record: c.record }))
          : args.ranges && args.ranges.length
            ? args.ranges.flatMap((rg: any) => cellsFromRange(rg))
            : [];
      selectionSummary.value = computeSummaryFromCellList(cellList);
    } else {
      selectionSummary.value = null;
    }
  });

  // 鼠标拖拽框选（类 Excel）：拖动过程中按帧实时更新，松手后再次确认求和
  tableInstanceAny.on('mouseSelectionDrag', (args: any) => {
    if (args?.range) scheduleSelectionSummary(cellsFromRange(args.range));
  });
  tableInstanceAny.on('mouseSelectionEnd', (args: any) => {
    if (args?.range) selectionSummary.value = computeSummaryFromCellList(cellsFromRange(args.range));
  });
  tableInstanceAny.on('mouseSelectionClear', () => {
    selectionSummary.value = null;
  });

  // 拖拽框选（类 Excel）：直接用 mousedown_cell / mouseup_cell 记录起点/终点单元格，
  // 自行计算矩形选区求和（不依赖 VTable 选区是否触发 selected / mouseSelectionEnd）
  tableInstanceAny.on('mousedown_cell', (args: any) => {
    if (typeof args?.col === 'number' && typeof args?.row === 'number') {
      dragStartCell = { col: args.col, row: args.row };
    }
  });
  tableInstanceAny.on('mouseup_cell', (args: any) => {
    if (typeof args?.col === 'number' && typeof args?.row === 'number') {
      computeRangeSummary({ col: args.col, row: args.row });
    }
  });

  // 兜底：window 捕获阶段监听 mouseup，确保拖拽框选一定能触发求和计算
  bindWindowSelectionListeners();

  // 复选框状态变更 - 仅更新 checkboxSelectedRows
  tableInstanceAny.on('checkbox_state_change', (args: any) => {
    if (!tableInstance) return;

    const { col, row, checked } = args;

    if (tableInstance.isHeader(col, row)) {
      // 表头复选框（全选/取消全选）
      checkboxSelectedRows.value = checked
        ? sortedRecords.value.map(r => r.id)
        : [];
    } else {
      // 行复选框（单个切换）
      const record = tableInstance.getCellOriginRecord(col, row);
      // 跳过新增行的复选框操作（新增行不显示复选框，但阻止可能的误触）
      if (record && record._rowType === 'addButton') return;
      if (record && record._recordId) {
        const id = record._recordId;
        if (checked) {
          if (!checkboxSelectedRows.value.includes(id)) {
            checkboxSelectedRows.value = [...checkboxSelectedRows.value, id];
          }
        } else {
          checkboxSelectedRows.value = checkboxSelectedRows.value.filter(i => i !== id);
        }
      }
    }
  });

  // 开关状态变更 - 更新数据并持久化
  tableInstanceAny.on('switch_state_change', async (args: any) => {
    if (!tableInstance) return;

    const { col, row, checked } = args;

    // 仅处理行数据（非表头）
    if (!tableInstance.isHeader(col, row)) {
      const record = tableInstance.getCellOriginRecord(col, row);
      if (record && record._recordId) {
        const recordId = record._recordId;
        // 优先使用事件自带的字段标识（cellInfo.field/fieldKey，与列定义一致、不受列索引偏移影响），
        // 回退到可见字段列表推导，确保能稳定解析出字段ID
        const fieldId = (args.field || args.fieldKey || orderedVisibleFields.value[col - 1]?.id) as string | undefined;
        if (!fieldId) {
          console.warn('[开关保存] 未解析到字段ID，已跳过保存', { col, row });
          return;
        }

        // 兼容部分场景下单元格原始记录未挂载 _originalRecord 的情况
        const originalRecord = record._originalRecord || record;
        const newChecked = !!checked;

        // 值未变化则不触发保存，避免重复写库
        if (originalRecord.values && originalRecord.values[fieldId] === newChecked) {
          return;
        }

        // 协同编辑：检查锁状态
        const authStore = useAuthStore();
        const currentUserId = authStore.user?.id;
        const tableId = tableStore.currentTable?.id;
        const baseId = tableStore.currentTable?.baseId;

        let lockAcquired = false;
        if (tableId && currentUserId && baseId && collabStore.isRealtimeAvailable) {
          // 如果被其他用户锁定，回退开关状态并提示
          if (collabStore.isCellLockedByOther(recordId, fieldId, currentUserId)) {
            const lockInfo = collabStore.getCellLockInfo(recordId, fieldId);
            ElMessage.warning(t("view.cellLockedNoEdit", { user: lockInfo?.nickname || lockInfo?.name || t("view.otherUser") }));
            // 回退到原始状态（需要刷新表格）
            tableStore.refreshRecords(tableId);
            return;
          }

          // 乐观获取锁（非阻塞）：与文本/选择单元格一致，避免并发重复切换开关时
          // await 被挂起（acquireLock 对同一 key 的并发请求此前会丢弃先前的 pending 导致其
          // Promise 永久不被 resolve），从而令 updateRecord 永远不执行、保存不触发。
          collabStore
            .acquireLock(
              { base_id: baseId, table_id: tableId, record_id: recordId, field_id: fieldId },
              currentUserId
            )
            .then((result) => {
              // 兜底：仅当锁确实被其他用户持有时提示（正常本端获取不会进入）
              if (!result.success && result.reason === 'locked' && result.locked_by) {
                ElMessage.warning(t("view.cellLockedByOther", { user: result.locked_by.nickname || result.locked_by.name || t("view.otherUser") }));
                tableStore.refreshRecords(tableId);
              }
            });
          // 视为本端已持有锁，记录以便 finally 释放，避免锁泄漏
          lockAcquired = true;
        }

        try {
          if (!tableId) return;

          // 乐观冲突检测：记录待提交变更
          if (collabStore.isRealtimeAvailable) {
            collabStore.trackPendingChange(recordId, fieldId, newChecked);
          }

          await recordService.updateRecord(recordId, {
            values: {
              ...originalRecord.values,
              [fieldId]: newChecked,
            } as Record<string, CellValue>,
          });

          // 挂撤销/重做命令：undo 写回旧开关值，redo 恢复新值
          if (tableId) {
            pushCellEditCommand(
              tableId,
              recordId,
              fieldId,
              { ...originalRecord.values },
              originalRecord.values[fieldId],
              newChecked,
            );
          }

          // 保存成功，移除待提交变更
          if (collabStore.isRealtimeAvailable) {
            collabStore.removePendingChange(recordId, fieldId);
          }

          // 刷新表格数据
          await tableStore.refreshRecords(tableId);
        } catch (error) {
          console.error('开关状态保存失败:', error);
          ElMessage.error(getApiErrorMessage(error, t("view.toggleSaveFailed")));
          // 保存失败也移除待提交变更，避免残留
          if (collabStore.isRealtimeAvailable) {
            collabStore.removePendingChange(recordId, fieldId);
          }
          // 开关单元格由 VTable 先切换（乐观更新），失败时恢复原始勾选状态
          if (tableId) {
            await tableStore.refreshRecords(tableId);
          }
        } finally {
          // 协同编辑：无论保存成功与否都释放编辑锁，防止锁泄漏导致后续无法编辑
          if (lockAcquired && tableId && currentUserId && baseId && collabStore.isRealtimeAvailable) {
            try {
              collabStore.releaseLock({
                base_id: baseId,
                table_id: tableId,
                record_id: recordId,
                field_id: fieldId,
              });
            } catch (_e) {
              // 释放锁失败不影响主流程
            }
          }
        }
      }
    }
  });

  // 注意：VTable 无 before_start_edit 事件，编辑锁检查已移至 click_cell 事件中
  // （配合 editCellTrigger: 'click' 配置，在编辑器启动前后介入）

  // 列宽调整结束：按列缓存宽度到 localStorage
  tableInstanceAny.on('resize_column_end', (args: any) => {
    console.log('[VTableView] resize_column_end 事件:', args);
    const colIndex = args.col;
    if (colIndex > 0) {
      const field = orderedVisibleFields.value[colIndex - 1];
      if (!field) {
        console.warn(`[VTableView] 列宽调整结束但找不到对应字段 col=${colIndex}`);
        return;
      }
      // 优先使用事件返回的列宽数组，其次回读当前列宽
      let newWidth: number | undefined = args.colWidths?.[colIndex];
      if (newWidth === undefined || typeof newWidth !== 'number') {
        newWidth = tableInstanceAny.getColWidth?.(colIndex);
      }
      if (typeof newWidth === 'number') {
        const targetWidth = Math.max(60, newWidth);
        columnWidths.value[field.id] = targetWidth;
        console.log(`[VTableView] 保存列宽 field=${field.id}(${field.name}) col=${colIndex} width=${targetWidth}`);
        saveColumnWidths();
      } else {
        console.warn(`[VTableView] 无法获取列宽 field=${field.id} col=${colIndex}`);
      }
    }
  });

  // 树形视图：索引列悬停显示 "+" 按钮
  if (isTreeView.value) {
    tableInstanceAny.on('mouseenter_cell', (args: any) => {
      if (!tableInstance) return;
      clearHideTreeAddChildIconTimer();
      const { col, row } = args;
      // col === 0 表示索引列
      if (col === 0 && !tableInstance.isHeader(col, row)) {
        const record = tableInstance.getCellOriginRecord(col, row);
        if (record && record._recordId && record._rowType !== 'addButton') {
          // 按钮固定在序号列右侧边界、当前行垂直居中，明确指向当前行。
          // 必须使用 getCellRelativeRect（已扣除横向/纵向滚动偏移）：
          // getCellRect 返回的是内容坐标系，表格滚动后据此计算的 fixed 坐标会整体偏移，
          // 导致按钮错位甚至跑到可视区域之外。
          const cellRect = typeof tableInstance.getCellRelativeRect === 'function'
            ? tableInstance.getCellRelativeRect(col, row)
            : tableInstance.getCellRect(col, row);
          if (!cellRect) return;
          const containerRect = tableContainerRef.value?.getBoundingClientRect();
          if (!containerRect) return;
          const iconX = containerRect.left + cellRect.left + cellRect.width - 10;
          const iconY = containerRect.top + cellRect.top + cellRect.height / 2;

          // 获取当前行主字段显示名（用于操作提示）
          let recordName = '';
          const primaryFieldId = tableStore.currentTable?.primaryFieldId;
          const original = record._originalRecord;
          if (primaryFieldId && original?.values?.[primaryFieldId] != null) {
            const rawName = original.values[primaryFieldId];
            if (String(rawName).trim() !== '') {
              recordName = String(rawName);
            }
          }

          treeAddChildIcon.value = {
            x: iconX,
            y: iconY,
            recordId: record._recordId,
            recordName,
          };
          treeAddChildIconVisible.value = true;
        }
      }
    });

    tableInstanceAny.on('mouseleave_cell', (args: any) => {
      const { col } = args;
      if (col === 0) {
        delayHideTreeAddChildIcon();
      }
    });
  }

  // 排序点击 —— 同步应用层排序状态，VTable 内置排序引擎通过自定义比较函数
  // (createSortComparator) 自动将 addButton 虚拟行保持在末尾
  tableInstanceAny.on('sortClick', async (args: any) => {
    if (!currentView.value || !args.col) return;

    const colIndex = args.col;
    if (colIndex <= 0) return;

    const field = visibleFields.value[colIndex - 1];
    if (!field) return;

    const currentSort = currentSorts.value.find(s => s.fieldId === field.id);
    let newDirection: 'asc' | 'desc' | null = 'asc';
    if (currentSort) {
      if (currentSort.direction === 'asc') {
        newDirection = 'desc';
      } else if (currentSort.direction === 'desc') {
        newDirection = null;
      }
    }

    // 同步应用层排序状态（sortedRecords computed 依赖此状态）
    const newSorts = newDirection ? [{ fieldId: field.id, direction: newDirection }] : [];
    if (newDirection) {
      ElMessage.success(t("view.sortedByDirection", { name: field.name, direction: newDirection === 'asc' ? t("view.asc") : t("view.desc") }));
    } else {
      ElMessage.success(t("view.sortCancelled", { name: field.name }));
    }
    await viewStore.updateSorts(currentView.value.id, newSorts);
    // 不返回 false → VTable 内置排序正常执行，
    // 自定义比较函数确保 addButton 行始终在末尾
  });

  // 右键菜单 - 统一处理表头和单元格（VTable 的 contextmenu_cell 对所有单元格触发，包括表头）
  tableInstanceAny.on('contextmenu_cell', (args: any) => {
    const { col, row } = args;
    if (!tableInstance) return;

    const mouseEvent = args.event as MouseEvent | undefined;
    const clientX = mouseEvent?.clientX ?? 0;
    const clientY = mouseEvent?.clientY ?? 0;

    if (tableInstance.isHeader(col, row)) {
      // 表头右键菜单
      if (col <= 0) return; // 跳过行号列表头

      const field = orderedVisibleFields.value[col - 1];
      if (!field) return;

      contextMenuX.value = clientX;
      contextMenuY.value = clientY;
      contextMenuColumn.value = field;
      contextMenuTarget.value = "header";
      contextMenuRecord.value = null;
      contextMenuVisible.value = true;
    } else {
      // 数据行右键菜单
      const record = tableInstance.getCellOriginRecord(col, row);
      if (!record) return;

      // 跳过新增按钮行
      if (record._rowType === 'addButton') return;

      // 跳过分组标题行（没有原始数据记录）
      if (!record._originalRecord) return;

      contextMenuX.value = clientX;
      contextMenuY.value = clientY;
      contextMenuColumn.value = null;
      contextMenuTarget.value = "row";
      contextMenuRecord.value = record._originalRecord;
      contextMenuRow.value = row; // 保存行号
      // 同步更新冻结行数响应式变量（确保右键菜单状态正确）
      const headerRowCount = tableInstanceAny?.headerRowCount ?? 1;
      const internalFrozenCount = tableInstanceAny?.internalProps?.frozenRowCount ?? tableInstanceAny?.frozenRowCount ?? headerRowCount;
      frozenDataRowCount.value = Math.max(0, internalFrozenCount - headerRowCount);
      contextMenuVisible.value = true;
    }
  });

  // 单元格点击 - 使用 VTable API 获取单元格位置
  tableInstanceAny.on('click_cell', (args: any) => {
    // 点击图片缩略图时不触发单元格选择，预览由缩略图自身 pointertap 事件处理
    if (args.target?.name === 'attachment-thumbnail') {
      return;
    }

    // 签名字段：拦截点击，打开签名预览弹窗
    if (args.col > 0) {
      const sigField = orderedVisibleFields.value[args.col - 1];
      if (sigField?.type === FieldType.SIGNATURE) {
        const cellRecord = (tableInstance as any)?.getCellOriginRecord?.(args.col, args.row);
        if (cellRecord) {
          try { tableInstanceAny.cancelEditCell?.(); } catch {}
          tableInstanceAny.fireListeners('selected', [{ cells: [] }]);

          const sigValue = cellRecord[sigField.id] ?? cellRecord._originalRecord?.values?.[sigField.id] ?? null;
          const rid = cellRecord._recordId || cellRecord._originalRecord?.id || cellRecord._originalRecord?._recordId || '';

          if (!rid) {
            ElMessage.warning(t('view.attachment.saveRecordFirst') || '请先保存记录');
            return;
          }

          signatureDialogField.value = sigField;
          signatureDialogRecordId.value = rid;
          signatureDialogValue.value = sigValue;
          signatureDialogOriginalRecord.value = cellRecord._originalRecord || null;

          signatureDialogVisible.value = true;
          return;
        }
      }
    }

    // 检测是否为虚拟添加按钮行点击
    const clickedRecord = args.originData || args.record;
    if (clickedRecord && clickedRecord._rowType === 'addButton') {
      if (clickedRecord._groupValues) {
        // 分组模式：通过事件触发添加，父组件处理分组字段值
        emit('group-add-record', clickedRecord._groupValues);
      } else {
        // 非分组模式：直接创建新记录
        handleAddNewRecord();
      }
      return;
    }

    if (args.col !== undefined && args.row !== undefined) {
      const cellRecord = args.originData || args.record;

      // 获取单元格矩形：优先用事件参数中的 rect，不可用时用 VTable API
      let cellRect = args.rect;
      if (!cellRect) {
        try {
          cellRect = tableInstanceAny.getCellRect(args.col, args.row);
        } catch (e) {
          console.warn('获取单元格位置失败:', e);
        }
      }

      if (cellRecord && cellRect) {
        const containerRect = tableContainerRef.value!.getBoundingClientRect();
        // 获取水平和垂直滚动偏移量，非冻结列需要减去 scrollLeft，所有行需要减去 scrollTop
        const scrollLeft = tableInstanceAny.scrollLeft || 0;
        const scrollTop = tableInstanceAny.scrollTop || 0;
        const frozenColCount = tableInstanceAny.frozenColCount || 1;
        const adjustedLeft = args.col < frozenColCount ? cellRect.left : cellRect.left - scrollLeft;
        const iconX = containerRect.left + adjustedLeft + cellRect.width + 8;
        const iconY = containerRect.top + cellRect.top - scrollTop;

        selectedCell.value = {
          col: args.col,
          row: args.row,
          record: cellRecord,
          x: Math.min(iconX, window.innerWidth - 40),
          y: Math.max(iconY, 4),
        };
        actionIconVisible.value = true;
      }

      // 协同编辑：进入编辑前检查并获取单元格锁
      // editCellTrigger: 'click' 配置下，VTable 在 click 时启动编辑器，
      // 因此在 click_cell 中接入锁逻辑（VTable 无 before_start_edit 事件）
      if (args.col > 0 && cellRecord?._recordId) {
        const fieldId = orderedVisibleFields.value[args.col - 1]?.id;
        if (fieldId) {
          const authStore = useAuthStore();
          const currentUserId = authStore.user?.id;
          const tableId = tableStore.currentTable?.id;
          const baseId = tableStore.currentTable?.baseId;

          if (tableId && currentUserId && baseId && collabStore.isRealtimeAvailable) {
            // 同步检查本地锁缓存：若被其他用户持有，立即取消编辑器并提示
            if (collabStore.isCellLockedByOther(cellRecord._recordId, fieldId, currentUserId)) {
              const lockInfo = collabStore.getCellLockInfo(cellRecord._recordId, fieldId);
              ElMessage.warning(t("view.cellLockedByOther", { user: lockInfo?.nickname || lockInfo?.name || t("view.otherUser") }));
              // 延迟一帧调用，确保在 VTable 启动编辑器之后取消
              setTimeout(() => {
                try { tableInstanceAny.cancelEditCell?.(); } catch (e) { /* ignore */ }
              }, 0);
            } else {
              // 异步获取锁；仅在真正被其他用户锁定时阻止编辑
              // （服务故障/超时等不阻塞，保证可用性）
              collabStore.acquireLock(
                { base_id: baseId, table_id: tableId, record_id: cellRecord._recordId, field_id: fieldId },
                currentUserId
              ).then((result) => {
                if (!result.success && result.reason === 'locked' && result.locked_by) {
                  ElMessage.warning(t("view.cellLockedByUser", { user: result.locked_by.nickname || result.locked_by.name || t("view.otherUser") }));
                  try { tableInstanceAny.cancelEditCell?.(); } catch (e) { /* ignore */ }
                }
              });
            }
          }
        }
      }

      // URL 字段延时导航：单击等待 250ms 后跳转，双击时在 dblclick_cell 中取消
      if (args.col > 0) {
        const field = orderedVisibleFields.value[args.col - 1];
        if (field?.type === FieldType.URL) {
          const fieldValue = cellRecord?._originalRecord?.values?.[field.id] ?? cellRecord?.[field.id];
          if (fieldValue && typeof fieldValue === 'string' && fieldValue.trim()) {
            if (urlClickTimer) clearTimeout(urlClickTimer);
            urlClickTimer = setTimeout(() => {
              window.open(fieldValue, '_blank');
              urlClickTimer = null;
            }, 250);
          }
        }
      }
    }
  });

  // 单元格双击
  tableInstanceAny.on('dblclick_cell', (args: any) => {
    // 取消 URL 字段的延时导航（双击时不跳转，进入编辑模式）
    if (urlClickTimer) {
      clearTimeout(urlClickTimer);
      urlClickTimer = null;
    }

    const colIndex = args.col;
    const rowIndex = args.row;

    // 判断是否为附件类型字段
    if (colIndex > 0 && orderedVisibleFields.value[colIndex - 1]) {
      const field = orderedVisibleFields.value[colIndex - 1];
      if (field.type === FieldType.ATTACHMENT) {
        // 获取单元格位置，用于定位浮动面板
        const cellRect = (tableInstance as any)?.getCellRect(colIndex, rowIndex);
        const containerRect = tableContainerRef.value?.getBoundingClientRect();
        if (cellRect && containerRect) {
          // 使用 VTable getCellOriginRecord API 可靠获取原始记录（与 change_cell_value 共用同一模式）
          const cellRecord = (tableInstance as any)?.getCellOriginRecord?.(colIndex, rowIndex);
          if (!cellRecord) return;

          // 「只能编辑一次」：记录该字段已有值时，禁止打开附件管理修改
          if (isFieldEditLocked(field, cellRecord._originalRecord?.values)) {
            ElMessage.warning(t('field.editableOnceLocked'));
            return;
          }

          // 附件浮窗始终居中显示于浏览器视口，避免字段在表格右侧被滚动隐藏后弹窗跑到视口外
          const panelWidth = 380;
          const panelHeight = 480;
          const panelX = Math.max(8, Math.round((window.innerWidth - panelWidth) / 2));
          const panelY = Math.max(8, Math.round((window.innerHeight - panelHeight) / 2));

          attachmentManagerPosition.value = {
            x: panelX,
            y: panelY,
          };
          attachmentManagerField.value = field;
          attachmentManagerRecordId.value = cellRecord._recordId || cellRecord._originalRecord?.id || '';
          attachmentManagerInitialValue.value = cellRecord[field.id] ?? cellRecord._originalRecord?.values?.[field.id] ?? null;
          attachmentManagerOriginalRecord.value = cellRecord._originalRecord || null;
          attachmentManagerVisible.value = true;
          // 记录触发单元格的位置偏移量，用于滚动实时更新
          lastAttachmentCellCoords.value = { col: colIndex, row: rowIndex };
          return;
        }
      }
      // 关联字段：打开记录选择器
      if (field.type === FieldType.LINK) {
        const cellRecord = (tableInstance as any)?.getCellOriginRecord?.(colIndex, rowIndex);
        if (!cellRecord) return;
        const recordId = cellRecord._recordId || cellRecord._originalRecord?.id || '';
        const rawValue = cellRecord[field.id] ?? cellRecord._originalRecord?.values?.[field.id] ?? [];

        // 解析当前选中的记录 ID
        let currentIds: string[] = [];
        if (Array.isArray(rawValue)) {
          currentIds = rawValue.map((id: any) => String(id));
        }

        // 判断是否允许多选（自关联字段强制单选：每个子记录仅能有一个父级）
        const relationshipType = field.options?.relationshipType || field.options?.relationship_type || field.config?.relationshipType || field.config?.relationship_type || 'many_to_many';
        const targetTableId = (field.options?.linkedTableId || field.options?.linked_table_id || field.config?.linkedTableId || field.config?.linked_table_id || '') as string;
        const isSelfLink = targetTableId === props.tableId;
        const allowMultiple = !isSelfLink && relationshipType !== 'one_to_one' && relationshipType !== 'many_to_one';

        linkSelectorTargetTableId.value = targetTableId;
        linkSelectorDisplayFieldId.value = (field.options?.displayFieldId || field.options?.display_field_id || field.config?.displayFieldId || field.config?.display_field_id || '') as string;
        linkSelectorSelectedIds.value = currentIds;
        linkSelectorFieldId.value = field.id;
        linkSelectorRecordId.value = recordId;
        linkSelectorAllowMultiple.value = allowMultiple;
        linkSelectorExcludeRecordId.value = isSelfLink ? recordId : '';

        // 已选显示名必须按 record_id 精确配对（缓存数组顺序与 record.values 不保证一致），
        // 且绝不能把记录 ID 当成显示名。该接口带前端缓存，命中批量请求结果时无额外开销。
        linkSelectorLinkedRecords.value = [];
        if (currentIds.length > 0 && recordId) {
          linkApiService.getRecordLinks(recordId)
            .then((links) => {
              const byId = new Map(
                collectLinkDisplayRecords(links, field.id).map(r => [r.record_id, r.display_value]),
              );
              linkSelectorLinkedRecords.value = currentIds.map(id => ({
                record_id: id,
                display_value: byId.get(id) || '',
              }));
            })
            .catch(() => {
              // 加载失败时保持空显示值，由选择器展示占位文案，避免暴露裸 UUID
            });
        }

        linkSelectorVisible.value = true;
        return;
      }
    }
    // 非附件/关联字段，保持原有行为
    if (args.record && args.record._originalRecord) {
      handleExpandRecord(args.record._originalRecord);
    }
  });

  // F6 rAF 节流：表格滚动事件高频触发（~60fps 但实际可能更高），
  // 合并成一帧最多执行一次。同时加早期返回守卫 — 两个面板都不显示
  // 时完全是 no-op，不用进入 rAF 排队。
  let _scrollRafPending = false;
  tableInstanceAny.on('scroll', (_args: any) => {
    // 早期返回：两个定位动作都不活跃 → 直接跳过
    const needAttachment = attachmentManagerVisible.value && lastAttachmentCellCoords.value;
    const needSubTable = subTableToolbarVisible.value;
    if (!needAttachment && !needSubTable) return;

    if (_scrollRafPending) return; // 已排队，等下一帧
    _scrollRafPending = true;
    requestAnimationFrame(() => {
      _scrollRafPending = false;
      if (attachmentManagerVisible.value && lastAttachmentCellCoords.value) {
        const { col, row } = lastAttachmentCellCoords.value;
        const pos = recalcFloatingPanelPosition(col, row, 380, 480);
        if (pos) attachmentManagerPosition.value = pos;
      }
      if (subTableToolbarVisible.value) {
        updateSubTableToolbarPosition();
      }
    });
  });

  // 单元格值变更事件
  // 注意：VTable 1.26.1 的 change_cell_value 事件参数为 { col, row, changedValue, rawValue, currentValue }
  // 不含 record 字段，需要通过 getCellOriginRecord 查找记录
  tableInstanceAny.on('change_cell_value', async (args: any) => {
    if (!args || !tableInstance) return;

    const { col, row } = args;
    // 跳过行号列
    if (col <= 0) return;

    // 防抖：同一单元格短时间内可能触发多次事件（编辑器退出时的 bug）
    const cellKey = `${col}:${row}`;
    if (processingCellKey === cellKey) return;
    processingCellKey = cellKey;
    if (processingCellTimer) {
      clearTimeout(processingCellTimer);
    }
    processingCellTimer = setTimeout(() => {
      processingCellKey = null;
      processingCellTimer = null;
    }, 500);

    const record = tableInstance.getCellOriginRecord(col, row);
    if (!record?._recordId || !record._originalRecord) return;
    
    const recordId = record._recordId;
    const fieldId = orderedVisibleFields.value[col - 1]?.id;
    if (!fieldId) return;
    
    const newValue = args.changedValue ?? args.currentValue;
    const originalRecord = record._originalRecord;

    // 字段值类型转换：VTable 内置编辑对日期/日期时间字段返回时间戳，需转为字符串格式
    const targetField = orderedVisibleFields.value[col - 1] ?? null;

    // 「只能编辑一次」：记录该字段已有值时，禁止再修改（前端拦截 + 后端强制校验）
    if (targetField && isFieldEditLocked(targetField, originalRecord?.values)) {
      ElMessage.warning(t('field.editableOnceLocked'));
      if (tableStore.currentTable?.id) {
        await tableStore.refreshRecords(tableStore.currentTable.id);
      }
      return;
    }
    let finalValue = newValue;
    if (targetField?.type && typeof finalValue === 'number') {
      if (targetField.type === FieldType.DATE) {
        // 按字段配置的日期格式转换。VTable 日期编辑器返回的是 UTC 时间戳，
        // 用 UTC 取值避免时区造成的日/月偏移，存储对应格式字符串
        const dateFormat = (targetField.options?.dateFormat as string) || 'YYYY-MM-DD';
        const date = new Date(finalValue);
        const y = date.getUTCFullYear();
        const m = String(date.getUTCMonth() + 1).padStart(2, '0');
        const d = String(date.getUTCDate()).padStart(2, '0');
        if (dateFormat === 'YYYY-MM-DD') {
          finalValue = `${y}-${m}-${d}`;
        } else if (dateFormat === 'YYYYMMDD') {
          finalValue = `${y}${m}${d}`;
        } else if (dateFormat === 'YYYY-MM') {
          finalValue = `${y}-${m}`;
        } else if (dateFormat === 'YYYYMM') {
          finalValue = `${y}${m}`;
        } else if (dateFormat === 'MMDD') {
          finalValue = `${m}${d}`;
        } else if (dateFormat === 'MM-DD') {
          finalValue = `${m}-${d}`;
        } else {
          finalValue = `${y}-${m}-${d}`;
        }
      } else if (targetField.type === FieldType.DATE_TIME) {
        // 时间戳 → UTC ISO 字符串 (2026-06-19T16:02:00.000Z)
        finalValue = new Date(finalValue).toISOString();
      }
    }

    // ==================== 字段值校验 ====================
    if (targetField) {
      const validation = validateCellValue(finalValue, targetField);
      if (!validation.valid) {
        // 校验失败：标记红色高亮 + 警告提示，不执行保存
        markCellError(col, row, fieldId, validation.message!);
        ElMessage.warning(validation.message);
        return;
      }
    }
    // 校验通过，清除该单元格可能存在的错误标记
    clearCellError(col, row);
    
    const authStore = useAuthStore();
    const currentUserId = authStore.user?.id;
    const tableId = tableStore.currentTable?.id;
    const baseId = tableStore.currentTable?.baseId;

    // 协同编辑：检查锁状态，如果被其他用户锁定则阻止保存
    if (tableId && currentUserId && baseId && collabStore.isRealtimeAvailable) {
      if (collabStore.isCellLockedByOther(recordId, fieldId, currentUserId)) {
        const lockInfo = collabStore.getCellLockInfo(recordId, fieldId);
        ElMessage.warning(t("view.cellLockedRejected", { user: lockInfo?.nickname || lockInfo?.name || t("view.otherUser") }));
        // 刷新表格以显示原始数据
        if (tableId) {
          await tableStore.refreshRecords(tableId);
        }
        return;
      }
    }

    // ==================== 无改动检查 ====================
    const originalValue = originalRecord.values[fieldId];
    // 将值规整为可比较的字符串：
    // - 对象/数组（如地理位置 GeoValue、多选数组）需用 JSON 序列化，不能用 String()，
    //   否则所有对象都会变成 "[object Object]" 导致"有改动"被误判为"无改动"而不保存。
    const normalizeValue = (v: unknown): string | null => {
      if (v == null || v === '') return null;
      if (typeof v === 'object') return JSON.stringify(v);
      return String(v);
    };
    if (normalizeValue(finalValue) === normalizeValue(originalValue)) {
      // 值无实际变化，不触发保存
      return;
    }

    try {
      if (!tableId) return;

      const values = {
        ...originalRecord.values,
        [fieldId]: finalValue,
      };

      // 乐观冲突检测：记录待提交变更
      if (collabStore.isRealtimeAvailable) {
        collabStore.trackPendingChange(recordId, fieldId, finalValue);
      }

      await recordService.updateRecord(recordId, {
        values: values as Record<string, CellValue>,
      });

      // 挂撤销/重做命令：undo 写回旧值，redo 恢复新值（base 取编辑时记录值快照）
      pushCellEditCommand(
        tableId,
        recordId,
        fieldId,
        { ...originalRecord.values },
        originalValue,
        finalValue,
      );

      // 记录被更新的记录，刷新/增量更新后滚动定位回该行，保持操作上下文
      lastUpdatedRecordId.value = recordId;

      // 保存成功，移除待提交变更
      if (collabStore.isRealtimeAvailable) {
        collabStore.removePendingChange(recordId, fieldId);
      }

      // 不再手动刷新表格数据，让实时协作监听器（onRecordUpdated）处理
      // 如果实时协作不可用，才手动刷新
      if (!collabStore.isRealtimeAvailable) {
        await tableStore.refreshRecords(tableId);
        // 树形视图下重新构建树（层级可能因父级字段变化而改变）
        if (isTreeView.value) {
          await loadTreeRecords();
        }
      }

      // 协同编辑：保存成功后释放锁
      if (tableId && currentUserId && baseId && collabStore.isRealtimeAvailable) {
        collabStore.releaseLock({
          base_id: baseId,
          table_id: tableId,
          record_id: recordId,
          field_id: fieldId,
        });
      }

      ElMessage.success(t("view.editSavedSuccess"));
    } catch (error) {
      console.error('编辑保存失败:', error);
      ElMessage.error(getApiErrorMessage(error, t("view.editSaveFailed")));
      // 保存失败也移除待提交变更，避免残留
      if (collabStore.isRealtimeAvailable) {
        collabStore.removePendingChange(recordId, fieldId);
      }
      // VTable 在 change_cell_value 时已把新值写入内部数据源（乐观更新），
      // 保存失败须从本地缓存重新加载，把单元格恢复为保存前的值，
      // 否则用户会误以为修改已生效。
      if (tableId) {
        await tableStore.refreshRecords(tableId);
      }
    }
  });

  // 复制事件 - 使用 VTable 原生复制功能，仅提供操作反馈
  tableInstanceAny.on('copy_data', (args: any) => {
    const ranges: Array<{ start: { col: number; row: number }; end: { col: number; row: number } }> = args?.cellRange ?? [];
    let cellCount = 0;
    for (const range of ranges) {
      const cols = range.end.col - range.start.col + 1;
      const rows = range.end.row - range.start.row + 1;
      cellCount += cols * rows;
    }
    if (cellCount > 0) {
      ElMessage.success(t("view.cellsCopied", { count: cellCount }));
    }
  });

  // ==================== 主从表事件 ====================
  // 懒加载：展开行时异步获取关联记录
  tableInstanceAny.on('tree_hierarchy_state_change', async (args: any) => {
    if (hasLinkFields.value && !isTreeView.value && tableInstance) {
      await handleLazyLoad(args, tableInstance);
      // 展开后显示子表工具栏
      if (args.hierarchyState === 'expand') {
        subTableToolbarVisible.value = true;
        subTableToolbarRecordId.value = args.originData?._originalRecord?.id || args.originData?._recordId || '';
        subTableToolbarCol.value = args.col;
        subTableToolbarRow.value = args.row;
        // 检查一对一关系禁用状态
        updateSubTableDisabledAdd();
        // 等待子表渲染完成后计算工具栏位置
        requestAnimationFrame(() => {
          requestAnimationFrame(() => {
            updateSubTableToolbarPosition();
          });
        });
      } else if (args.hierarchyState === 'collapse') {
        // 收起时隐藏工具栏
        subTableToolbarVisible.value = false;
        subTableToolbarRecordId.value = '';
      }
    }
  });

  // 子表事件转发处理
  tableInstanceAny.on('plugin_event', (args: any) => {
    handleSubTableEvent(args);
  });

  // 树形视图：拖拽记录改变层级关系
  if (isTreeView.value) {
    let dragSourceRecordId: string | null = null;
    let dragSourceRow: number = -1;

    // 拖拽开始：记录拖拽源
    tableInstanceAny.on('drag_select_end', (args: any) => {
      if (!tableInstance) return;
      const { col, row } = args;
      if (col === 0 && !tableInstance.isHeader(col, row)) {
        const record = tableInstance.getCellOriginRecord(col, row);
        if (record && record._recordId && record._rowType !== 'addButton') {
          dragSourceRecordId = record._recordId;
          dragSourceRow = row;
        }
      }
    });

    // 拖拽结束：检测放置位置并更新层级
    tableInstanceAny.on('dropdown_menu_close', () => {
      // 重置拖拽状态
      dragSourceRecordId = null;
      dragSourceRow = -1;
    });

    // 监听鼠标释放事件作为拖拽放置的检测
    tableInstanceAny.on('mouseup_cell', async (args: any) => {
      if (!dragSourceRecordId || !parentFieldId.value || !tableInstance) return;
      const { col, row } = args;
      // 目标行不能是原始行
      if (row === dragSourceRow) {
        dragSourceRecordId = null;
        dragSourceRow = -1;
        return;
      }
      if (col === 0 && !tableInstance.isHeader(col, row)) {
        const targetRecord = tableInstance.getCellOriginRecord(col, row);
        if (targetRecord && targetRecord._recordId && targetRecord._rowType !== 'addButton') {
          const targetId = targetRecord._recordId;
          // 避免将记录设为自身的子记录
          if (targetId === dragSourceRecordId) {
            dragSourceRecordId = null;
            dragSourceRow = -1;
            return;
          }
          try {
            // 更新拖拽记录的父记录字段为目标记录
            await recordService.updateRecord(dragSourceRecordId, {
              values: { [parentFieldId.value]: [targetId] } as Record<string, CellValue>,
            });
            await loadTreeRecords();
            ElMessage.success(t("view.hierarchyUpdated"));
          } catch (error) {
            console.error("拖拽更新层级失败:", error);
            ElMessage.error(getApiErrorMessage(error, t("view.dragUpdateFailed")));
          }
        }
      }
      dragSourceRecordId = null;
      dragSourceRow = -1;
    });
  }
};

// 最近一次发生数据更新的记录 id，用于在表格重建/重绘后将视图滚动定位回该行，
// 避免更新后表格跳回首行导致用户丢失操作上下文
const lastUpdatedRecordId = ref<string | null>(null);

// 更新表格数据（带防重入保护和延迟队列）
let isUpdating = false;
let pendingUpdate = false;
const updateTable = () => {
  if (!tableInstance || !tableContainerRef.value) return;
  if (isUpdating) {
    pendingUpdate = true;
    return;
  }

  isUpdating = true;
  pendingUpdate = false;

  // F7-1：只有分组模式（且分组字段确实含 LINK）才需要加载组名映射
  // 非分组 dataSource 模式完全不需要，避免每次 updateTable 都走一遍函数调用
  if (props.groupBy && props.groupBy.length > 0) {
    ensureLinkGroupNames();
  }

  // 重建前保存当前滚动位置，重建后恢复，避免更新数据后表格跳回首行
  let savedScrollTop = 0;
  let savedScrollLeft = 0;
  try {
    savedScrollTop = (tableInstance as any).getScrollTop() ?? 0;
    savedScrollLeft = (tableInstance as any).getScrollLeft() ?? 0;
  } catch (_e) {
    // 读取失败则忽略，使用默认 0
  }

  try {
    // 释放旧 VTable 实例，避免事件监听器泄漏导致重复触发
    if (tableInstance) {
      try {
        (tableInstance as any).release();
      } catch (_e) {
        // 释放失败不影响重建
      }
      tableInstance = null;
    }
    if (tableContainerRef.value) {
      tableContainerRef.value.innerHTML = '';
    }

    // 重新检测 LINK 字段并创建插件（树形视图下禁用主从表）
    detectLinkFields(fields.value);
    if (hasLinkFields.value && !isTreeView.value) {
      setColumnEnhancer(enhanceSubTableColumns);
      setRecordTransformer(transformSubTableRecords);
      // 使用与主表一致的定制主题
      const subTableTheme = themes.DEFAULT.extends({
        scrollStyle: { barToSide: true, visible: 'always' },
        headerStyle: { color: '#646A73', fontSize: 13 },
        bodyStyle: { color: '#374151' },
      });
      createPluginInstance(subTableTheme);
    }

    const config = buildTableConfig();
    tableInstance = new ListTable(tableContainerRef.value, config);
    bindTableEvents();

    // 应用缓存的列宽
    applyColumnWidths();

    // 重建后恢复滚动位置：优先定位到最近更新的记录行，保持用户操作上下文连续性；
    // 若该记录不存在（如已被删除/过滤），则回退到重建前的滚动位置
    nextTick(() => {
      if (!tableInstance) return;
      const targetId = lastUpdatedRecordId.value;
      if (targetId) {
        const idx = sortedRecords.value.findIndex(r => r.id === targetId);
        if (idx >= 0) {
          try {
            (tableInstance as any).scrollToRow(idx);
            return;
          } catch (_e) {
            // 定位失败，回退到之前的滚动位置
          }
        }
      }
      try {
        (tableInstance as any).setScrollTop(savedScrollTop);
        (tableInstance as any).setScrollLeft(savedScrollLeft);
      } catch (_e) {
        // 恢复失败不影响主流程
      }
    });
  } catch (error) {
    console.error('更新表格失败:', error);
  } finally {
    isUpdating = false;
    // 如果有排队的更新请求，在当前更新完成后立即执行一次
    if (pendingUpdate) {
      updateTable();
    }
  }
};

// 增量更新表格数据（仅数据变更，列结构不变时使用）
// 避免销毁重建 VTable，直接更新 CachedDataSource 缓存后轻量重绘
let isUpdatingData = false;
let pendingDataUpdate = false;
const updateTableData = () => {
  if (!tableInstance || !tableContainerRef.value) return;
  if (isUpdatingData) {
    pendingDataUpdate = true;
    return;
  }

  // 树形视图与分组互斥：树形模式下不按分组渲染
  const isGrouped = !isTreeView.value && !!props.groupBy && props.groupBy.length > 0;
  isUpdatingData = true;
  pendingDataUpdate = false;

  try {
    if (isTreeView.value || isGrouped) {
      // 树形视图或分组模式：必须全量重建，增量更新无法处理树形结构
      updateTable();
    } else if (smartDataSource) {
      // ============ F5 懒加载模式：不再全量 transform + 全量灌入 ============
      clearTransformCache(); // 清除转换缓存，确保 transformRecords 不会从缓存返回旧行

      // 重新构造 addButton row（和 updateTable 里的懒加载逻辑保持一致）
      let addButtonRow: any = null;
      const hasAddButton = !props.readonly;
      if (hasAddButton) {
        addButtonRow = Object.create(null);
        addButtonRow._recordId = '__add_button__';
        addButtonRow._originalRecord = null;
        addButtonRow._rowType = 'addButton';
        const uniqueMarker = `__add_button_${Date.now()}__`;
        orderedVisibleFields.value.forEach((_, i) => { addButtonRow[`_add_btn_f_${i}`] = uniqueMarker; });
      }
      const totalCount = sortedRecords.value.length + (hasAddButton ? 1 : 0);

      smartDataSource.clearCache();
      smartDataSource.configureLazySource({
        getSource: () => sortedRecords.value,
        transformBatch: (rawBatch: RecordEntity[]) => transformRecords(rawBatch),
        addButtonRow: addButtonRow,
      }, totalCount);

      // F7-2：同 updateTable()，注册 batchLoaded 回调 —— 必须 await
      smartDataSource.onBatchLoaded(async () => {
        await loadLinkDisplayData();
        try { (tableInstance as any)?.renderWithRecreateCells(); } catch {}
      });

      // 清除 switch 单元格的勾选状态缓存，使其重新从数据读取最新值。
      // VTable 的 stateManager.checkedState 在首次渲染时按「行索引 + 字段」缓存开关状态，
      // 外部更新（如详情抽屉保存）后走增量刷新不会自动同步该缓存，
      // 导致开关单元格持续显示旧值（需整页刷新才生效）。仅清理 CHECKBOX 字段即可，
      // 不影响行选择等其他 checkbox 的状态。
      try {
        const sm = (tableInstance as any)?.stateManager;
        if (sm && sm.checkedState && typeof sm.checkedState.forEach === 'function') {
          const checkboxFieldIds = orderedVisibleFields.value
            .filter((f: any) => f.type === FieldType.CHECKBOX)
            .map((f: any) => f.id);
          if (checkboxFieldIds.length) {
            sm.checkedState.forEach((rec: Record<string, unknown>) => {
              if (rec) checkboxFieldIds.forEach((fid: string) => { delete (rec as any)[fid]; });
            });
          }
        }
      } catch (_e) {
        // 清除缓存失败不影响主流程
      }

      (tableInstance as any).renderWithRecreateCells();
    } else {
      // 无 dataSource，回退全量重建
      updateTable();
      // 全量重建已包含最新数据（含 addButton 行），
      // 清除重建期间可能累积的 pendingDataUpdate，避免 finally 中重入导致二次覆盖
      pendingDataUpdate = false;
    }

    // 增量更新后，将视图滚动定位到最近更新的记录行，保持用户操作上下文连续性
    const targetId = lastUpdatedRecordId.value;
    if (targetId && tableInstance) {
      const idx = sortedRecords.value.findIndex(r => r.id === targetId);
      if (idx >= 0) {
        nextTick(() => {
          if (!tableInstance) return;
          try {
            (tableInstance as any).scrollToRow(idx);
          } catch (_e) {
            // 定位失败不影响主流程
          }
        });
      }
    }
  } catch (error) {
    console.error('增量数据更新失败:', error);
    // 回退到全量重建
    updateTable();
  } finally {
    isUpdatingData = false;
    if (pendingDataUpdate) {
      updateTableData();
    }
  }
};

// 实时协作事件监听
const realtimeHandlers: Array<{ event: string; handler: (...args: unknown[]) => void }> = [];

const setupRealtimeListeners = () => {
  if (!collabStore.isRealtimeAvailable) return;

  const onRecordUpdated = (data: DataRecordUpdatedBroadcast) => {
    if (data.table_id !== props.tableId) return;
    // 记录被更新的记录 id，后续表格重建/重绘时据此滚动定位回该行
    if (data.record_id) {
      lastUpdatedRecordId.value = data.record_id;
    }
    // 树形视图下重新构建树（层级可能因父级字段变化而改变）
    if (isTreeView.value) {
      setTimeout(loadTreeRecords, 100);
    } else {
      // 行数不变时走增量更新（保留滚动位置），仅行数变化才全量重建
      setTimeout(() => {
        if (!tableInstance) return;
        const total = smartDataSource ? smartDataSource.totalCount : 0;
        const expected = sortedRecords.value.length + (((!props.groupBy || props.groupBy.length === 0) && !props.readonly) ? 1 : 0);
        if (expected !== total && smartDataSource) {
          updateTable();
        } else {
          updateTableData();
        }
      }, 100);
    }
  };

  const onRecordCreated = (data: DataRecordCreatedBroadcast) => {
    if (data.table_id !== props.tableId) return;
    if (isTreeView.value) {
      setTimeout(loadTreeRecords, 100);
    } else {
      setTimeout(updateTable, 100);
    }
  };

  const onRecordDeleted = (data: DataRecordDeletedBroadcast) => {
    if (data.table_id !== props.tableId) return;
    if (isTreeView.value) {
      setTimeout(loadTreeRecords, 100);
    } else {
      setTimeout(updateTable, 100);
    }
  };

  realtimeEventEmitter.on('data:record_updated', onRecordUpdated);
  realtimeEventEmitter.on('data:record_created', onRecordCreated);
  realtimeEventEmitter.on('data:record_deleted', onRecordDeleted);

  realtimeHandlers.push(
    { event: 'data:record_updated', handler: onRecordUpdated as (...args: unknown[]) => void },
    { event: 'data:record_created', handler: onRecordCreated as (...args: unknown[]) => void },
    { event: 'data:record_deleted', handler: onRecordDeleted as (...args: unknown[]) => void },
  );
};

const cleanupRealtimeListeners = () => {
  for (const { event, handler } of realtimeHandlers) {
    realtimeEventEmitter.off(event as any, handler as any);
  }
  realtimeHandlers.length = 0;
};

/** 取消流式数据加载 */
const handleCancelLoading = () => {
  tableStore.cancelLoading();
};

/** 预加载所有成员字段的用户信息 */
async function preloadMemberUsers() {
  const allRecords = tableStore.records;
  const allFields = tableStore.fields;
  if (!allRecords.length || !allFields.length) return;

  const memberFields = allFields.filter(f => f.type === FieldType.MEMBER);
  if (memberFields.length === 0) return;

  const memberIds = new Set<string>();
  allRecords.forEach(record => {
    memberFields.forEach(field => {
      const rawVal = record.values[field.id];
      if (!rawVal) return;
      let mems: any[] = [];
      if (Array.isArray(rawVal)) mems = rawVal;
      else if (typeof rawVal === 'string') {
        try { const p = JSON.parse(rawVal); if (Array.isArray(p)) mems = p; } catch {}
      } else if (typeof rawVal === 'object' && rawVal !== null) {
        mems = [rawVal];
      }
      mems.forEach((m: any) => {
        const id = typeof m === 'string' ? m : String(m?.id || m?.user_id || '');
        if (id && id !== 'current_user') memberIds.add(id);
      });
    });
  });

  if (memberIds.size === 0) return;

  try {
    await userCacheStore.fetchUsers(Array.from(memberIds));
    // fetchUsers 完成后，手动清除转换缓存
    // 注意：不在此处调用 updateTableData()，避免与 watcher 末尾的 updateTableData() 构成二次调用。
    // watcher 的调用顺序是：preloadMemberUsers (async yields) → updateTableData (重建) → fetchUsers resolves
    // → preloadMemberUsers 恢复 → 这里再调用 updateTableData 会导致 smartDataSource 路径 clearCache 覆盖正确数据。
    clearTransformCache();
  } catch (error) {
    console.error('[VTableView] 预加载成员信息失败:', error);
  }
}

// F1 优化：监听 recordsVersion（O(1) 浅订阅），替代 deep: true 监听 records（O(N×F) 深度收集）。
// 所有修改 records 的入口（tableStore 内部 + 实时协作监听器）都已 bump recordsVersion，
// 因此版本号变化与 records 变化完全等价，但订阅成本退化为 O(1)。
//
// F2 优化：配合 tableStore.lastChangeType / lastChangedRecordId，
// 对单行编辑场景走 O(1) 增量快路径（只失效这一行的转换缓存 + transform 单行 +
// updateMemoryCache + renderWithRecreateCells），跳过 O(N) 的全量 rebuild。
//
// 快路径进入条件（全部满足）：
//   1) lastChangeType === 'edit'        —— 确定是单行值编辑，而非新增/删除/schema变更/全量替换
//   2) lastChangedRecordId 存在         —— 有具体行 id 可定位
//   3) 行数不变（expectedTotal === prevTotal）
//   4) 非分组视图（groupBy 为空）
//   5) 非树形视图
// 任何一条不满足 → 回退慢路径（保持原有行为）。
watch(() => tableStore.recordsVersion, async () => {
  if (!tableInstance) return;

  // 树形视图：记录由 tree-records API 管理，跳过 flat records 更新逻辑
  if (isTreeView.value) return;

  // 等待 Vue 响应式链路传播完毕：
  // tableStore.records → 父组件 filteredRecords → props.records → sortedRecords
  // 不等 nextTick 的话，sortedRecords.value 可能还是旧值，导致行数判断错误
  await nextTick();

  // 清理已不存在的记录选中状态，避免删除/刷新后右键菜单计数错误
  const validRecordIds = new Set(sortedRecords.value.map(r => r.id));
  if (selectedRows.value.some(id => !validRecordIds.has(id))) {
    selectedRows.value = selectedRows.value.filter(id => validRecordIds.has(id));
  }
  if (checkboxSelectedRows.value.some(id => !validRecordIds.has(id))) {
    checkboxSelectedRows.value = checkboxSelectedRows.value.filter(id => validRecordIds.has(id));
  }

  const prevTotal = smartDataSource?.totalCount ?? 0;
  const currentRecordCount = sortedRecords.value.length;
  const hasAddButton = (!props.groupBy || props.groupBy.length === 0) && !props.readonly;
  const expectedTotal = hasAddButton ? currentRecordCount + 1 : currentRecordCount;
  const rowCountUnchanged = expectedTotal === prevTotal;
  const isFlatViewGrouped = props.groupBy && props.groupBy.length > 0;

  // ============ F2 增量快路径：单行编辑，行数不变，非分组 ============
  // 保留 hasActiveSort 守卫 —— 编辑排序列的值会导致该行移动到新位置，
  // smartDataSource 的位置 cache 里旧位置是脏数据，只重绘新位置会导致
  // 旧位置显示错误数据（例：排序 [A10,B20,C30,D40,E50] 编辑 A→45
  // 变成 [B20,C30,D40,A45,E50]，updateMemoryCache 只更新位置 3，但
  // 位置 0 cache 里还是 A 的旧数据，应该显示 B）。F4 去掉了 VTableView
  // 层的 O(N log N) 重排（Base.vue 已排好序），但位置缓存语义无法绕过，
  // 所以有 sort 时仍回退全量 rebuild。
  // F4: VTableView 层已不再用 props.sorts，Base.vue 的 filteredRecords 已排好序
  const hasActiveSort =
    (viewStore.currentView?.config?.sortRules &&
     (viewStore.currentView as any).config.sortRules.length > 0);

  if (
    tableStore.lastChangeType === 'edit' &&
    tableStore.lastChangedRecordId &&
    rowCountUnchanged &&
    !isFlatViewGrouped &&
    !hasActiveSort &&
    smartDataSource
  ) {
    const targetId = tableStore.lastChangedRecordId;

    // 1) 在 sortedRecords（即当前渲染的有序记录）里找到这一行及其索引
    const rowIndex = sortedRecords.value.findIndex((r: any) => r.id === targetId);
    if (rowIndex !== -1) {
      // 2) 只失效这一行的转换缓存（clearTransformCache 是清全量，跳过！）
      transformedCache.delete(targetId);

      // 3) transform 单行（O(1)，不是 transformRecords(全量)）
      //    注意：transformRecords 只接受 1 个参数 (records[])，内部自己闭包拿 fields.value
      const freshRow = transformRecords([sortedRecords.value[rowIndex]])[0];
      if (freshRow) {
        // 4) 更新数据源缓存的这一行
        //    注意：updateMemoryCache 签名是 (records[], startIndex: number)
        smartDataSource.updateMemoryCache([freshRow], rowIndex);

        // 5) 重绘这一行 —— 注意：不能用 a?.() ?? b?.() ?? c?.() 链，
        //    因为 VTable 的 render 方法即使成功也返回 undefined，
        //    ?? 会穿透导致三个方法被串行调用，反而触发全量 rebuild！
        try {
          const ti: any = tableInstance;
          if (typeof ti.renderWithRecreateCells === 'function') {
            ti.renderWithRecreateCells([{ row: rowIndex }]);
          } else if (typeof ti.updateTableData === 'function') {
            ti.updateTableData();
          } else {
            ti.refresh?.();
          }
        } catch (_e) {
          // 重绘失败回退全量更新
          console.warn('[VTableView] F2 增量重绘失败，回退 updateTableData:', _e);
          updateTableData();
        }

        // 快路径走完，直接 return
        return;
      }
      // transform 失败 → 回退慢路径
    }
    // 记录不在当前视图（被过滤掉）→ 也走慢路径安全覆盖
  }

  // ============ F3 增量快路径：流式加载追加，无 filter 无 sort ============
  // 流式 onProgress 每次追加 200 条 records 到 records.value 末尾。
  // 无 filter + 无 sort 时，sortedRecords 就是 records 的别名，
  // 新增 records 一定在末尾（append 语义）。此时 SmartTableDataSource
  // 的 appendRecords 可以增量追加缓存 + 更新 CachedDataSource.length，
  // 避免每次追加都 updateTable() 全量 rebuild（O(N)）。
  if (
    tableStore.lastChangeType === 'append' &&
    !rowCountUnchanged &&
    !isFlatViewGrouped &&
    smartDataSource &&
    viewStore.currentFilters.length === 0 &&
    viewStore.currentSorts.length === 0
  ) {
    // delta 计算必须用 expectedTotal（含 addButton）而非 currentRecordCount（不含）：
    // prevTotal 来自 smartDataSource.totalCount，已经包含 addButton 虚拟行，
    // 两边都加 addButton 才能抵消。例：200 records → totalCount=201，
    // first append 200 → delta = expectedTotal - prevTotal = 401 - 201 = 200 ✓
    const delta = expectedTotal - prevTotal;
    if (delta > 0 && delta <= currentRecordCount) {
      // 从 sortedRecords 末尾 slice 出本次新增的 records
      const newRawRecords = sortedRecords.value.slice(-delta);
      // 只 transform 新增部分（O(delta)，不是 O(N)）
      const newTransformed = transformRecords(newRawRecords);

      try {
        // 追加到 SmartTableDataSource 缓存，同时更新 CachedDataSource.length
        smartDataSource.appendRecords(newTransformed);

        // 只重绘新增行区域，不 release / 不 new ListTable
        const ti: any = tableInstance;
        if (typeof ti.renderWithRecreateCells === 'function') {
          ti.renderWithRecreateCells();
        } else if (typeof ti.updateTableData === 'function') {
          ti.updateTableData();
        } else {
          ti.refresh?.();
        }
        return;
      } catch (_e) {
        console.warn('[VTableView] F3 增量 append 失败，回退全量 rebuild:', _e);
        // 失败回退慢路径
      }
    }
  }

  // ============ 慢路径：全量 rebuild（保持原有行为） ============
  clearTransformCache();

  if (!smartDataSource) {
    preloadMemberUsers();
    updateTableData();
    return;
  }

  if (!rowCountUnchanged) {
    // 行数变化（新增/删除记录）：CachedDataSource.length 在构造时固定，
    // 增量更新无法让 VTable 感知行数变化，必须全量重建
    const isAdding = expectedTotal > prevTotal;

    updateTable();

    // 新增记录后自动滚动到最后一行真实记录，方便用户立即编辑
    if (isAdding && tableInstance && hasAddButton && currentRecordCount > 0) {
      await nextTick();
      try {
        (tableInstance as any).scrollToRow(currentRecordCount - 1);
      } catch (_e) {
        // 滚动失败不影响主流程
      }
    }
  } else {
    // 行数不变但不满足快路径（分组视图、schema 变更等）：走全量 rebuild
    preloadMemberUsers();
    updateTableData();
  }
  // 去掉 { deep: true } —— F1 核心：从 O(N×F) 深度依赖收集退化为 O(1) 浅订阅
});

// 监听 fields 变化 → 列结构变更，需重建表格
watch(() => tableStore.fields, () => {
  // 字段配置（含关联字段的 displayFieldId）可能变化，清空关联显示缓存
  for (const key of Object.keys(linkDisplayCache)) {
    delete linkDisplayCache[key];
  }
  for (const key of Object.keys(linkLoadingStates)) {
    delete linkLoadingStates[key];
  }
  for (const key of Object.keys(linkErrorStates)) {
    delete linkErrorStates[key];
  }
  updateTable();
}, { deep: true });

watch(() => viewStore.currentView, () => {
  // 仅响应当前组件所属表格的视图变化，避免表格切换时旧实例误响应全局 currentView
  if (!viewStore.currentView || viewStore.currentView.tableId !== props.tableId) {
    return;
  }
  if (isTreeView.value) {
    loadTreeRecords();
  } else {
    treeRecords.value = [];
    updateTable();
  }
}, { deep: true });

// 表格切换时重新加载对应缓存列宽
watch(() => props.tableId, (newTableId, oldTableId) => {
  if (newTableId && newTableId !== oldTableId) {
    initColumnWidths();
    updateTable();
  }
});

// 视图切换时重新加载对应缓存列宽
watch(() => props.viewId, (newViewId, oldViewId) => {
  if (newViewId && newViewId !== oldViewId) {
    initColumnWidths();
    updateTable();
  }
});

// 勾选变化（行选择 / 复选框 / 表头全选）统一上报，供宿主消费（如插件工具栏按钮可用性）。
// 选中态变化不需要重建表格，VTable 内建选中高亮机制处理视觉更新。
watch(
  selectedRecordIds,
  (ids) => {
    const records = sortedRecords.value.filter(
      (r) => r && r.id && ids.includes(r.id),
    );
    emit("records-select", records);
  },
  { deep: true },
);

// 用户缓存更新时刷新表格（成员名称异步加载完成后重渲染）
// Issue 2 修复：debounce 500ms + 成员字段守卫。
// 初始加载 1000+ 行 MEMBER 字段时，cacheStats.size 会连续触发几十次变更，
// 每次 clearTransformCache() + updateTableData() 都是 O(N) 全量 rebuild，
// 直接抵消 F2 收益。debounce 合并为一次 + 无成员字段的表直接跳过。
let _userCacheDebounceTimer: ReturnType<typeof setTimeout> | null = null;
watch(() => userCacheStore.cacheStats.size, () => {
  // 守卫：只有当前表存在成员字段时，缓存更新才需要重渲染
  const hasMemberFields = fields.value.some(f => f.type === FieldType.MEMBER);
  if (!hasMemberFields) return;

  // 防抖：合并 500ms 内的连续缓存更新为一次全量 rebuild
  if (_userCacheDebounceTimer) {
    clearTimeout(_userCacheDebounceTimer);
  }
  _userCacheDebounceTimer = setTimeout(() => {
    _userCacheDebounceTimer = null;
    clearTransformCache();
    updateTableData();
  }, 500);
});

// 监听流式加载完成：标记 fullyLoaded，交由 records watch 完成重建
watch(() => tableStore.streamingState.isLoading, (wasLoading, isLoading) => {
  if (wasLoading && !isLoading && smartDataSource) {
    smartDataSource.markFullyLoaded();
    
  }
});

// 处理文档点击 - 点击表格外部时隐藏悬浮图标
const handleDocumentClick = (e: MouseEvent) => {
  // 如果点击在表格容器内，由 click_cell 管理图标显示
  if (tableContainerRef.value?.contains(e.target as Node)) return;
  actionIconVisible.value = false;
  selectedCell.value = null;
};

onMounted(() => {
  initColumnWidths();
  initTable();
  setupRealtimeListeners();
  document.addEventListener('click', handleDocumentClick);
  document.addEventListener('keydown', handleAttachmentImageKeydown);
  window.addEventListener('resize', handleFloatingPanelWindowResize);
  // 树形视图的 "+" 按钮用 fixed 定位，页面或表格滚动后不会跟随，
  // 滚动时先隐藏，鼠标移动后会按新的行位置重新显示
  // F6：加 passive:true — scroll 是只读动作（隐藏按钮），不会 preventDefault，
  // passive 让浏览器可以立即开始滚动而不等待 JS，减少滚动卡顿
  window.addEventListener('scroll', hideTreeAddChildIconOnScroll, {
    passive: true,
    capture: true,
  });
  tableContainerRef.value?.addEventListener('wheel', hideTreeAddChildIconOnScroll, {
    passive: true,
    capture: true,
  });
  tableContainerRef.value?.addEventListener('touchmove', hideTreeAddChildIconOnScroll, {
    passive: true,
    capture: true,
  });
  // 初始加载时预加载成员字段的用户信息
  preloadMemberUsers();
});

onBeforeUnmount(() => {
  // Issue 2 补充：清理 userCacheStore debounce timer，防止组件销毁后
  // 还有 setTimeout 回调触发 updateTableData()。
  if (_userCacheDebounceTimer) {
    clearTimeout(_userCacheDebounceTimer);
    _userCacheDebounceTimer = null;
  }
  // F6：清理 resize debounce timer
  if (_resizeDebounceTimer) {
    clearTimeout(_resizeDebounceTimer);
    _resizeDebounceTimer = null;
  }

  // 标记组件已销毁，阻止异步回调（watch / 实时监听）继续触发接口请求
  isComponentDestroyed.value = true;
  // 释放所有持有的协同编辑锁
  const tableId = tableStore.currentTable?.id;
  const baseId = tableStore.currentTable?.baseId;
  if (tableId && baseId && collabStore.isRealtimeAvailable) {
    collabStore.releaseAllCurrentLocks(baseId, tableId);
  }
  cleanupRealtimeListeners();
  // 清理拖拽框选兜底监听（{ capture: true } 需与 add 保持一致）
  if (windowSelectionListenersBound) {
    window.removeEventListener('mouseup', onWindowMouseUpCapture, true);
    window.removeEventListener('mousedown', onWindowMouseDownCapture, true);
    windowSelectionListenersBound = false;
  }
  // 清理主从表
  disposeMasterDetail();
  document.removeEventListener('click', handleDocumentClick);
  document.removeEventListener('keydown', handleAttachmentImageKeydown);
  window.removeEventListener('resize', handleFloatingPanelWindowResize);
  // F6：remove 选项需与 add 保持一致（{ passive, capture } 对象）
  window.removeEventListener('scroll', hideTreeAddChildIconOnScroll, {
    capture: true,
  } as EventListenerOptions);
  tableContainerRef.value?.removeEventListener('wheel', hideTreeAddChildIconOnScroll, {
    capture: true,
  } as EventListenerOptions);
  tableContainerRef.value?.removeEventListener('touchmove', hideTreeAddChildIconOnScroll, {
    capture: true,
  } as EventListenerOptions);
  clearHideTreeAddChildIconTimer();
  if (addRecordCooldownTimer) {
    clearTimeout(addRecordCooldownTimer);
    addRecordCooldownTimer = null;
  }
  if (tableInstance) {
    try {
      (tableInstance as any).release();
    } catch (_e) {
      // 释放失败不影响卸载
    }
    if (tableContainerRef.value) {
      tableContainerRef.value.innerHTML = '';
    }
    tableInstance = null;
    // 表格实例已释放，同步丢弃搜索组件绑定，避免组件卸载后残留旧引用
    searchComponent.value = null;
    searchBoundTable = null;
    searchAppliedTable = null;
  }
  if (treeSearchTimer) {
    clearTimeout(treeSearchTimer);
    treeSearchTimer = null;
  }
});

defineExpose({
  selectedRows,
  openSearch,
  /** 当前勾选摘要（行选择 + 复选框选择去重合并），供插件体系只读消费 */
  getSelection: (): SelectionSummary => ({
    recordIds: [...selectedRecordIds.value],
    total: selectedRecordIds.value.length,
    selectAll:
      selectedRecordIds.value.length > 0 &&
      selectedRecordIds.value.length === sortedRecords.value.length,
    scope: "page",
  }),
  /** 选中记录的数值字段求和摘要（类 Excel 底栏），供 Base.vue 底部状态栏展示 */
  selectionSummary,
  refresh: () => {
    updateTable();
  },
});

// 附件管理器：关闭
function closeAttachmentManager() {
  attachmentManagerVisible.value = false;
  attachmentManagerField.value = null;
  attachmentManagerRecordId.value = '';
  attachmentManagerInitialValue.value = null;
  attachmentManagerOriginalRecord.value = null;
  lastAttachmentCellCoords.value = null;
}

// F6 debounce：resize 在拖动窗口边框时连续高频触发，
// 合并 150ms 内的多次回调为一次。只在浮窗显示时有实际工作。
let _resizeDebounceTimer: ReturnType<typeof setTimeout> | null = null;
const _debouncedResizeHandler = () => {
  if (_resizeDebounceTimer) clearTimeout(_resizeDebounceTimer);
  _resizeDebounceTimer = setTimeout(() => {
    _resizeDebounceTimer = null;
    if (attachmentManagerVisible.value && lastAttachmentCellCoords.value) {
      const { col, row } = lastAttachmentCellCoords.value;
      const pos = recalcFloatingPanelPosition(col, row, 380, 480);
      if (pos) attachmentManagerPosition.value = pos;
    }
  }, 150);
};

// 窗口 resize 事件 - 重新定位附件浮窗（已 debounce）
function handleFloatingPanelWindowResize() {
  _debouncedResizeHandler();
}

// 附件管理器：值变更保存
async function handleAttachmentUpdate(value: any) {
  if (!attachmentManagerRecordId.value || !attachmentManagerField.value || !props.tableId) return;
  const fieldId = attachmentManagerField.value.id;
  const originalRecord = attachmentManagerOriginalRecord.value;
  if (!originalRecord?.values) return;

  const originalValue = originalRecord.values[fieldId];
  try {
    const newValues = { ...originalRecord.values, [fieldId]: value };
    await recordService.updateRecord(attachmentManagerRecordId.value, {
      values: newValues as Record<string, CellValue>,
    });
    // 更新本地原始记录快照，避免重复保存时使用旧值
    attachmentManagerOriginalRecord.value = {
      ...originalRecord,
      values: newValues as Record<string, CellValue>,
    };
    await tableStore.refreshRecords(props.tableId);
    ElMessage.success(t("view.attachmentSaved"));
  } catch (error) {
    console.error('附件保存失败:', error);
    ElMessage.error(getApiErrorMessage(error, t("view.attachmentSaveFailed")));
    // 恢复原始值，使 AttachmentManager 重新加载为删除前的状态
    attachmentManagerInitialValue.value = originalValue;
  }
}

// 签名弹窗：SignatureField 内部完成上传后 emit modelValue，这里只更新 record + 刷新
async function handleSignatureUpdate(newValue: string | null) {
  if (!signatureDialogRecordId.value || !signatureDialogField.value || !props.tableId) return;
  const fieldId = signatureDialogField.value.id;
  const recordId = signatureDialogRecordId.value;
  const oldValue = signatureDialogValue.value;

  try {
    // 更新 record（SignatureField 已完成附件上传/删除）
    const originalRecord = signatureDialogOriginalRecord.value;
    const baseValues = originalRecord?.values || {};
    const newValues = { ...baseValues, [fieldId]: newValue as CellValue };
    await recordService.updateRecord(recordId, {
      values: newValues as Record<string, CellValue>,
    });

    // 更新状态 + 刷新缓存 + 重绘
    signatureUrlCache.delete(oldValue || '');
    signatureDialogValue.value = newValue;

    await tableStore.refreshRecords(props.tableId);
    if (tableInstance) {
      const ti = tableInstance as any;
      if (typeof ti.renderWithRecreateCells === 'function') {
        ti.renderWithRecreateCells();
      }
    }
  } catch (error) {
    console.error('签字保存失败:', error);
    ElMessage.error(t('common.saveFailed') || '签字保存失败');
  }
}

// 签名弹窗关闭（用户点关闭或取消）
function closeSignatureDialog() {
  signatureDialogVisible.value = false;
  signatureDialogField.value = null;
  signatureDialogRecordId.value = '';
  signatureDialogValue.value = null;
  signatureDialogOriginalRecord.value = null;
}

// ==================== 关联字段数据加载 ====================
// 批量加载所有可见 LINK 字段的关联记录 display_value
async function loadLinkDisplayData() {
  const linkFields = orderedVisibleFields.value.filter(f => f.type === FieldType.LINK);
  if (linkFields.length === 0) return;

  // F7-2：懒加载模式下只扫当前缓存的 records —— 避免 O(N) 全量扫 sortedRecords.value
  // smartDataSource.getCachedRecordIds() 返回 memoryCache 里非 null 的 record IDs
  // Legacy 全量灌入模式回退到全量扫（smartDataSource 可能还没初始化或缓存为空）
  let recordsToScan: typeof sortedRecords.value = sortedRecords.value;
  const cachedIds = smartDataSource?.getCachedRecordIds();
  if (smartDataSource?.hasLazySource && cachedIds && cachedIds.length > 0) {
    const idSet = new Set(cachedIds);
    recordsToScan = sortedRecords.value.filter(r => idSet.has(r.id));
  }

  // 收集所有需要加载的 (recordId, fieldId) 对
  const needsLoad: Array<{ recordId: string; fieldId: string }> = [];

  for (const record of recordsToScan) {
    for (const field of linkFields) {
      const key = `${record.id}:${field.id}`;
      // 已有缓存、或正在加载中（并发调用时避免重复请求同一批数据）则跳过
      if (linkDisplayCache[key] !== undefined || linkLoadingStates[key]) continue;
      // 字段有值（目标记录ID数组）才加载
      const rawVal = record.values?.[field.id];
      if (rawVal && Array.isArray(rawVal) && rawVal.length > 0) {
        needsLoad.push({ recordId: record.id, fieldId: field.id });
        linkLoadingStates[key] = true; // 标记加载中
        linkErrorStates[key] = '';     // 清除旧错误
      } else {
        linkDisplayCache[key] = [];    // 空缓存
      }
    }
  }

  if (needsLoad.length === 0) return;

  // 按 recordId 分组去重，通过批量接口一次取回多条记录的关联数据。
  // 树形/大表场景下逐条请求会产生成百上千个 HTTP 请求，
  // 受浏览器并发连接数限制会长时间排队，表格因此长时间空白。
  const recordIds = [...new Set(needsLoad.map(n => n.recordId))];
  const BATCH_SIZE = 100;
  const pendingByRecord = new Map<string, Array<{ fieldId: string }>>();
  for (const n of needsLoad) {
    const list = pendingByRecord.get(n.recordId) || [];
    list.push({ fieldId: n.fieldId });
    pendingByRecord.set(n.recordId, list);
  }

  try {
    for (let i = 0; i < recordIds.length; i += BATCH_SIZE) {
      const batch = recordIds.slice(i, i + BATCH_SIZE);
      let batchLinks: Record<string, RecordLinksData | undefined> = {};

      try {
        batchLinks = await linkApiService.getRecordLinksBatch(batch);
      } catch (error) {
        // 该批所有字段标记错误，继续加载后续批次
        for (const recordId of batch) {
          for (const n of pendingByRecord.get(recordId) || []) {
            const key = `${recordId}:${n.fieldId}`;
            linkErrorStates[key] = (error as Error)?.message || t('view.linkDataLoadFailed');
            linkLoadingStates[key] = false;
          }
        }
        continue;
      }

      for (const recordId of batch) {
        const linkData = batchLinks[recordId];
        // 遍历该记录下需要加载的 LINK 字段
        for (const n of pendingByRecord.get(recordId) || []) {
          const key = `${recordId}:${n.fieldId}`;
          // 反向双向关联经常只以 incoming 返回；合并两个方向并按记录 ID 去重，
          // 否则水果表反向字段拿不到显示名，单元格会退化成「关联 N 条」。
          linkDisplayCache[key] = collectLinkDisplayRecords(linkData, n.fieldId)
            .map(r => r.display_value);
          linkLoadingStates[key] = false;
        }
      }
    }
  } catch (error) {
    for (const n of needsLoad) {
      const key = `${n.recordId}:${n.fieldId}`;
      linkErrorStates[key] = t('view.linkDataLoadFailed');
      linkLoadingStates[key] = false;
    }
  }

  // 缓存更新后触发 VTable 重渲染，确保 fieldFormat 读取最新缓存
  if (needsLoad.length > 0 && tableInstance) {
    try {
      (tableInstance as any).renderWithRecreateCells();
    } catch {}
  }

  // F7-2 内存泄漏修复：每次 loadLinkDisplayData 批量写入后检查是否需要驱逐
  // 10 万行表 + LINK 字段如果不限制，cache 可达数百 MB
  _evictLinkCacheIfNeeded();
}

// ==================== 关联记录选择器事件处理 ====================
// 确认选择关联记录后保存
async function handleLinkSelectorConfirm(selectedIds: string[]) {
  if (!linkSelectorRecordId.value || !linkSelectorFieldId.value || !props.tableId) {
    linkSelectorVisible.value = false;
    return;
  }

  const recordId = linkSelectorRecordId.value;
  const fieldId = linkSelectorFieldId.value;

  try {
    await linkApiService.updateRecordLink(recordId, fieldId, {
      target_record_ids: selectedIds,
    });

    // 立即更新本地记录值，确保单元格能及时渲染新选的关联记录
    const recordIndex = tableStore.records.findIndex(r => r.id === recordId);
    if (recordIndex !== -1) {
      const existingRecord = tableStore.records[recordIndex];
      const updatedRecord: RecordEntity = {
        ...existingRecord,
        values: { ...existingRecord.values, [fieldId]: [...selectedIds] },
        updatedAt: Date.now(),
      };
      tableStore.records[recordIndex] = updatedRecord;

      // 同步更新 IndexedDB，避免刷新后数据回退
      try {
        await db.records.update(recordId, {
          values: serializeRecordValues(updatedRecord.values),
          updatedAt: updatedRecord.updatedAt,
        });
      } catch (dbError) {
        console.warn('[VTableView] 更新本地 IndexedDB 关联字段值失败:', dbError);
      }
    }

    // 刷新缓存和数据
    const cacheKey = `${recordId}:${fieldId}`;
    delete linkDisplayCache[cacheKey];
    delete linkLoadingStates[cacheKey];
    delete linkErrorStates[cacheKey];

    await tableStore.refreshRecords(props.tableId);

    // 树形视图下重新构建树（父级字段可能变化，层级需要重排）
    if (isTreeView.value) {
      await loadTreeRecords();
    }

    // 显式重新加载关联显示数据，确保新选择的记录立即显示
    await loadLinkDisplayData();
  } catch (error) {
    console.error('更新关联字段失败:', error);
    ElMessage.error(getApiErrorMessage(error, t("view.linkFieldUpdateFailed")));
  }

  linkSelectorVisible.value = false;
  // 如果是子表触发的添加关联，刷新子表
  if (subTableToolbarRecordId.value === recordId && tableInstance) {
    await refreshSubTable(recordId, subTableToolbarCol.value, subTableToolbarRow.value, tableInstance);
  }
}

function handleLinkSelectorCancel() {
  linkSelectorVisible.value = false;
  linkSelectorExcludeRecordId.value = '';
}

// ==================== 子表操作处理 ====================
// 子表添加关联记录
async function handleSubTableAddLink() {
  if (!subTableToolbarRecordId.value || !currentLinkFieldId.value) return;

  const fieldId = currentLinkFieldId.value;
  const field = fields.value.find(f => f.id === fieldId);
  if (!field) return;

  const targetTableId = (field.options?.linkedTableId || field.config?.linkedTableId || '') as string;
  if (!targetTableId) return;

  // 获取当前已关联的记录ID（用于排除）
  const recordId = subTableToolbarRecordId.value;
  const record = tableStore.records.find(r => r.id === recordId);
  const existingIds = (record?.values?.[fieldId] as string[]) || [];

  // 复用现有的 LinkRecordSelector
  linkSelectorRecordId.value = recordId;
  linkSelectorFieldId.value = fieldId;
  linkSelectorTargetTableId.value = targetTableId;
  linkSelectorDisplayFieldId.value = (field.options?.displayFieldId || '') as string;
  linkSelectorSelectedIds.value = [...existingIds];
  linkSelectorAllowMultiple.value = field.options?.relationshipType !== 'one_to_one';
  linkSelectorExcludeRecordId.value = ''; // 子表场景非自关联，无需排除
  linkSelectorLinkedRecords.value = existingIds.map(id => ({ record_id: id, display_value: '' }));
  linkSelectorVisible.value = true;
}

// 子表切换 LINK 字段
async function handleSubTableSwitchField(fieldId: string) {
  await switchLinkField(fieldId);
  // 刷新当前展开的子表
  if (subTableToolbarRecordId.value && tableInstance) {
    await refreshSubTable(subTableToolbarRecordId.value, subTableToolbarCol.value, subTableToolbarRow.value, tableInstance);
  }
}

// 子表刷新
async function handleSubTableRefresh() {
  if (!subTableToolbarRecordId.value || !tableInstance) return;
  await refreshSubTable(subTableToolbarRecordId.value, subTableToolbarCol.value, subTableToolbarRow.value, tableInstance);
  // 刷新后检查一对一关系禁用状态
  updateSubTableDisabledAdd();
}

// 子表解除关联
async function handleSubTableUnlink(targetRecordId: string) {
  if (!subTableToolbarRecordId.value || !currentLinkFieldId.value || props.readonly) return;

  try {
    await ElMessageBox.confirm(
      t("view.confirmUnlink"),
      t("view.confirmUnlinkTitle"),
      {
        confirmButtonText: t("view.confirmUnlinkBtn"),
        cancelButtonText: t("view.cancel"),
        type: 'warning',
      },
    );

    await linkApiService.deleteRecordLink(subTableToolbarRecordId.value, currentLinkFieldId.value, targetRecordId);

    // 刷新子表
    if (tableInstance) {
      await refreshSubTable(subTableToolbarRecordId.value, subTableToolbarCol.value, subTableToolbarRow.value, tableInstance);
    }

    // 更新主表 LINK 字段显示
    loadLinkDisplayData();
    updateSubTableDisabledAdd();

    ElMessage.success(t("view.linkUnlinked"));
  } catch (error) {
    if (error !== 'cancel' && error !== 'close') {
      console.error('[VTableView] 解除关联失败:', error);
      ElMessage.error(getApiErrorMessage(error, t("view.linkUnlinkFailed")));
    }
  }
}

// 更新子表添加按钮禁用状态（一对一关系且已有记录时禁用）
function updateSubTableDisabledAdd() {
  if (!currentLinkFieldId.value || !subTableToolbarRecordId.value) {
    subTableDisabledAdd.value = false;
    subTableAddDisabledReason.value = '';
    return;
  }

  const field = fields.value.find(f => f.id === currentLinkFieldId.value);
  if (!field) return;

  const relationshipType = field.options?.relationshipType || 'one_to_many';
  if (relationshipType === 'one_to_one') {
    const record = tableStore.records.find(r => r.id === subTableToolbarRecordId.value);
    const existingIds = (record?.values?.[field.id] as string[]) || [];
    if (existingIds.length >= 1) {
      subTableDisabledAdd.value = true;
      subTableAddDisabledReason.value = t('view.oneToOneLimit');
      return;
    }
  }

  subTableDisabledAdd.value = false;
  subTableAddDisabledReason.value = '';
}

// ==================== 搜索功能方法 ====================
// 确保搜索组件绑定当前存活的表格实例（表格实例销毁重建后必须重建搜索组件）
function ensureSearchComponent(): boolean {
  if (!tableInstance) return false;
  if (!searchComponent.value || searchBoundTable !== tableInstance) {
    searchComponent.value = new SearchComponent({
      table: tableInstance as any,
      autoJump: true,
    });
    searchBoundTable = tableInstance;
    // 新建的搜索组件没有结果集，next()/prev() 前需要用当前关键词重新搜索
    searchAppliedTable = null;
    // 主从表插件（MasterDetailPlugin）会强制把首列设为 tree:true，导致
    // SearchComponent 误判为树形表而走树形搜索分支：该分支遍历 table.records，
    // 而本表使用懒加载 CachedDataSource（get 回调模式），records 只有已渲染行的
    // 不完整缓存，未渲染的行永远不会被搜到；结果定位还会对假树结构执行
    // toggleHierarchyState，高亮与跳转全部错乱。
    // 主从表主行实际是平铺行（子表是展开后内嵌的独立表格），必须强制走普通
    // 的逐单元格搜索。SearchComponent 在每次 search() 时都会重新给 isTree
    // 赋值（依据 columns 里是否存在 tree 标记），因此需用访问器拦截其 setter。
    if (hasLinkFields.value && !isTreeView.value) {
      const comp = searchComponent.value as any;
      Object.defineProperty(comp, 'isTree', {
        get: () => false,
        set: () => {
          /* 保持平铺搜索模式，忽略组件内部的树形判定 */
        },
        configurable: true,
      });
    }
  }
  return true;
}

// 打开搜索弹窗（供父组件调用）
function openSearch() {
  if (!ensureSearchComponent()) return;

  searchVisible.value = true;

  // 自动聚焦输入框（需在 nextTick 后）
  nextTick(() => {
    const inputEl = document.querySelector('.vtable-search-input input') as HTMLInputElement;
    inputEl?.focus();
  });
}

/**
 * 在当前表格实例上执行一次搜索，并记录结果集与所在实例。
 * @param restoreIndex 需要恢复到的结果序号（1-based），用于表格重建后回到原位置
 */
function runSearch(restoreIndex?: number): boolean {
  const keyword = searchInput.value.trim();
  if (!keyword || !ensureSearchComponent()) return false;

  const result = searchComponent.value!.search(keyword);
  searchTotalCount.value = result.results?.length || 0;
  searchAppliedTable = tableInstance;

  if (searchTotalCount.value === 0) {
    searchResultIndex.value = 0;
    return true;
  }

  // 表格重建后恢复：前进到此前所在的第 N 个结果
  const target = Math.min(Math.max(restoreIndex ?? 1, 1), searchTotalCount.value);
  let current = result.index;
  let guard = searchTotalCount.value;
  while (current + 1 < target && guard-- > 0) {
    current = searchComponent.value!.next().index;
  }
  searchResultIndex.value = current + 1; // 显示为 1-based
  return true;
}

/**
 * 确保搜索结果集与当前表格实例匹配。
 * 表格实例被重建（树形数据刷新、分组切换、记录更新等）后结果集会丢失，
 * 直接调用 next()/prev() 会因读取空结果集抛出异常，需先重新搜索。
 */
function ensureSearchResult(): boolean {
  if (searchAppliedTable === tableInstance) return searchTotalCount.value > 0;
  return runSearch(searchResultIndex.value);
}

// 执行搜索
async function handleSearch() {
  if (treeSearchTimer) {
    clearTimeout(treeSearchTimer);
    treeSearchTimer = null;
  }

  if (!searchInput.value.trim()) {
    searchResultIndex.value = 0;
    searchTotalCount.value = 0;
    searchAppliedTable = null;
    // 树形视图：搜索词为空时重新加载完整树
    if (isTreeView.value) {
      loadTreeRecords();
    }
    return;
  }

  if (isTreeView.value) {
    // 树形视图：先按关键词加载筛选后的树（含父级上下文）并重建表格，
    // 之后再执行搜索。若顺序相反，搜索高亮会绑定在即将被销毁的旧表格实例上，
    // 高亮随重建立即消失，且 next()/prev() 会读到已失效的结果集。
    treeSearchTimer = setTimeout(async () => {
      treeSearchTimer = null;
      try {
        await loadTreeRecords();
        runSearch(1);
      } catch (error) {
        console.error('[VTableView] 树形视图搜索失败:', error);
      }
    }, 300);
    return;
  }

  if (!ensureSearchComponent()) return;

  const result = searchComponent.value!.search(searchInput.value.trim());
  searchResultIndex.value = result.index + 1; // 显示为 1-based
  searchTotalCount.value = result.results.length;
  searchAppliedTable = tableInstance;
}

// 下一个结果
function handleSearchNext() {
  if (!ensureSearchComponent()) return;
  if (!ensureSearchResult()) return;
  const result = searchComponent.value!.next();
  searchResultIndex.value = result.index + 1;
}

// 上一个结果
function handleSearchPrev() {
  if (!ensureSearchComponent()) return;
  if (!ensureSearchResult()) return;
  const result = searchComponent.value!.prev();
  searchResultIndex.value = result.index + 1;
}

// 关闭搜索
function closeSearch() {
  searchVisible.value = false;
  // 仅当搜索组件仍绑定当前表格实例时才清理高亮，避免对已 release 的旧实例操作
  if (searchComponent.value && searchBoundTable === tableInstance) {
    searchComponent.value.clear();
  }
  searchInput.value = '';
  searchResultIndex.value = 0;
  searchTotalCount.value = 0;
  searchAppliedTable = null;
  // 树形视图：关闭搜索时重新加载完整树
  if (isTreeView.value) {
    loadTreeRecords();
  }
}

// 监听记录变化，重新加载关联数据
// F7-2：不再 immediate:true —— 组件 mount 时 smartDataSource 还没 configureLazySource
// loadLinkDisplayData 会在 records.value 真正变化时被调用（streaming progress / edit / selectTable 完成）
watch(
  () => [records.value, orderedVisibleFields.value],
  () => {
    // 清空旧缓存，避免数据过时
    for (const key of Object.keys(linkDisplayCache)) {
      delete linkDisplayCache[key];
    }
    for (const key of Object.keys(linkLoadingStates)) {
      delete linkLoadingStates[key];
    }
    for (const key of Object.keys(linkErrorStates)) {
      delete linkErrorStates[key];
    }

    // F7-2：懒加载模式下等 smartDataSource 初始化完再调
    // 否则 mount 时 smartDataSource 还是 null，会走 legacy 全量扫 O(N)
    if (smartDataSource?.hasLazySource && smartDataSource.getCachedRecordIds().length === 0) {
      return; // 还没任何 batch 缓存，等 get(index) 触发 fetch 后 batchLoaded 回调会调
    }
    loadLinkDisplayData();
  },
  { deep: false }
);

// 监听分组配置变化，重新初始化表格
watch(
  () => props.groupBy,
  () => {
    if (tableInstance) {
      tableInstance.release();
      tableInstance = null as any;
    }
    nextTick(() => {
      initTable();
    });
  },
  { deep: true }
);
</script>

<template>
  <div class="vtable-view">
    <div
      ref="tableContainerRef"
      class="vtable-container"
      @contextmenu.prevent
      @mouseup="onTableMouseUp"></div>

    <!-- 树形数据加载中：首次加载/搜索重建期间表格为空，给出明确加载提示 -->
    <div
      v-if="isTreeView && treeLoading && treeRecords.length === 0"
      class="tree-loading-mask"
    >
      <el-icon class="is-loading"><Loading /></el-icon>
      <span>{{ t('common.loading') }}</span>
    </div>

    <!-- 子表工具栏（跟随子表末尾定位，放在 vtable-view 下避免被 VTable 初始化清空） -->
    <div
      v-if="subTableToolbarVisible && hasLinkFields && !isTreeView"
      class="sub-table-toolbar-container"
      :style="{ top: subTableToolbarPosition.top + 'px', right: subTableToolbarPosition.right + 'px' }"
    >
      <SubTableToolbar
        :link-fields="masterDetailLinkFields"
        :current-field-id="currentLinkFieldId"
        :readonly="props.readonly"
        :has-multiple-link-fields="hasMultipleLinkFields"
        :disabled-add="subTableDisabledAdd"
        :add-disabled-reason="subTableAddDisabledReason"
        @switch-field="handleSubTableSwitchField"
        @add-link="handleSubTableAddLink"
        @refresh="handleSubTableRefresh"
      />
    </div>

    <!-- 悬浮操作图标 -->
    <div
      v-if="actionIconVisible && selectedCell"
      class="vtable-action-icon"
      :style="{
        left: selectedCell.x + 'px',
        top: selectedCell.y + 'px',
      }"
      @click.stop="handleActionIconClick"
      @mouseenter="actionIconVisible = true"
      :title="t('view.viewRowData')"
    >
      <svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="2">
        <circle cx="11" cy="11" r="8"/>
        <line x1="21" y1="21" x2="16.65" y2="16.65"/>
        <line x1="11" y1="8" x2="11" y2="14"/>
        <line x1="8" y1="11" x2="14" y2="11"/>
      </svg>
    </div>

    <!-- 树形视图：索引列 "+" 按钮 -->
    <div
      v-if="isTreeView && treeAddChildIconVisible && treeAddChildIcon && !treeAddChildLoading"
      class="vtable-tree-add-child-btn"
      :class="{ 'is-loading': treeAddChildLoading }"
      :style="{
        left: treeAddChildIcon.x + 'px',
        top: treeAddChildIcon.y + 'px',
      }"
      @click.stop="handleTreeAddChildClick"
      @mouseenter="clearHideTreeAddChildIconTimer()"
      @mouseleave="delayHideTreeAddChildIcon()"
      :title="
        treeAddChildIcon?.recordName
          ? t('view.addChildUnderRecord', { name: treeAddChildIcon.recordName })
          : t('view.addChildCurrentRow')
      "
    >
      <svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="2.5">
        <line x1="12" y1="5" x2="12" y2="19"/>
        <line x1="5" y1="12" x2="19" y2="12"/>
      </svg>
    </div>
    
    <!-- 右键菜单 -->
    <ContextMenu
      :items="contextMenuItems"
      :x="contextMenuX"
      :y="contextMenuY"
      v-model:visible="contextMenuVisible"
    />
    
    <!-- 字段属性对话框 -->
    <FieldDialog
      v-model:visible="fieldDialogVisible"
      :edit-field-id="editingFieldId ?? undefined"
      :table-id="props.tableId"
      :fields="tableStore.fields"
      @field-created="handleFieldCreated"
      @field-updated="handleFieldUpdated"
      @field-deleted="handleFieldDeleted"
      @fields-reordered="handleFieldsReordered"
      @field-visibility-changed="handleFieldVisibilityChanged"
    />
    
    <!-- 记录详情对话框 -->
    <RecordDetailDrawer
      v-model:visible="expandDialogVisible"
      :record="expandedRecord"
      :fields="expandedFields"
      :size="drawerSize"
      :readonly="props.readonly"
      @save="handleRecordSave"
    />

    <!-- 附件管理浮动面板 -->
    <AttachmentManager
      v-if="attachmentManagerVisible && attachmentManagerField"
      :field="attachmentManagerField"
      :record-id="attachmentManagerRecordId"
      :model-value="attachmentManagerInitialValue"
      :position="attachmentManagerPosition"
      @update:model-value="handleAttachmentUpdate"
      @close="closeAttachmentManager"
    />

    <!-- 图片缩略图单击预览对话框 -->
    <el-dialog
      v-model="attachmentImagePreviewVisible"
      :title="attachmentImagePreviewName || t('view.preview')"
      width="90%"
      top="5vh"
      destroy-on-close
      class="attachment-image-preview-dialog"
    >
      <div class="attachment-image-preview-content">
        <img
          :src="attachmentImagePreviewUrl"
          class="attachment-image-preview-img"
          :alt="attachmentImagePreviewName"
        />
        <!-- 上一张/下一张导航按钮 -->
        <template v-if="attachmentImagePreviewHasNav">
          <el-tooltip :content="t('view.attachment.prevImage')" placement="top">
            <button class="image-nav-btn is-prev" type="button" @click.stop="showPrevAttachmentImage">
              <el-icon><ArrowLeft /></el-icon>
            </button>
          </el-tooltip>
          <el-tooltip :content="t('view.attachment.nextImage')" placement="top">
            <button class="image-nav-btn is-next" type="button" @click.stop="showNextAttachmentImage">
              <el-icon><ArrowRight /></el-icon>
            </button>
          </el-tooltip>
        </template>
        <span v-if="attachmentImagePreviewHasNav" class="image-counter">{{ attachmentImagePreviewIndex + 1 }} / {{ attachmentImagePreviewFiles.length }}</span>
      </div>
    </el-dialog>

    <!-- 签字弹窗（VTableView 单元格点击拦截后打开） -->
    <!-- 外层 Dialog 包 SignatureField（复用详情抽屉已验证的完整逻辑：缩略图 + 签字按钮 + 内部签字面板） -->
    <el-dialog
      v-if="signatureDialogVisible && signatureDialogField"
      :model-value="signatureDialogVisible"
      :title="signatureDialogField.name"
      width="480px"
      destroy-on-close
      @update:model-value="(v) => { if (!v) closeSignatureDialog(); }"
    >
      <SignatureField
        :model-value="signatureDialogValue"
        :field="signatureDialogField"
        :record-id="signatureDialogRecordId"
        @update:model-value="handleSignatureUpdate"
      />
    </el-dialog>

    <!-- 关联记录选择器 -->
    <LinkRecordSelector
      :visible="linkSelectorVisible"
      :target-table-id="linkSelectorTargetTableId"
      :display-field-id="linkSelectorDisplayFieldId"
      :selected-ids="linkSelectorSelectedIds"
      :linked-records="linkSelectorLinkedRecords"
      :allow-multiple="linkSelectorAllowMultiple"
      :exclude-record-id="linkSelectorExcludeRecordId"
      @confirm="handleLinkSelectorConfirm"
      @cancel="handleLinkSelectorCancel"
    />

    <!-- 加载进度提示 -->
    <LoadingProgress
      :visible="tableStore.streamingState.isLoading"
      :loaded-count="tableStore.streamingState.loadedCount"
      :total-count="tableStore.streamingState.totalCount"
      @cancel="handleCancelLoading" />

    <!-- 批量删除加载遮罩 -->
    <LoadingOverlay
      :visible="deleteLoading"
      :record-count="checkboxSelectedRows.length"
      :action-text="t('view.delete')" />

    <!-- 全局搜索弹窗 -->
    <el-dialog destroy-on-close
      v-model="searchVisible"
      :title="t('view.globalSearchTitle')"
      width="360px"
      :modal="false"
      :close-on-click-modal="false"
      draggable
      @close="closeSearch"
      class="vtable-search-dialog"
    >
      <div class="search-content">
        <el-input
          v-model="searchInput"
          :placeholder="t('view.searchPlaceholder')"
          class="vtable-search-input"
          @input="handleSearch"
          clearable
        >
          <template #prefix>
            <el-icon><Search /></el-icon>
          </template>
        </el-input>

        <div class="search-result-info" v-if="searchTotalCount > 0">
          <span>{{ searchResultIndex }} / {{ searchTotalCount }}</span>
        </div>
        <div class="search-result-info" v-else-if="searchInput">
          <span>{{ t("view.searchNoResult") }}</span>
        </div>

        <div class="search-actions">
          <el-button
            size="small"
            :disabled="searchResultIndex <= 1"
            @click="handleSearchPrev">
            {{ t("view.searchPrev") }}
          </el-button>
          <el-button
            size="small"
            :disabled="searchResultIndex >= searchTotalCount || searchTotalCount === 0"
            @click="handleSearchNext">
            {{ t("view.searchNext") }}
          </el-button>
        </div>
      </div>
    </el-dialog>
  </div>
</template>

<style lang="scss" scoped>
.vtable-view {
  position: relative;
  width: 100%;
  height: 100%;
  overflow: hidden;
}

.vtable-container {
  width: 100%;
  height: 100%;
  position: relative;
}

// 树形数据加载中遮罩：表格为空时给出明确加载提示
.tree-loading-mask {
  position: absolute;
  inset: 0;
  z-index: 60;
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 8px;
  background: var(--el-bg-color);
  color: var(--el-text-color-secondary);
  font-size: 14px;

  .el-icon {
    font-size: 20px;
    color: var(--el-color-primary);
  }
}

.vtable-action-icon {
  position: fixed;
  z-index: 1000;
  width: 28px;
  height: 28px;
  display: flex;
  align-items: center;
  justify-content: center;
  background-color: #409eff;
  color: #fff;
  border-radius: 6px;
  cursor: pointer;
  box-shadow: 0 2px 12px rgba(0, 0, 0, 0.25);
  transform: translate(-50%, -50%);
  transition: transform 0.2s ease, background-color 0.2s ease, opacity 0.2s ease;
  pointer-events: auto;
  animation: iconFadeIn 0.2s ease;

  &:hover {
    background-color: #66b1ff;
    transform: translate(-50%, -50%) scale(1.15);
  }

  &:active {
    transform: translate(-50%, -50%) scale(0.95);
  }
}

.vtable-tree-add-child-btn {
  position: fixed;
  z-index: 1000;
  width: 24px;
  height: 24px;
  display: flex;
  align-items: center;
  justify-content: center;
  background-color: #67c23a;
  color: #fff;
  border-radius: 50%;
  cursor: pointer;
  box-shadow: 0 2px 8px rgba(103, 194, 58, 0.45);
  transform: translate(-50%, -50%);
  transition: all 0.2s ease;
  pointer-events: auto;
  animation: iconFadeIn 0.15s ease;

  &:hover {
    background-color: #5daf34;
    box-shadow: 0 4px 12px rgba(103, 194, 58, 0.6);
    transform: translate(-50%, -50%) scale(1.2);
  }

  &:active {
    background-color: #4f9e2a;
    transform: translate(-50%, -50%) scale(0.9);
  }
}

@keyframes iconFadeIn {
  from {
    opacity: 0;
    transform: translate(-50%, -50%) scale(0.5);
  }
  to {
    opacity: 1;
    transform: translate(-50%, -50%) scale(1);
  }
}

// ==================== 搜索弹窗样式 ====================
.vtable-search-dialog {
  .search-content {
    display: flex;
    flex-direction: column;
    gap: 10px;
  }

  .vtable-search-input {
    width: 100%;
  }

  .search-result-info {
    text-align: center;
    color: #606266;
    font-size: 13px;
    padding: 4px 0;
  }

  .search-actions {
    display: flex;
    justify-content: center;
    gap: 8px;
  }
}

// ==================== 图片缩略图预览弹窗样式 ====================
.attachment-image-preview-content {
  display: flex;
  align-items: center;
  justify-content: center;
  min-height: 300px;
  background-color: #1a1a1a;
  padding: $spacing-lg;
}

.attachment-image-preview-img {
  max-width: 100%;
  max-height: 70vh;
  object-fit: contain;
}

.sub-table-toolbar-container {
  position: absolute;
  z-index: 1000;
  background: var(--el-bg-color);
  border-radius: 8px;
  box-shadow: 0 2px 12px rgba(0, 0, 0, 0.12);
  overflow: hidden;
  transition: top 0.1s ease-out;
}

</style>

<!-- 搜索弹窗与图片预览弹窗全局样式（el-dialog teleport 到 body，需要非 scoped 样式） -->
<style lang="scss">
// .vtable-search-dialog 就是 .el-dialog 本身（custom-class 直接添加到 el-dialog）
.vtable-search-dialog.el-dialog {
  background-color: rgba(255, 255, 255, 0.6) !important;
  backdrop-filter: blur(4px);
  -webkit-backdrop-filter: blur(4px);
}

.vtable-search-dialog .el-dialog__header {
  padding: 10px 14px;
  border-bottom: 1px solid rgba(235, 238, 245, 0.8);
  cursor: move;
  background-color: transparent;
}

.vtable-search-dialog .el-dialog__body {
  padding: 14px;
  background-color: transparent;
}

.vtable-search-dialog .el-dialog__headerbtn {
  top: 10px;
}

// 图片预览弹窗：内容区无内边距，让图片充满主体区域
.attachment-image-preview-dialog.el-dialog {
  .el-dialog__body {
    padding: 0;
  }
}

// 图片预览导航按钮与计数（弹窗 teleport 到 body，需要非 scoped 样式）
.attachment-image-preview-content {
  position: relative;

  .image-nav-btn {
    position: absolute;
    top: 50%;
    transform: translateY(-50%);
    z-index: 2;
    width: 40px;
    height: 40px;
    display: flex;
    align-items: center;
    justify-content: center;
    border: none;
    border-radius: 50%;
    background-color: rgba(255, 255, 255, 0.2);
    color: #fff;
    font-size: 20px;
    cursor: pointer;
    transition: background-color 0.2s ease;
    padding: 0;

    &:hover {
      background-color: rgba(255, 255, 255, 0.35);
    }

    &.is-prev {
      left: 24px;
    }

    &.is-next {
      right: 24px;
    }
  }

  .image-counter {
    position: absolute;
    top: 12px;
    right: 24px;
    z-index: 2;
    padding: 4px 12px;
    border-radius: 12px;
    background-color: rgba(0, 0, 0, 0.45);
    color: #fff;
    font-size: 12px;
  }
}

// 地理字段单元格编辑器（inline 模式渲染在宿主内部，需要非 scoped 样式）
.vtable-geo-editor {
  display: flex;
  flex-direction: column;
  font-size: 14px;
  line-height: 1.4;

  .vtable-geo-editor__footer {
    display: flex;
    justify-content: flex-end;
    gap: 8px;
    margin-top: 10px;
    padding-top: 10px;
    border-top: 1px solid #e4e7ed;
    flex-shrink: 0;
  }

  .vtable-geo-editor__btn {
    padding: 6px 14px;
    border: 1px solid #dcdfe6;
    border-radius: 4px;
    background: #ffffff;
    color: #606266;
    cursor: pointer;
    font-size: 13px;
    transition: all 0.2s;

    &:hover {
      color: #409eff;
      border-color: #c6e2ff;
      background: #ecf5ff;
    }

    &--primary {
      background: #409eff;
      border-color: #409eff;
      color: #ffffff;

      &:hover {
        background: #66b1ff;
        border-color: #66b1ff;
      }
    }
  }
}
</style>