<script setup lang="ts">
import { ref, watch, computed, nextTick } from "vue";
import { useI18n } from "vue-i18n";
import {
  ElDrawer,
  ElButton,
  ElForm,
  ElInput,
  ElInputNumber,
  ElSelect,
  ElOption,
  ElSwitch,
  ElMessage,
  ElRate,
  ElSlider,
  ElIcon,
  ElDialog,
  ElRadioGroup,
  ElRadio,
} from "element-plus";
import { Clock, Connection, Star } from "@element-plus/icons-vue";

const { t } = useI18n();
import { useWorkflowStore } from "@/stores";
import { useMemberStore } from "@/stores/memberStore";
import { useUserCacheStore } from "@/stores/userCacheStore";
import { getSystemFieldDisplayValue, isSystemValueType } from "@/utils/systemFields";
import { useBaseStore } from "@/stores/baseStore";
import { undoRedoManager } from "@/services/undoRedoManager";
import type { Workflow } from "@/types/workflow";
import type { RecordEntity, FieldEntity } from "@/db/schema";
import { FieldType, getFieldTypeIconComponent } from "@/types/fields";
import MemberSelect from "@/components/common/MemberSelect.vue";
import { FormulaEngine, type FormulaError } from "@/utils/formula/engine";
import { formatFormulaDateByConfig } from "@/utils/formula/formatFormula";
import { formatNumberField, createNumberInputFormatter, createNumberInputParser, getNumberFieldPrefix, getNumberFieldSuffix } from "@/utils/numberFormat";
import {
  validateRequiredFields,
  getRequiredFieldErrorMessage,
  validateFieldsFormat,
  validateFieldFormat,
} from "@/utils/validation";
import type { CellValue } from "@/types";
import { isFieldEditLocked } from "@/utils/fieldEditLock";
import AttachmentField from "@/components/fields/AttachmentField.vue";
import SignatureField from "@/components/fields/SignatureField.vue";
import DateInput from "@/components/fields/DateInput.vue";
import RecordHistoryDrawer from "./RecordHistoryDrawer.vue";
import LinkField from "@/components/fields/LinkField/LinkField.vue";
import GeoField from "@/components/fields/geo/GeoField.vue";
import SubTableInDrawer from "@/components/dialogs/SubTableInDrawer.vue";
// 插件体系：记录详情扩展点宿主
import PluginRecordBlocks from "@/components/plugins/PluginRecordBlocks.vue";
// 记录评论与 @提及
import CommentPanel from "./CommentPanel.vue";
import { useAuthStore } from "@/stores/authStore";
import type { LinkedRecord, RelationshipType } from "@/types/link";
import { linkApiService } from "@/services/api/linkApiService";
import { commentApiService } from "@/services/api/commentApiService";
import { useSelectOptionCreate, isAllowAddOptions } from "@/composables/useSelectOptionCreate";
import { formatDateTime, formatDate } from "@/utils/timezone";

interface GroupLevel {
  fieldId: string;
  valueId: string;
}

const props = defineProps<{
  visible: boolean;
  record: RecordEntity | null;
  fields: FieldEntity[];
  size?: string | number;
  readonly?: boolean;
  groupLevels?: GroupLevel[];
  groupFieldId?: string;
  groupId?: string;
}>();

const emit = defineEmits<{
  "update:visible": [value: boolean];
  save: [recordId: string, values: Record<string, unknown>];
}>();

// FluentEditor 实例管理（用于富文本字段直接集成）
const richEditorContainers = new Map<string, HTMLDivElement>();
const richEditorInstances = new Map<string, any>();

function setRichEditorRef(fieldId: string) {
  return (el: any) => {
    if (el) {
      richEditorContainers.set(fieldId, el);
    } else {
      richEditorContainers.delete(fieldId);
    }
  };
}

async function initRichEditors() {
  const richFields = visibleFields.value.filter(
    (f) => f.type === FieldType.RICH_TEXT,
  );
  if (richFields.length === 0) return;

  const [{ default: FluentEditor }] = await Promise.all([
    import("@opentiny/fluent-editor"),
    import("@opentiny/fluent-editor/style.css"),
  ]);

  for (const field of richFields) {
    const container = richEditorContainers.get(field.id);
    if (!container || container.querySelector(".ql-editor")) continue;

    const editor = new FluentEditor(container, {
      theme: "snow",
      placeholder: t("record.inputPlaceholder", { name: field.name }),
      modules: {
        toolbar: [
          ["bold", "italic", "underline", "strike"],
          [{ header: [1, 2, 3, false] }],
          [{ list: "ordered" }, { list: "bullet" }],
          [{ align: [] }],
          ["link", "image"],
          ["clean"],
        ],
      },
    });

    // 「只能编辑一次」：记录该字段已有值时，富文本编辑器设为只读
    if (isFieldLocked(field) && typeof (editor as any).enable === "function") {
      (editor as any).enable(false);
    }

    // 设置初始内容：先清除浏览器 native selection，避免 setContents 触发 MutationObserver 时
    // 因 native selection 指向旧 DOM 节点导致 normalizedToRange 崩溃
    const content = formData.value[field.id];
    if (content && typeof content === "string") {
      const delta = editor.clipboard.convert({ html: content });
      window.getSelection()?.removeAllRanges();
      editor.setContents(delta, "silent");
    }

    // 监听用户编辑，同步到 formData
    editor.on("text-change", () => {
      const html = editor.root.innerHTML;
      handleValueChange(
        field.id,
        normalizeRichHtml(html),
      );
    });

    richEditorInstances.set(field.id, editor);
  }
}

function destroyRichEditors() {
  for (const [, editor] of richEditorInstances) {
    try {
      editor.off("text-change");
    } catch {
      /* ignore */
    }
  }
  richEditorInstances.clear();
  richEditorContainers.clear();
}

// 富文本空内容判断
function normalizeRichHtml(html: string): string | null {
  if (
    !html ||
    html === "<p><br></p>" ||
    html === "<br>" ||
    html === "<div><br></div>"
  ) {
    return null;
  }
  return html;
}

// 监听抽屉可见性，初始化/销毁富文本编辑器
watch(
  () => props.visible,
  async (visible) => {
    if (visible) {
      await nextTick();
      setTimeout(() => {
        initRichEditors();
      }, 300);
    } else {
      destroyRichEditors();
    }
  },
  { immediate: true },
);

const formData = ref<Record<string, unknown>>({});
// 单行文本字段正则校验错误信息（按字段 ID 索引）
const fieldErrors = ref<Record<string, string>>({});
const isSaving = ref(false);
const historyVisible = ref(false);

// 工作流相关状态
const workflowStore = useWorkflowStore();
const memberStore = useMemberStore();
const authStore = useAuthStore();

// 评论面板所需上下文
const currentUserId = computed(
  () => (authStore as any).user?.id || (authStore as any).userId || "",
);
const commentMembers = computed(() =>
  ((memberStore.members as any) || []).map((m: any) => ({
    id: m.user?.id || m.id,
    name: m.user?.name || m.name,
    avatar: m.user?.avatar || m.avatar,
  })),
);

// 详情 / 评论页签与记录关注状态
const activeTab = ref<"detail" | "comment">("detail");
const following = ref(false);

// 打开抽屉时重置到详情页签
watch(
  () => props.visible,
  (val) => {
    if (val) {
      activeTab.value = "detail";
      following.value = false;
    }
  },
);

async function toggleFollow() {
  if (!props.record?.id) return;
  try {
    const res = await commentApiService.toggleFollow(props.record.id);
    following.value = res.following;
  } catch {
    /* 错误已由 apiClient 统一提示 */
  }
}
const userCacheStore = useUserCacheStore();

// 系统字段（创建人/更新人）用户 ID -> 名称解析
const resolveSystemUserName = (userId: string): string =>
  userCacheStore.getCachedUser(userId)?.name || userId;
const baseStore = useBaseStore();
const triggerDialogVisible = ref(false);
const triggerableWorkflows = ref<Workflow[]>([]);
const selectedWorkflowId = ref<string>("");
const triggerLoading = ref(false);

// 关联字段相关状态
const linkFieldRecords = ref<Map<string, LinkedRecord[]>>(new Map());
const linkFieldLoading = ref<Set<string>>(new Set());
const editingLinkField = ref<string | null>(null);

// 二级抽屉：子表记录详情（点击子表放大按钮触发）
// 使用独立的 RecordDetailDrawer 嵌套展示子表记录的完整字段详情
const subRecordDrawerVisible = ref(false);
const subRecordExpanded = ref<RecordEntity | null>(null);
// 子表记录详情抽屉使用的字段列表（目标表的字段）
const subRecordFields = ref<FieldEntity[]>([]);

/**
 * 处理子表放大按钮点击 - 打开子表记录详情抽屉
 * 异步获取子表（目标表）字段定义后展示二级抽屉
 */
const handleSubTableExpandRecord = async (record: RecordEntity) => {
  if (!record?.tableId) return;
  try {
    // 动态获取目标表字段定义（避免主表 fields 与子表字段混淆）
    const { masterDetailService } = await import("@/services/masterDetailService");
    const targetFields = await masterDetailService.getTargetTableFields(record.tableId);
    subRecordFields.value = targetFields as FieldEntity[];
  } catch (error) {
    console.error("[RecordDetailDrawer] 获取子表字段定义失败:", error);
    subRecordFields.value = [];
  }
  subRecordExpanded.value = record;
  subRecordDrawerVisible.value = true;
};

/**
 * 子表记录详情抽屉保存回调
 * 通过 recordApiService 直接更新目标表记录
 */
const handleSubRecordSave = async (
  recordId: string,
  values: Record<string, unknown>,
) => {
  try {
    // 撤销快照：保存前捕获子表记录旧值
    const oldValues = subRecordExpanded.value
      ? { ...subRecordExpanded.value.values }
      : null;

    const { recordApiService } = await import("@/services/api/recordApiService");
    await recordApiService.updateRecord(recordId, {
      values: values as Record<string, CellValue>,
    });
    // 清除关联缓存（关联显示值可能已变更）
    linkApiService.invalidateCacheByPattern("record_links:");
    ElMessage.success(t("common.saveSuccess"));
    subRecordDrawerVisible.value = false;
    subRecordExpanded.value = null;

    // 挂撤销/重做命令：undo 写回子表记录旧值，redo 重新提交新值
    if (oldValues) {
      undoRedoManager.push({
        label: "sub-record-update",
        undo: async () => {
          const { recordApiService } = await import("@/services/api/recordApiService");
          await recordApiService.updateRecord(recordId, {
            values: oldValues as Record<string, CellValue>,
          });
          linkApiService.invalidateCacheByPattern("record_links:");
        },
        redo: async () => {
          const { recordApiService } = await import("@/services/api/recordApiService");
          await recordApiService.updateRecord(recordId, {
            values: values as Record<string, CellValue>,
          });
          linkApiService.invalidateCacheByPattern("record_links:");
        },
      });
    }
  } catch (error) {
    console.error("[RecordDetailDrawer] 子表记录保存失败:", error);
    ElMessage.error(t("record.saveFailed"));
  }
};

// 显示变更历史
const showHistory = () => {
  historyVisible.value = true;
};

// 当前用户是否有编辑权限
const canTriggerWorkflow = computed(() => {
  return memberStore.canEdit && !props.readonly;
});

// 打开触发工作流对话框
const openTriggerDialog = async () => {
  if (!props.record) return;
  const baseId = baseStore.currentBase?.id;
  if (!baseId) {
    ElMessage.warning(t("record.baseInfoFailed"));
    return;
  }
  triggerDialogVisible.value = true;
  selectedWorkflowId.value = "";
  triggerLoading.value = true;
  try {
    const workflows = await workflowStore.loadWorkflows(baseId);
    // 可手动触发的工作流：状态为 active 且关联当前记录所在数据表或 Base 级
    triggerableWorkflows.value = workflows.filter(
      (w) =>
        w.status === "active" &&
        (!w.table_id || w.table_id === props.record?.tableId)
    );
    if (triggerableWorkflows.value.length > 0) {
      selectedWorkflowId.value = triggerableWorkflows.value[0].id;
    }
  } catch (error) {
    console.error("[RecordDetailDrawer] 加载工作流失败:", error);
  } finally {
    triggerLoading.value = false;
  }
};

// 触发选定工作流
const handleTriggerWorkflow = async () => {
  if (!props.record || !selectedWorkflowId.value) return;
  triggerLoading.value = true;
  try {
    await workflowStore.triggerWorkflow(
      props.record.tableId,
      props.record.id,
      selectedWorkflowId.value
    );
    triggerDialogVisible.value = false;
  } catch (error) {
    console.error("[RecordDetailDrawer] 触发工作流失败:", error);
  } finally {
    triggerLoading.value = false;
  }
};

const getLinkFieldConfig = (field: FieldEntity) => {
  if (field.type !== FieldType.LINK) return null;
  const config = field.config as Record<string, unknown>;
  return {
    targetTableId: config?.linkedTableId as string,
    relationshipType:
      (config?.relationshipType as RelationshipType) ||
      "one_to_many",
    displayFieldId: config?.displayFieldId as string,
  };
};

const loadLinkedRecords = async (field: FieldEntity) => {
  if (!props.record || field.type !== FieldType.LINK) return;

  const fieldId = field.id;
  const rawValue = formData.value[fieldId];
  const linkedIds = Array.isArray(rawValue)
    ? rawValue
    : rawValue
      ? [String(rawValue)]
      : [];

  console.log(
    `[RecordDetailDrawer] loadLinkedRecords: field=${field.name}, linkedIds=`,
    linkedIds
  );

  if (linkedIds.length === 0) {
    linkFieldRecords.value.set(fieldId, []);
    return;
  }

  linkFieldLoading.value.add(fieldId);
  try {
    const links = await linkApiService.getRecordLinks(props.record.id);
    console.log(`[RecordDetailDrawer] API 返回关联数据:`, links);
    
    const fieldLinks = links.outbound.find((l) => l.field_id === fieldId)
      || links.inbound.find((l) => l.field_id === fieldId);
    if (fieldLinks && fieldLinks.linked_records && fieldLinks.linked_records.length > 0) {
      linkFieldRecords.value.set(
        fieldId,
        fieldLinks.linked_records.map((r) => ({
          record_id: r.record_id,
          display_value: r.display_value,
        })),
      );
    } else {
      linkFieldRecords.value.set(
        fieldId,
        linkedIds.map((id) => ({
          record_id: id,
          display_value: id,
        })),
      );
    }
  } catch (error) {
    console.error("[RecordDetailDrawer] 加载关联记录失败:", error);
    linkFieldRecords.value.set(
      fieldId,
      linkedIds.map((id) => ({
        record_id: id,
        display_value: id,
      })),
    );
  } finally {
    linkFieldLoading.value.delete(fieldId);
  }
};

// 获取关联记录数据
const getLinkedRecords = (field: FieldEntity): LinkedRecord[] => {
  return linkFieldRecords.value.get(field.id) || [];
};

// 处理关联字段编辑
const handleLinkFieldEdit = (fieldId: string) => {
  editingLinkField.value = fieldId;
};

// 处理关联字段值更新
const handleLinkFieldChange = async (
  field: FieldEntity,
  value: string[],
  records: LinkedRecord[],
) => {
  if (!props.record) return;

  try {
    await linkApiService.updateRecordLink(props.record.id, field.id, {
      target_record_ids: value,
    });
    formData.value[field.id] = value;
    linkFieldRecords.value.set(field.id, records);
    editingLinkField.value = null;
    ElMessage.success(t("record.linkUpdated"));
  } catch (error) {
    console.error("[RecordDetailDrawer] 更新关联字段失败:", error);
    ElMessage.error(t("record.linkUpdateFailed"));
  }
};

// 处理关联字段删除单个关联
const handleLinkFieldRemove = async (
  field: FieldEntity,
  targetRecordId: string,
) => {
  if (!props.record) return;

  try {
    await linkApiService.deleteRecordLink(
      props.record.id,
      field.id,
      targetRecordId,
    );

    const currentRecords = linkFieldRecords.value.get(field.id) || [];
    const updatedRecords = currentRecords.filter(
      (r) => r.record_id !== targetRecordId,
    );
    linkFieldRecords.value.set(field.id, updatedRecords);

    const currentValue = (formData.value[field.id] as string[]) || [];
    formData.value[field.id] = currentValue.filter(
      (id) => id !== targetRecordId,
    );

    ElMessage.success(t("record.linkUnlinked"));
  } catch (error) {
    console.error("[RecordDetailDrawer] 解除关联失败:", error);
    ElMessage.error(t("record.linkUnlinkFailed"));
  }
};

// 可见字段（用于显示）
const visibleFields = computed(() => {
  return props.fields.filter((f) => f.isVisible !== false);
});

// 加载所有关联字段数据
const loadAllLinkFields = async () => {
  if (!props.record) return;

  const linkFields = visibleFields.value.filter(
    (f) => f.type === FieldType.LINK,
  );
  for (const field of linkFields) {
    await loadLinkedRecords(field);
  }
};

// 监听记录变化，初始化表单数据并加载关联数据
watch(
  () => props.record,
  (newRecord) => {
    linkFieldRecords.value.clear();
    
    if (newRecord) {
      const values = { ...newRecord.values };
      
      // 确保关联字段的值是数组格式
      props.fields.forEach((field) => {
        if (field.type === FieldType.LINK) {
          const rawValue = values[field.id];
          if (rawValue === null || rawValue === undefined) {
            values[field.id] = [];
          } else if (!Array.isArray(rawValue)) {
            values[field.id] = [String(rawValue)];
          }
        }
      });
      
      formData.value = values;
      console.log("[RecordDetailDrawer] 初始化 formData:", formData.value);
      
      // 在 formData 初始化后再加载关联数据
      loadAllLinkFields();
    } else {
      formData.value = {};
    }
  },
  { immediate: true },
);

// 计算所有公式字段的值
const formulaValues = computed(() => {
  const values: Record<string, string> = {};
  const currentFormData = formData.value;

  props.fields.forEach((field) => {
    if (field.type === FieldType.FORMULA) {
      values[field.id] = calculateFormulaValue(field, currentFormData);
    }
  });

  return values;
});

// 计算公式字段值
const calculateFormulaValue = (
  field: FieldEntity,
  currentFormData: Record<string, unknown> = formData.value,
): string => {
  const formula = field.options?.formula as string;
  if (!formula) return "";

  try {
    const currentValues = { ...props.record?.values, ...currentFormData };

    const record: RecordEntity = {
      id: props.record?.id || "temp",
      tableId: props.record?.tableId || "",
      values: currentValues as Record<string, CellValue>,
      createdAt: props.record?.createdAt || Date.now(),
      updatedAt: Date.now(),
    };

    const formulaEngine = new FormulaEngine(props.fields);
    const result = formulaEngine.calculate(record, formula);

    // 引擎返回 FormulaError 对象时透出具体失败原因（如"未找到字段: xxx"）
    if (result && typeof result === "object" && "message" in result) {
      return String((result as FormulaError).message) || "#ERROR";
    }

    // 配置了日期/日期时间显示格式时，严格按配置格式化
    const dateFormatted = formatFormulaDateByConfig(result, field.options);
    if (dateFormatted !== null) return dateFormatted;

    if (typeof result === "number") {
      // 根据公式类型决定格式化方式
      const resultType = FormulaEngine.inferResultType(formula);
      // 日期时间类型：YYYY-MM-DD HH:mm:ss
      if (resultType === "datetime") {
        return formatDateTime(result);
      }
      // 日期类型：YYYY-MM-DD
      if (resultType === "date") {
        return formatDate(result);
      }
      // 数字类型：沿用数值字段的展示格式（精度/货币/百分比/前后缀/千分位）
      return formatNumberField(result, {
        precision: (field.options?.precision as number) ?? 2,
        format: (field.options?.format as "number" | "currency" | "percent") ?? "number",
        currencySymbol: field.options?.currencySymbol as string | undefined,
        prefix: field.options?.prefix as string | undefined,
        suffix: field.options?.suffix as string | undefined,
        thousandsSeparator: field.options?.thousandsSeparator as boolean | undefined,
      });
    }
    return String(result);
  } catch (error) {
    console.error("Formula calculation error:", error);
    return "#ERROR";
  }
};

// 获取字段组件类型
const getFieldComponent = (field: FieldEntity): string => {
  switch (field.type) {
    case FieldType.SINGLE_LINE_TEXT:
    case FieldType.LONG_TEXT:
    case FieldType.RICH_TEXT:
    case FieldType.URL:
    case FieldType.EMAIL:
    case FieldType.PHONE:
      return "text";
    case FieldType.NUMBER:
      return "number";
    case FieldType.RATING:
      return "rating";
    case FieldType.SINGLE_SELECT:
      return "single_select";
    case FieldType.MULTI_SELECT:
      return "multi_select";
    case FieldType.DATE:
    case FieldType.DATE_TIME:
      return "date";
    case FieldType.CHECKBOX:
      return "checkbox";
    case FieldType.FORMULA:
      return "formula";
    case FieldType.ATTACHMENT:
      return "attachment";
    case FieldType.SIGNATURE:
      return "signature";
    case FieldType.LINK:
      return "link";
    case FieldType.GEOLOCATION:
      return "geo";
    case FieldType.PROGRESS:
    case FieldType.PERCENT:
      return "progress";
    case FieldType.AUTO_NUMBER:
      return "auto_number";
    case FieldType.MEMBER:
      return "member";
    case FieldType.LOOKUP:
      return "lookup";
    default:
      return "text";
  }
};

// 检查字段是否为只读字段（系统字段、公式字段等）
function isReadonlyField(field: FieldEntity): boolean {
  return (
    [
      FieldType.FORMULA,
      FieldType.LOOKUP,
      FieldType.CREATED_BY,
      FieldType.CREATED_TIME,
      FieldType.UPDATED_BY,
      FieldType.UPDATED_TIME,
      FieldType.AUTO_NUMBER,
    ].includes(field.type as any) || field.isSystem
  );
}

// 检查字段是否因「只能编辑一次」而锁定（记录该字段已有值时只读）
function isFieldLocked(field: FieldEntity): boolean {
  return isFieldEditLocked(
    field,
    (props.record as RecordEntity | null)?.values as Record<string, unknown> | undefined,
  );
}

// 检查字段是否已自动填充（分组字段）
function isAutoFilledField(field: FieldEntity): boolean {
  // 优先使用 groupLevels（多层分组）
  if (props.groupLevels && props.groupLevels.length > 0) {
    return props.groupLevels.some(
      (level) =>
        level.fieldId === field.id &&
        level.valueId &&
        level.valueId !== "uncategorized",
    );
  }
  // 兼容旧版单层分组
  return props.groupFieldId === field.id && props.groupId !== "uncategorized";
}

// 处理值变更
function handleValueChange(fieldId: string, value: unknown) {
  formData.value[fieldId] = value;
}

// 单选/多选：支持在填写过程中即时补充选项（issue #38）
const { resolveSingleSelectValue, resolveMultiSelectValue } = useSelectOptionCreate();

async function handleSingleSelectChange(field: FieldEntity, val: string | null) {
  const resolved = isAllowAddOptions(field)
    ? await resolveSingleSelectValue(field, val)
    : val;
  handleValueChange(field.id, resolved);
}

async function handleMultiSelectChange(field: FieldEntity, vals: string[] | null) {
  const resolved = isAllowAddOptions(field)
    ? await resolveMultiSelectValue(field, vals)
    : (vals ?? []);
  handleValueChange(field.id, resolved);
}

// 校验单行文本字段的正则（失焦时触发）
function validateTextFieldRegex(field: FieldEntity) {
  const regexPattern = (field.options?.regex as string | undefined) || "";
  if (!regexPattern) {
    // 未配置正则，清除该字段错误
    delete fieldErrors.value[field.id];
    return;
  }
  const value = formData.value[field.id];
  const result = validateFieldFormat(
    value as CellValue,
    FieldType.SINGLE_LINE_TEXT,
    field,
  );
  if (!result.valid) {
    fieldErrors.value[field.id] =
      result.error || t("view.formFormatInvalid", { name: field.name });
  } else {
    delete fieldErrors.value[field.id];
  }
}

// 获取评分最大值
function getMaxRating(field: FieldEntity): number {
  return (field.options?.maxRating as number) ?? 5;
}

// 获取日期字段只读显示值（兼容配置的日期格式：年月 / 月日）
function getDateDisplayValue(field: FieldEntity): string {
  const v = formData.value[field.id];
  if (v == null || v === "") return "-";
  if (field.type === FieldType.DATE_TIME) return formatDateTime(v as string);
  const fmt = (field.options?.dateFormat as string) || "YYYY-MM-DD";
  if (fmt === "YYYY-MM-DD") return formatDate(v as string);
  return v as string;
}

// 处理附件上传
function handleAttachmentUpload(fieldId: string, newFiles: unknown[]) {
  const currentFiles = (formData.value[fieldId] as unknown[]) || [];
  const fileMap = new Map<string, unknown>();

  currentFiles.forEach((f) => {
    const file = f as { id: string };
    fileMap.set(file.id, f);
  });

  newFiles.forEach((f) => {
    const file = f as { id: string };
    if (!fileMap.has(file.id)) {
      fileMap.set(file.id, f);
    }
  });

  formData.value[fieldId] = Array.from(fileMap.values());
}

// 处理附件删除
function handleAttachmentDelete(fieldId: string, fileId: string) {
  const currentFiles = (formData.value[fieldId] as unknown[]) || [];
  formData.value[fieldId] = currentFiles.filter(
    (f: unknown) => (f as { id: string }).id !== fileId,
  );
}

// 获取主键字段
const primaryField = computed(() => {
  return props.fields.find((f) => f.isPrimary);
});

// 获取主键值
const primaryValue = computed(() => {
  if (!primaryField.value) return "";
  return formData.value[primaryField.value.id] || "";
});

// 保存记录
async function handleSave() {
  if (!props.record) return;

  // 1. 验证必填字段
  const validation = validateRequiredFields(
    visibleFields.value,
    formData.value as Record<string, CellValue>,
  );

  if (!validation.valid) {
    const errorMessage = getRequiredFieldErrorMessage(validation.errors);
    ElMessage.error(errorMessage);
    return;
  }

  // 2. 验证字段格式（EMAIL、PHONE、URL）
  const formatErrors = validateFieldsFormat(
    visibleFields.value,
    formData.value as Record<string, CellValue>,
  );

  if (formatErrors.length > 0) {
    const errorMessage = formatErrors.map((e) => e.message).join("；");
    ElMessage.error(errorMessage);
    return;
  }

  isSaving.value = true;
  try {
    // 系统字段（创建人/创建时间/更新人/更新时间）值由记录元数据维护，不参与保存
    const systemFieldIds = new Set(
      visibleFields.value.filter((f) => isSystemValueType(f.type)).map((f) => f.id),
    );
    const payload = Object.fromEntries(
      Object.entries(formData.value).filter(([fieldId]) => !systemFieldIds.has(fieldId)),
    );
    emit("save", props.record.id, payload);
    ElMessage.success(t("record.saved"));
    // 保存成功后自动关闭抽屉
    closeDrawer();
  } catch (error) {
    console.error("Error saving record:", error);
    ElMessage.error(t("record.saveFailed"));
  } finally {
    isSaving.value = false;
  }
}

// 关闭抽屉
function closeDrawer() {
  emit("update:visible", false);
}

// 获取抽屉标题
const drawerTitle = computed(() => {
  if (primaryField.value && primaryValue.value) {
    return t("record.editWithValue", { value: primaryValue.value });
  }
  return t("record.editTitle");
});

// 计算抽屉实际宽度
// 对传入的 size 做最小值兜底，避免抽屉过窄：
// - 百分比 < 60% 时取 60%
// - 像素 < 720 时取 720
const effectiveSize = computed<string | number>(() => {
  const s = props.size;
  if (!s) return "60%";
  if (typeof s === "number") {
    return Math.max(s, 720);
  }
  if (typeof s === "string") {
    // 百分比形式：解析数值，<60% 时兜底为 60%
    if (s.endsWith("%")) {
      const pct = parseFloat(s);
      return Number.isNaN(pct) ? "60%" : `${Math.max(pct, 60)}%`;
    }
    // 像素形式：解析数值，<720 时兜底为 720
    if (s.endsWith("px")) {
      const px = parseFloat(s);
      return Number.isNaN(px) ? "60%" : `${Math.max(px, 720)}px`;
    }
  }
  return s;
});
</script>

<template>
  <el-drawer
    :model-value="visible"
    :title="drawerTitle"
    :size="effectiveSize"
    direction="rtl"
    :destroy-on-close="true"
    :close-on-click-modal="true"
    :modal="true"
    class="record-detail-drawer"
    @update:model-value="$emit('update:visible', $event)">
    <div v-if="record" class="drawer-content">
      <!-- 页签栏：详情 / 评论 + 历史 / 关注 -->
      <div class="detail-tabbar">
        <div class="detail-tabs">
          <button
            type="button"
            class="detail-tab"
            :class="{ active: activeTab === 'detail' }"
            @click="activeTab = 'detail'">
            {{ t('record.detail') }}
          </button>
          <button
            type="button"
            class="detail-tab"
            :class="{ active: activeTab === 'comment' }"
            @click="activeTab = 'comment'">
            {{ t('record.comment') }}
          </button>
        </div>
        <div class="detail-tabbar-actions">
          <el-button link class="tabbar-action" @click="showHistory">
            <el-icon><Clock /></el-icon>
            <span>{{ t('record.historyTab') }}</span>
          </el-button>
          <el-button link class="tabbar-action" @click="toggleFollow">
            <el-icon><Star /></el-icon>
            <span>{{ following ? t('comment.following') : t('comment.follow') }}</span>
          </el-button>
        </div>
      </div>

      <!-- 详情页签：字段展示 / 编辑 + 插件区块 -->
      <div v-show="activeTab === 'detail'" class="detail-pane">
      <el-form label-position="top" class="record-form">
        <div v-for="field in visibleFields" :key="field.id" class="form-field">
          <label class="field-label">
            <el-icon class="field-icon">
              <component :is="getFieldTypeIconComponent(field.type)" />
            </el-icon>
            {{ field.name }}
            <span
              v-if="
                field.isRequired &&
                !isReadonlyField(field) &&
                !isAutoFilledField(field)
              "
              class="required-mark"
              >*</span
            >
          </label>

          <!-- 系统字段（创建人/创建时间/更新人/更新时间）：只读展示记录元数据 -->
          <template v-if="isSystemValueType(field.type)">
            <el-input
              :model-value="
                getSystemFieldDisplayValue(
                  record,
                  field.type,
                  resolveSystemUserName,
                )
              "
              disabled
              class="field-input" />
          </template>

          <!-- 单行文本 -->
          <template v-else-if="field.type === FieldType.SINGLE_LINE_TEXT">
            <el-input
              :model-value="String(formData[field.id] || '')"
              @update:model-value="(val) => handleValueChange(field.id, val)"
              :placeholder="t('record.inputPlaceholder', { name: field.name })"
              :disabled="readonly || isFieldLocked(field)"
              :maxlength="(field.options?.maxLength as number) || undefined"
              :class="['field-input', { 'is-error': fieldErrors[field.id] }]"
              @blur="validateTextFieldRegex(field)" />
            <div v-if="fieldErrors[field.id]" class="field-error-message">
              {{ fieldErrors[field.id] }}
            </div>
          </template>

          <!-- 多行文本 -->
          <template v-else-if="field.type === FieldType.LONG_TEXT">
            <div class="textarea-wrapper">
              <el-input
                :model-value="String(formData[field.id] || '')"
                @update:model-value="(val) => handleValueChange(field.id, val)"
                :placeholder="t('record.inputPlaceholder', { name: field.name })"
                :disabled="readonly || isFieldLocked(field)"
                :maxlength="(field.options?.maxLength as number) || undefined"
                type="textarea"
                :rows="3"
                resize="none"
                class="field-input" />
              <div
                v-if="field.options?.maxLength"
                class="textarea-counter"
                :class="{
                  'is-warning':
                    String(formData[field.id] || '').length >=
                    (field.options.maxLength as number) * 0.9,
                  'is-error':
                    String(formData[field.id] || '').length >=
                    (field.options.maxLength as number),
                }">
                {{ String(formData[field.id] || '').length }}/{{
                  field.options.maxLength
                }}
              </div>
            </div>
          </template>

          <!-- 富文本 -->
          <template v-else-if="field.type === FieldType.RICH_TEXT">
            <div
              :ref="setRichEditorRef(field.id)"
              class="rich-editor-wrapper" />
          </template>

          <!-- 数字类型 -->
          <template v-else-if="getFieldComponent(field) === 'number'">
            <el-input-number
              :model-value="Number(formData[field.id] || 0)"
              @update:model-value="(val) => handleValueChange(field.id, val)"
              :formatter="createNumberInputFormatter(field.options)"
              :parser="createNumberInputParser(field.options)"
              :placeholder="t('record.inputPlaceholder', { name: field.name })"
              :disabled="readonly || isFieldLocked(field)"
              class="field-input"
              style="width: 100%">
                <template #prefix v-if="getNumberFieldPrefix(field.options)">{{ getNumberFieldPrefix(field.options) }}</template>
                <template #suffix v-if="getNumberFieldSuffix(field.options)">{{ getNumberFieldSuffix(field.options) }}</template>
              </el-input-number>
          </template>

          <!-- 单选类型 -->
          <template v-else-if="getFieldComponent(field) === 'single_select'">
            <el-select
              :model-value="formData[field.id] as string"
              @update:model-value="(val) => handleSingleSelectChange(field, val as string)"
              :placeholder="t('record.selectPlaceholder', { name: field.name })"
              :disabled="readonly || isFieldLocked(field)"
              filterable
              :allow-create="isAllowAddOptions(field)"
              default-first-option
              class="field-input"
              style="width: 100%">
              <el-option
                v-for="option in (field.options?.choices as any) || []"
                :key="option.id"
                :label="option.name"
                :value="option.id">
                <div class="select-option">
                  <span
                    class="option-color"
                    :style="{ backgroundColor: option.color }"></span>
                  <span>{{ option.name }}</span>
                </div>
              </el-option>
            </el-select>
          </template>

          <!-- 多选类型 -->
          <template v-else-if="getFieldComponent(field) === 'multi_select'">
            <el-select
              :model-value="(formData[field.id] as string[]) || []"
              @update:model-value="(val) => handleMultiSelectChange(field, val as string[])"
              :placeholder="t('record.selectPlaceholder', { name: field.name })"
              :disabled="readonly || isFieldLocked(field)"
              multiple
              filterable
              :allow-create="isAllowAddOptions(field)"
              default-first-option
              class="field-input"
              style="width: 100%">
              <el-option
                v-for="option in (field.options?.choices as any) || []"
                :key="option.id"
                :label="option.name"
                :value="option.id">
                <div class="select-option">
                  <span
                    class="option-color"
                    :style="{ backgroundColor: option.color }"></span>
                  <span>{{ option.name }}</span>
                </div>
              </el-option>
            </el-select>
          </template>

          <!-- 日期类型 -->
          <template v-else-if="getFieldComponent(field) === 'date'">
            <el-input
              v-if="readonly"
              :model-value="getDateDisplayValue(field)"
              disabled
              class="field-input" />
            <DateInput
              v-else
              :field="field"
              :model-value="(formData[field.id] as CellValue)"
              :placeholder="t('record.selectPlaceholder', { name: field.name })"
              :disabled="readonly || isFieldLocked(field)"
              class="field-input"
              @update:model-value="(val) => handleValueChange(field.id, val)" />
          </template>

          <!-- 复选框类型 -->
          <template v-else-if="getFieldComponent(field) === 'checkbox'">
            <el-switch
              :model-value="Boolean(formData[field.id])"
              :disabled="readonly || isFieldLocked(field)"
              @update:model-value="(val) => handleValueChange(field.id, val)" />
          </template>

          <!-- 进度字段类型 -->
          <template v-else-if="getFieldComponent(field) === 'progress'">
            <div class="progress-field">
              <el-slider
                :model-value="Number(formData[field.id] || 0)"
                :max="100"
                :disabled="readonly || isFieldLocked(field)"
                :format-tooltip="(val: number) => `${val}%`"
                @update:model-value="
                  (val) => handleValueChange(field.id, val)
                " />
              <span class="progress-value">{{ formData[field.id] || 0 }}%</span>
            </div>
          </template>

          <!-- 评分字段类型 -->
          <template v-else-if="getFieldComponent(field) === 'rating'">
            <el-rate
              :model-value="Number(formData[field.id] || 0)"
              :max="getMaxRating(field)"
              :disabled="readonly || isFieldLocked(field)"
              @update:model-value="(val) => handleValueChange(field.id, val)" />
          </template>

          <!-- 公式字段类型 -->
          <template v-else-if="getFieldComponent(field) === 'formula'">
            <div class="formula-field-wrapper">
              <el-input
                :model-value="formulaValues[field.id]"
                disabled
                :placeholder="field.name"
                class="formula-input">
                <template #prefix>
                  <el-icon class="formula-icon">
                    <span class="formula-icon-text">ƒ</span>
                  </el-icon>
                </template>
              </el-input>
              <div v-if="field.options?.formula" class="formula-expression">
                <span class="formula-label">{{ t('record.formulaLabel') }}</span>
                <code class="formula-code">{{ field.options.formula }}</code>
              </div>
            </div>
          </template>

          <!-- 附件类型 -->
          <template v-else-if="getFieldComponent(field) === 'attachment'">
            <AttachmentField
              :model-value="formData[field.id] as CellValue"
              :field="field"
              :record-id="record.id"
              :readonly="readonly || isFieldLocked(field)"
              @update:model-value="(val) => handleValueChange(field.id, val)"
              @upload="(files) => handleAttachmentUpload(field.id, files)"
              @delete="(fileId) => handleAttachmentDelete(field.id, fileId)" />
          </template>

          <!-- 签字类型 -->
          <template v-else-if="getFieldComponent(field) === 'signature'">
            <SignatureField
              :model-value="formData[field.id] as string | null"
              :field="field"
              :record-id="record?.id"
              :readonly="readonly || isFieldLocked(field)"
              @update:model-value="(val) => handleValueChange(field.id, val)" />
          </template>

          <!-- 成员类型 -->
          <template v-else-if="getFieldComponent(field) === 'member'">
            <MemberSelect
              :model-value="(formData[field.id] as string | null)"
              :placeholder="t('record.selectPlaceholder', { name: field.name })"
              :allow-multiple="false"
              :disabled="readonly || isFieldLocked(field)"
              class="field-input"
              @update:model-value="(val) => handleValueChange(field.id, val)" />
          </template>

          <!-- 关联字段类型 -->
          <template v-else-if="getFieldComponent(field) === 'link'">
            <LinkField
              :value="(formData[field.id] as string[]) || []"
              :linked-records="getLinkedRecords(field)"
              :target-table-id="getLinkFieldConfig(field)?.targetTableId"
              :display-field-id="getLinkFieldConfig(field)?.displayFieldId"
              :relationship-type="getLinkFieldConfig(field)?.relationshipType"
              :is-editing="editingLinkField === field.id"
              :readonly="readonly || isFieldLocked(field)"
              :record-id="record?.id || ''"
              :field-id="field.id"
              :is-self-link="getLinkFieldConfig(field)?.targetTableId === field.tableId"
              @edit-start="handleLinkFieldEdit(field.id)"
              @change="
                (val, records) => handleLinkFieldChange(field, val, records)
              "
              @edit-end="editingLinkField = null"
              @remove="(targetId) => handleLinkFieldRemove(field, targetId)" />

            <!-- 关联字段子表数据展示
                 与 VTableView 子表展示逻辑一致：
                 - VTable ListTable 渲染所有字段类型
                 - 异步加载子表数据，不阻塞抽屉打开
                 - 点击子表单元格显示放大按钮，点击放大按钮弹出二级抽屉详情 -->
            <SubTableInDrawer
              v-if="record?.id && getLinkFieldConfig(field)?.targetTableId"
              :record-id="record.id"
              :field-id="field.id"
              :target-table-id="getLinkFieldConfig(field)!.targetTableId"
              :readonly="readonly || isFieldLocked(field)"
              @expand-record="handleSubTableExpandRecord" />
          </template>

          <!-- 自动编号字段类型 -->
          <template v-else-if="getFieldComponent(field) === 'auto_number'">
            <div class="auto-number-display">
              <span class="auto-number-value">{{ formData[field.id] || '-' }}</span>
            </div>
          </template>

          <!-- 查找字段类型（只读显示） -->
          <template v-else-if="getFieldComponent(field) === 'lookup'">
            <el-input
              :model-value="String(formData[field.id] || '')"
              disabled
              :placeholder="field.name"
              class="field-input" />
          </template>

          <!-- 地理位置类型 -->
          <template v-else-if="getFieldComponent(field) === 'geo'">
            <GeoField
              :model-value="(formData[field.id] as any)"
              :field="field"
              :readonly="readonly || isFieldLocked(field)"
              @update:model-value="(val) => handleValueChange(field.id, val)" />
          </template>

          <!-- 默认文本类型（URL、EMAIL、PHONE 等） -->
          <template v-else>
            <el-input
              :model-value="String(formData[field.id] || '')"
              @update:model-value="(val) => handleValueChange(field.id, val)"
              :placeholder="t('record.inputPlaceholder', { name: field.name })"
              :disabled="readonly || isFieldLocked(field)"
              :maxlength="(field.options?.maxLength as number) || undefined"
              class="field-input" />
          </template>
        </div>
      </el-form>

      <!-- 插件扩展点：记录详情区块（有效启用的 UI 插件声明式注册） -->
      <PluginRecordBlocks
        v-if="record"
        :record-id="record.id"
        :table-id="record.tableId" />
      </div>

      <!-- 评论页签：记录评论与 @提及 -->
      <div v-show="activeTab === 'comment'" class="comment-pane">
        <CommentPanel
          v-if="record?.id"
          :record-id="record.id"
          :members="commentMembers"
          :current-user-id="currentUserId"
          :readonly="readonly" />
      </div>
    </div>

    <template #footer>
      <div class="drawer-footer">
        <div class="footer-left">
          <el-button
            v-if="record?.id && canTriggerWorkflow"
            :icon="Connection"
            circle disabled
            style="display: none;"
            :title="t('record.triggerWorkflow')"
            @click="openTriggerDialog" />
        </div>
        <div class="footer-right">
          <el-button @click="closeDrawer">{{ t('common.close') }}</el-button>
          <el-button
            v-if="!readonly"
            type="primary"
            :loading="isSaving"
            @click="handleSave">
            {{ t('common.save') }}
          </el-button>
        </div>
      </div>
    </template>
  </el-drawer>

  <!-- 二级抽屉：子表记录详情
       点击子表放大按钮触发，使用目标表的字段定义展示子表记录详情
       使用 v-if 控制挂载，避免 RecordDetailDrawer 递归自引用导致无限递归栈溢出：
       每一层仅在用户点击放大按钮时才挂载下一层，挂载时下一层 v-if=false 不再递归 -->
  <RecordDetailDrawer
    v-if="subRecordDrawerVisible"
    v-model:visible="subRecordDrawerVisible"
    :record="subRecordExpanded"
    :fields="subRecordFields"
    :size="effectiveSize"
    :readonly="readonly"
    @save="handleSubRecordSave" />

  <!-- 变更历史抽屉 -->
  <RecordHistoryDrawer
    v-model="historyVisible"
    :record-id="record?.id"
    :fields="(fields as any)" />

  <!-- 触发工作流对话框 -->
  <ElDialog
    v-model="triggerDialogVisible"
    :title="t('record.triggerWorkflow')"
    width="400px"
    :close-on-click-modal="false">
    <div v-loading="triggerLoading">
      <p v-if="triggerableWorkflows.length === 0" class="workflow-empty">
        {{ t('record.noTriggerableWorkflow') }}
      </p>
      <ElRadioGroup v-else v-model="selectedWorkflowId" class="workflow-radio-group">
        <ElRadio
          v-for="workflow in triggerableWorkflows"
          :key="workflow.id"
          :label="workflow.id"
          :value="workflow.id">
          {{ workflow.name }}
        </ElRadio>
      </ElRadioGroup>
    </div>
    <template #footer>
      <el-button @click="triggerDialogVisible = false">{{ t('common.cancel') }}</el-button>
      <el-button
        type="primary"
        :disabled="!selectedWorkflowId"
        :loading="triggerLoading"
        @click="handleTriggerWorkflow">
        {{ t('record.trigger') }}
      </el-button>
    </template>
  </ElDialog>
</template>

<style lang="scss" scoped>
@use "@/assets/styles/variables" as *;

.drawer-content {
  padding: 0;
  height: calc(100% - 10px);
  overflow-y: auto;
}

// 页签栏：详情 / 评论 + 历史 / 关注
.detail-tabbar {
  position: sticky;
  top: 0;
  z-index: 5;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 0 16px;
  background: var(--el-bg-color);
  border-bottom: 1px solid var(--el-border-color-lighter);
}

.detail-tabs {
  display: flex;
  align-items: center;
  gap: 4px;
}

.detail-tab {
  appearance: none;
  border: none;
  background: transparent;
  cursor: pointer;
  padding: 14px 12px;
  font-size: 14px;
  line-height: 1;
  color: var(--el-text-color-regular);
  border-bottom: 2px solid transparent;
  transition: color 0.2s, border-color 0.2s;

  &:hover {
    color: var(--el-color-primary);
  }

  &.active {
    color: var(--el-color-primary);
    border-bottom-color: var(--el-color-primary);
    font-weight: 600;
  }
}

.detail-tabbar-actions {
  display: flex;
  align-items: center;
  gap: 4px;
}

.tabbar-action {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  font-size: 13px;
}

.detail-pane {
  min-height: 100%;
}

.comment-pane {
  padding: 12px 20px 20px;
}

.record-form {
  padding: 20px;
}

.form-field {
  margin-bottom: 20px;
}

.required-mark {
  color: #f56c6c;
  margin-left: 4px;
}

.field-label {
  display: flex;
  align-items: center;
  gap: 6px;
  margin-bottom: 8px;
  font-size: 14px;
  font-weight: 500;
  color: $text-primary;

  .field-icon {
    color: $text-secondary;
    font-size: 16px;
  }
}

.field-input {
  width: 100%;
}

// 单行文本字段正则校验错误样式
.field-error-message {
  font-size: 12px;
  color: #f56c6c;
  margin-top: 4px;
  line-height: 1.4;
}

// 校验失败时输入框显示红色边框
:deep(.is-error.el-input__wrapper),
:deep(.el-input.is-error .el-input__wrapper) {
  box-shadow: 0 0 0 1px #f56c6c inset;
}

.select-option {
  display: flex;
  align-items: center;
  gap: 8px;
}

.option-color {
  width: 12px;
  height: 12px;
  border-radius: 2px;
}

.formula-field-wrapper {
  width: 100%;

  .formula-input {
    :deep(.el-input__wrapper) {
      background-color: #f5f7fa;

      .el-input__inner {
        color: $text-primary;
        font-family: "SF Mono", Monaco, "Courier New", monospace;
        font-weight: 500;
      }
    }

    .formula-icon {
      color: $primary-color;
      font-size: 16px;
      display: flex;
      align-items: center;
      justify-content: center;

      .formula-icon-text {
        font-family: "Times New Roman", serif;
        font-style: italic;
        font-weight: bold;
        font-size: 14px;
      }
    }
  }

  .formula-expression {
    margin-top: 6px;
    padding: 6px 10px;
    background-color: #f5f7fa;
    border-radius: 4px;
    border-left: 3px solid $primary-color;
    display: flex;
    align-items: center;
    gap: 8px;

    .formula-label {
      font-size: 12px;
      color: $text-secondary;
      font-weight: 500;
      white-space: nowrap;
    }

    .formula-code {
      font-family: "SF Mono", Monaco, "Courier New", monospace;
      font-size: 12px;
      color: $text-primary;
      background-color: #e4e7ed;
      padding: 2px 6px;
      border-radius: 3px;
      word-break: break-all;
    }
  }
}

.progress-field {
  display: flex;
  align-items: center;
  gap: $spacing-sm;

  .el-slider {
    flex: 1;
  }

  .progress-value {
    font-size: $font-size-sm;
    color: $text-secondary;
    min-width: 40px;
    text-align: right;
  }
}

.drawer-footer {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 12px;

  .footer-left {
    display: flex;
    gap: 12px;
  }

  .footer-right {
    display: flex;
    gap: 12px;
  }
}

.workflow-empty {
  text-align: center;
  color: $text-secondary;
  padding: 16px 0;
}

.workflow-radio-group {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

// 自动编号字段样式
.auto-number-display {
  padding: 8px 12px;
  background-color: #f5f7fa;
  border: 1px dashed #dcdfe6;
  border-radius: 4px;
  min-height: 32px;
  display: flex;
  align-items: center;

  .auto-number-value {
    font-family: "SF Mono", Monaco, monospace;
    font-size: 14px;
    font-weight: 600;
    color: #409eff;
    letter-spacing: 0.5px;
  }
}

// 多行文本计数器样式
.textarea-wrapper {
  position: relative;

  .textarea-counter {
    position: absolute;
    bottom: 8px;
    right: 12px;
    font-size: 12px;
    color: #606266;
    background: rgba(255, 255, 255, 0.9);
    padding: 2px 6px;
    border-radius: 4px;
    pointer-events: none;
    transition: all 0.2s ease;

    &.is-warning {
      color: #e6a23c;
      background: rgba(230, 162, 60, 0.1);
    }

    &.is-error {
      color: #f56c6c;
      background: rgba(245, 108, 108, 0.1);
      font-weight: 500;
    }
  }

  :deep(.el-textarea__inner) {
    padding-bottom: 28px;
  }
}

// 富文本编辑器样式
.rich-editor-wrapper {
  border: 1px solid $border-color;
  border-radius: $border-radius-md;
  background-color: white;
  overflow: hidden;
  transition: all 0.2s;

  :deep(.ql-toolbar) {
    border: none;
    border-bottom: 1px solid $border-color;
    background-color: #f5f7fa;
    border-radius: $border-radius-md $border-radius-md 0 0;
    padding: $spacing-sm;
  }

  :deep(.ql-container) {
    border: none;
    font-size: 14px;
  }

  :deep(.ql-editor) {
    min-height: 120px;
    max-height: 300px;
    line-height: 1.6;
  }
}
</style>
