<script setup lang="ts">
import { ref, watch, computed } from "vue";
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
} from "element-plus";
import type { FieldEntity, RecordEntity } from "@/db/schema";
import { FieldType, generateAutoNumber, type FieldOptions, getFieldTypeIconComponent } from "@/types/fields";
import MemberSelect from "@/components/common/MemberSelect.vue";
import { useAuthStore } from "@/stores/authStore";
import { generateId } from "@/utils/id";
import dayjs from "dayjs";
import { FormulaEngine } from "@/utils/formula/engine";
import { formatFormulaResult } from "@/utils/formula/format";
import { formatFormulaDateByConfig } from "@/utils/formula/formatFormula";
import { formatNumberField, createNumberInputFormatter, createNumberInputParser, getNumberFieldPrefix, getNumberFieldSuffix, type NumberFormatOptions } from "@/utils/numberFormat";
import { formatDateTime, formatDate } from "@/utils/timezone";
import {
  validateRequiredFields,
  getRequiredFieldErrorMessage,
  validateFieldsFormat,
  validateFieldFormat,
} from "@/utils/validation";
import type { CellValue } from "@/types";
import AttachmentField from "@/components/fields/AttachmentField.vue";
import SignatureField from "@/components/fields/SignatureField.vue";
import RichTextField from "@/components/fields/RichTextField.vue";
import DateInput from "@/components/fields/DateInput.vue";
import { useSelectOptionCreate, isAllowAddOptions } from "@/composables/useSelectOptionCreate";
import LinkField from "@/components/fields/LinkField/LinkField.vue";
import GeoField from "@/components/fields/geo/GeoField.vue";
import type { LinkedRecord, RelationshipType } from "@/types/link";

const { t } = useI18n();

interface GroupLevelInfo {
  fieldId: string;
  fieldName: string;
  value: string;
  valueId?: string;
}

const props = defineProps<{
  visible: boolean;
  fields: FieldEntity[];
  groupFieldId?: string;
  groupId?: string;
  groupName?: string;
  groupLevels?: GroupLevelInfo[];
  initialValues?: Record<string, unknown>;
  size?: string | number;
}>();

const emit = defineEmits<{
  "update:visible": [value: boolean];
  save: [values: Record<string, unknown>];
}>();

const formData = ref<Record<string, unknown>>({});
// 单行文本字段正则校验错误信息（按字段 ID 索引）
const fieldErrors = ref<Record<string, string>>({});
const isSaving = ref(false);
const newRecordId = ref(generateId());
const authStore = useAuthStore();

// 关联字段相关状态（新增模式下无记录 ID，关联数据先暂存在本地，保存后再创建关联）
const linkFieldRecords = ref<Map<string, LinkedRecord[]>>(new Map());
const editingLinkField = ref<string | null>(null);

// 获取当前用户ID
function getCurrentUserId(): string | null {
  return authStore.user?.id || null;
}

// 可见字段（用于显示，新增时不显示查找字段）
const visibleFields = computed(() => {
  return props.fields.filter(
    (f) => f.isVisible !== false && f.type !== FieldType.LOOKUP
  );
});

// 初始化表单数据
watch(
  () => props.visible,
  (isVisible) => {
    if (isVisible) {
      formData.value = {};

      // 1. 首先应用字段的默认值
      props.fields.forEach((field) => {
        if (field.defaultValue !== undefined && field.defaultValue !== null) {
          // 特殊处理日期字段的动态默认值 'now'
          if ((field.type === FieldType.DATE || field.type === FieldType.DATE_TIME) && field.defaultValue === "now") {
            // 动态计算当前日期，按字段配置的日期格式存储
            if (field.type === FieldType.DATE_TIME) {
              formData.value[field.id] = new Date().toISOString();
            } else {
              const fmt = (field.options?.dateFormat as string) || "YYYY-MM-DD";
              formData.value[field.id] = dayjs().format(fmt);
            }
          } else {
            formData.value[field.id] = field.defaultValue;
          }
        }
        // 处理成员字段的默认值配置
        // 统一使用数组格式存储成员字段值
        else if (field.type === FieldType.MEMBER) {
          const memberDefaultType = field.options?.memberDefaultType as string | undefined;
          if (memberDefaultType === 'current_user') {
            // 设置为当前用户ID（数组格式）
            const currentUserId = getCurrentUserId();
            if (currentUserId) {
              formData.value[field.id] = [currentUserId];
            }
          } else if (memberDefaultType === 'specific_user') {
            // 使用配置中存储的数组格式默认值
            const defaultValue = field.options?.defaultValue as string[] | undefined;
            if (defaultValue && defaultValue.length > 0) {
              formData.value[field.id] = defaultValue;
            }
          }
        }
      });

      // 2. 应用传入的初始值（如日历视图的日期）
      if (props.initialValues) {
        Object.keys(props.initialValues).forEach((key) => {
          formData.value[key] = props.initialValues![key];
        });
      }

      // 3. 最后应用分组信息（优先级最高）
      // 优先使用 groupLevels（多层分组）
      if (props.groupLevels && props.groupLevels.length > 0) {
        props.groupLevels.forEach((level) => {
          if (level.valueId && level.valueId !== "uncategorized") {
            formData.value[level.fieldId] = level.valueId;
          }
        });
      } else if (
        // 兼容旧版单层分组
        props.groupFieldId &&
        props.groupId &&
        props.groupId !== "uncategorized"
      ) {
        formData.value[props.groupFieldId] = props.groupId;
      }

      // 4. 关联字段初始化为数组格式，并清空本地关联记录缓存
      linkFieldRecords.value.clear();
      props.fields.forEach((field) => {
        if (field.type === FieldType.LINK) {
          const raw = formData.value[field.id];
          if (raw === null || raw === undefined) {
            formData.value[field.id] = [];
          } else if (!Array.isArray(raw)) {
            formData.value[field.id] = [String(raw)];
          }
        }
      });
    }
  },
  { immediate: true },
);

// 计算所有公式字段的值 - 使用 computed 确保响应式更新
const formulaValues = computed(() => {
  const values: Record<string, string> = {};

  // 依赖 formData.value，确保表单数据变化时重新计算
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
    // 构建当前记录对象
    const record: RecordEntity = {
      id: "temp",
      tableId: "",
      values: currentFormData as Record<string, import("@/types").CellValue>,
      createdAt: Date.now(),
      updatedAt: Date.now(),
    };

    const engine = new FormulaEngine(props.fields);
    const result = engine.calculate(record, formula);

    if (result === "#ERROR") {
      return t("record.calcError");
    }

    // 配置了日期/日期时间显示格式时，严格按配置格式化
    const dateFormatted = formatFormulaDateByConfig(result, field.options);
    if (dateFormatted !== null) return dateFormatted;

    // 根据公式类型决定格式化方式
    const resultType = FormulaEngine.inferResultType(formula);

    // 数字格式化
    if (typeof result === "number") {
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
        format: (field.options?.format as NumberFormatOptions["format"]) ?? "number",
        currencySymbol: field.options?.currencySymbol as string | undefined,
        prefix: field.options?.prefix as string | undefined,
        suffix: field.options?.suffix as string | undefined,
        thousandsSeparator: field.options?.thousandsSeparator as boolean | undefined,
      });
    }

    return formatFormulaResult(result, t('record.calcError'));
  } catch (error) {
    console.error("Add record drawer formula calculation error:", error);
    return t("record.calcError");
  }
};

// 获取字段类型对应的组件
function getFieldComponent(field: FieldEntity) {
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
    case FieldType.SINGLE_SELECT:
      return "single_select";
    case FieldType.MULTI_SELECT:
      return "multi_select";
    case FieldType.DATE:
    case FieldType.DATE_TIME:
    case FieldType.CREATED_TIME:
    case FieldType.UPDATED_TIME:
      return "date";
    case FieldType.CHECKBOX:
      return "checkbox";
    case FieldType.RATING:
      return "rating";
    case FieldType.PROGRESS:
      return "progress";
    case FieldType.ATTACHMENT:
      return "attachment";
    case FieldType.SIGNATURE:
      return "signature";
    case FieldType.MEMBER:
      return "member";
    case FieldType.AUTO_NUMBER:
      return "autoNumber";
    case FieldType.FORMULA:
      return "formula";
    case FieldType.LINK:
      return "link";
    case FieldType.GEOLOCATION:
      return "geo";
    case FieldType.LOOKUP:
      return "lookup";
    case FieldType.CREATED_BY:
    case FieldType.UPDATED_BY:
      return "readonly";
    default:
      return "text";
  }
}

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

// 获取单选/多选选项
function getSelectOptions(field: FieldEntity) {
  // 后端返回的格式是 {choices: [...]}
  const choices =
    (field.options?.choices as Array<{
      id: string;
      name: string;
      color?: string;
    }>) || [];
  return choices;
}



// 获取评分最大值
function getMaxRating(field: FieldEntity): number {
  return (field.options?.maxRating as number) ?? 5;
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

// 获取字段的自动填充值
function getAutoFilledValue(field: FieldEntity): string | undefined {
  // 优先使用 groupLevels（多层分组）
  if (props.groupLevels && props.groupLevels.length > 0) {
    const level = props.groupLevels.find((l) => l.fieldId === field.id);
    return level?.valueId;
  }
  // 兼容旧版单层分组
  return props.groupId;
}

// 获取只读字段的显示值
function getReadonlyDisplayValue(field: FieldEntity): string {
  const value = formData.value[field.id];
  if (value === null || value === undefined) return "";

  switch (field.type) {
    case FieldType.CREATED_TIME:
    case FieldType.UPDATED_TIME:
      if (typeof value === "number") {
        return formatDateTime(value);
      }
      return String(value);
    case FieldType.CREATED_BY:
    case FieldType.UPDATED_BY:
      return String(value);
    case FieldType.AUTO_NUMBER:
      return String(value);
    default:
      return String(value);
  }
}

// 获取自动编号预览值（用于新建记录时显示）
function getAutoNumberPreview(field: FieldEntity): string {
  // 如果已经有值（编辑模式），直接显示值
  const value = formData.value[field.id];
  if (value !== null && value !== undefined && value !== "") {
    return String(value);
  }

  // 新建模式：根据字段配置生成预览
  // 自动编号配置存储在 config 中
  const config = field.config as Record<string, unknown> | undefined;
  // 使用1作为序列号预览（实际序列号由后端生成）
  return generateAutoNumber(1, config as FieldOptions);
}

// 获取关联字段配置
function getLinkFieldConfig(field: FieldEntity) {
  if (field.type !== FieldType.LINK) return null;
  const config = field.config as Record<string, unknown>;
  return {
    targetTableId: config?.linkedTableId as string,
    relationshipType:
      (config?.relationshipType as RelationshipType) || "one_to_many",
    displayFieldId: config?.displayFieldId as string,
  };
}

// 获取关联字段的已选记录（用于显示标签）
function getLinkedRecords(field: FieldEntity): LinkedRecord[] {
  return linkFieldRecords.value.get(field.id) || [];
}

// 进入关联字段编辑（打开选择器）
function handleLinkFieldEdit(fieldId: string) {
  editingLinkField.value = fieldId;
}

// 退出关联字段编辑
function handleLinkFieldEditEnd() {
  editingLinkField.value = null;
}

// 关联字段选择确认（新增模式下仅暂存到本地，保存后再创建关联）
function handleLinkFieldChange(
  field: FieldEntity,
  value: string[],
  records: LinkedRecord[],
) {
  formData.value[field.id] = value;
  linkFieldRecords.value.set(field.id, records);
  editingLinkField.value = null;
}

// 移除单个关联记录（本地）
function handleLinkFieldRemove(field: FieldEntity, targetRecordId: string) {
  const currentRecords = linkFieldRecords.value.get(field.id) || [];
  linkFieldRecords.value.set(
    field.id,
    currentRecords.filter((r) => r.record_id !== targetRecordId),
  );

  const currentValue = (formData.value[field.id] as string[]) || [];
  formData.value[field.id] = currentValue.filter(
    (id) => id !== targetRecordId,
  );
}

// 保存记录
async function handleSave() {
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
    emit("save", { ...formData.value });
    ElMessage.success(t("record.added"));
    closeDrawer();
  } catch (error) {
    ElMessage.error(t("record.addFailed"));
  } finally {
    isSaving.value = false;
  }
}

// 关闭抽屉
function closeDrawer() {
  emit("update:visible", false);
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

// 处理附件上传
function handleAttachmentUpload(fieldId: string, newFiles: unknown[]) {
  // 附件已经通过 AttachmentField 组件上传到 IndexedDB
  // 这里只需要更新表单数据中的附件元数据
  // 使用 Map 去重，避免重复添加相同 ID 的文件
  const currentFiles = (formData.value[fieldId] as unknown[]) || [];
  const fileMap = new Map<string, unknown>();

  // 添加现有文件
  currentFiles.forEach((f) => {
    const file = f as { id: string };
    fileMap.set(file.id, f);
  });

  // 添加新文件（如果 ID 不存在）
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

// 获取抽屉标题
const drawerTitle = computed(() => {
  return props.groupName
    ? t("record.addToGroup", { group: props.groupName })
    : t("record.addTitle");
});
</script>

<template>
  <ElDrawer
    :model-value="visible"
    @update:model-value="$emit('update:visible', $event)"
    :title="drawerTitle"
    :size="size || '50%'"
    direction="rtl"
    :destroy-on-close="true"
    :close-on-click-modal="false"
    :modal="true"
    class="add-record-drawer">
    <div class="drawer-content">
      <ElForm label-position="top" class="record-form">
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

          <!-- 只读字段（系统字段、公式字段等） -->
          <template v-if="isReadonlyField(field)">
            <template v-if="field.type === FieldType.FORMULA">
              <div class="formula-field-wrapper">
                <ElInput
                  :model-value="formulaValues[field.id]"
                  disabled
                  :placeholder="field.name"
                  class="formula-input">
                  <template #prefix>
                    <ElIcon class="formula-icon">
                      <span class="formula-icon-text">ƒ</span>
                    </ElIcon>
                  </template>
                </ElInput>
                <div v-if="field.options?.formula" class="formula-expression">
                  <span class="formula-label">{{ t('record.formulaLabel') }}</span>
                  <code class="formula-code">{{ field.options.formula }}</code>
                </div>
              </div>
            </template>
            <template v-else-if="field.type === FieldType.AUTO_NUMBER">
              <div class="auto-number-preview">
                <span class="auto-number-value">{{ getAutoNumberPreview(field) }}</span>
                <span class="auto-number-hint">{{ t('view.formAutoGenerate') }}</span>
              </div>
            </template>
            <template v-else>
              <ElInput
                :model-value="getReadonlyDisplayValue(field)"
                disabled
                :placeholder="field.name"
                class="field-input" />
            </template>
            <span v-if="field.type !== FieldType.AUTO_NUMBER" class="auto-filled-hint">{{
              field.type === FieldType.FORMULA
                ? t('record.formulaReadonlyHint')
                : field.type === FieldType.LOOKUP
                  ? t('record.lookupReadonlyHint')
                  : t('record.systemReadonlyHint')
            }}</span>
          </template>

          <!-- 自动填充的分组字段显示为只读 -->
          <template v-else-if="isAutoFilledField(field)">
            <ElSelect
              :model-value="getAutoFilledValue(field)"
              class="field-input"
              disabled>
              <ElOption
                v-for="option in getSelectOptions(field)"
                :key="option.id"
                :label="option.name"
                :value="option.id" />
            </ElSelect>
            <span class="auto-filled-hint">{{ t('record.autoGroupedHint') }}</span>
          </template>

          <!-- 单行文本 -->
          <template v-else-if="field.type === FieldType.SINGLE_LINE_TEXT">
            <ElInput
              :model-value="String(formData[field.id] || '')"
              :placeholder="t('record.inputPlaceholder', { name: field.name })"
              :maxlength="(field.options?.maxLength as number) || undefined"
              :class="['field-input', { 'is-error': fieldErrors[field.id] }]"
              @update:model-value="(val) => handleValueChange(field.id, val)"
              @blur="validateTextFieldRegex(field)" />
            <div v-if="fieldErrors[field.id]" class="field-error-message">
              {{ fieldErrors[field.id] }}
            </div>
          </template>

          <!-- 多行文本 -->
          <template v-else-if="field.type === FieldType.LONG_TEXT">
            <div class="textarea-wrapper">
              <ElInput
                :model-value="String(formData[field.id] || '')"
                :placeholder="t('record.inputPlaceholder', { name: field.name })"
                :maxlength="(field.options?.maxLength as number) || undefined"
                type="textarea"
                :rows="3"
                resize="none"
                class="field-input"
                @update:model-value="(val) => handleValueChange(field.id, val)" />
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
            <RichTextField
              :model-value="(formData[field.id] as string) || null"
              :placeholder="t('record.inputPlaceholder', { name: field.name })"
              :max-length="(field.options?.maxLength as number) || undefined"
              class="field-input"
              @update:model-value="(val) => handleValueChange(field.id, val)" />
          </template>

          <!-- 数字类型 -->
          <template v-else-if="getFieldComponent(field) === 'number'">
            <ElInputNumber
              :model-value="Number(formData[field.id] || 0)"
              :formatter="createNumberInputFormatter(field.options as NumberFormatOptions)"
              :parser="createNumberInputParser(field.options as NumberFormatOptions)"
              :placeholder="t('record.inputPlaceholder', { name: field.name })"
              class="field-input"
              style="width: 100%"
              @update:model-value="(val) => handleValueChange(field.id, val)">
                <template #prefix v-if="getNumberFieldPrefix(field.options)">{{ getNumberFieldPrefix(field.options) }}</template>
                <template #suffix v-if="getNumberFieldSuffix(field.options)">{{ getNumberFieldSuffix(field.options) }}</template>
              </ElInputNumber>
          </template>

          <!-- 单选类型 -->
          <template v-else-if="getFieldComponent(field) === 'single_select'">
            <ElSelect
              :model-value="formData[field.id] as string | undefined"
              :placeholder="t('record.selectPlaceholder', { name: field.name })"
              class="field-input"
              clearable
              filterable
              :allow-create="isAllowAddOptions(field)"
              default-first-option
              @update:model-value="(val) => handleSingleSelectChange(field, val as string | null)">
              <ElOption
                v-for="option in getSelectOptions(field)"
                :key="option.id"
                :label="option.name"
                :value="option.id">
                <div class="select-option">
                  <span
                    class="option-color"
                    :style="{ backgroundColor: option.color || '#3370FF' }" />
                  <span>{{ option.name }}</span>
                </div>
              </ElOption>
            </ElSelect>
          </template>

          <!-- 多选类型 -->
          <template v-else-if="getFieldComponent(field) === 'multi_select'">
            <ElSelect
              :model-value="(formData[field.id] as string[]) || []"
              :placeholder="t('record.selectPlaceholder', { name: field.name })"
              class="field-input"
              multiple
              clearable
              filterable
              :allow-create="isAllowAddOptions(field)"
              default-first-option
              @update:model-value="(val) => handleMultiSelectChange(field, val as string[])">
              <ElOption
                v-for="option in getSelectOptions(field)"
                :key="option.id"
                :label="option.name"
                :value="option.id">
                <div class="select-option">
                  <span
                    class="option-color"
                    :style="{ backgroundColor: option.color || '#3370FF' }" />
                  <span>{{ option.name }}</span>
                </div>
              </ElOption>
            </ElSelect>
          </template>

          <!-- 日期类型 -->
          <template v-else-if="getFieldComponent(field) === 'date'">
            <DateInput
              :field="field"
              :model-value="(formData[field.id] as CellValue)"
              :placeholder="t('record.selectPlaceholder', { name: field.name })"
              class="field-input"
              @update:model-value="(val) => handleValueChange(field.id, val)" />
          </template>

          <!-- 复选框类型 -->
          <template v-else-if="getFieldComponent(field) === 'checkbox'">
            <ElSwitch
              :model-value="Boolean(formData[field.id])"
              @update:model-value="(val) => handleValueChange(field.id, val)" />
          </template>

          <!-- 评分类型 -->
          <template v-else-if="getFieldComponent(field) === 'rating'">
            <ElRate
              :model-value="Number(formData[field.id] || 0)"
              :max="getMaxRating(field)"
              @update:model-value="(val) => handleValueChange(field.id, val)" />
          </template>

          <!-- 进度类型 -->
          <template v-else-if="getFieldComponent(field) === 'progress'">
            <ElSlider
              :model-value="Number(formData[field.id] || 0)"
              :max="100"
              :format-tooltip="(val: number) => `${val}%`"
              @update:model-value="(val) => handleValueChange(field.id, val)" />
            <span class="progress-value">{{ formData[field.id] || 0 }}%</span>
          </template>

          <!-- 附件类型 -->
          <template v-else-if="getFieldComponent(field) === 'attachment'">
            <AttachmentField
              :model-value="formData[field.id] as CellValue"
              :field="field"
              :record-id="newRecordId"
              @update:model-value="(val) => handleValueChange(field.id, val)"
              @upload="(files) => handleAttachmentUpload(field.id, files)"
              @delete="(fileId) => handleAttachmentDelete(field.id, fileId)" />
          </template>

          <!-- 签字类型 -->
          <template v-else-if="getFieldComponent(field) === 'signature'">
            <SignatureField
              :model-value="formData[field.id] as string | null"
              :field="field"
              :record-id="newRecordId"
              @update:model-value="(val) => handleValueChange(field.id, val)" />
          </template>

          <!-- 成员类型 -->
          <template v-else-if="getFieldComponent(field) === 'member'">
            <MemberSelect
              :model-value="(formData[field.id] as string | null)"
              :placeholder="t('record.selectPlaceholder', { name: field.name })"
              :allow-multiple="false"
              class="field-input"
              @update:model-value="(val) => handleValueChange(field.id, val)" />
          </template>

          <!-- 关联类型 -->
          <template v-else-if="getFieldComponent(field) === 'link'">
            <LinkField
              :value="(formData[field.id] as string[]) || []"
              :linked-records="getLinkedRecords(field)"
              :target-table-id="getLinkFieldConfig(field)?.targetTableId"
              :display-field-id="getLinkFieldConfig(field)?.displayFieldId"
              :relationship-type="getLinkFieldConfig(field)?.relationshipType"
              :is-editing="editingLinkField === field.id"
              :readonly="false"
              :record-id="newRecordId"
              :field-id="field.id"
              :is-self-link="getLinkFieldConfig(field)?.targetTableId === field.tableId"
              @edit-start="handleLinkFieldEdit(field.id)"
              @change="(val, records) => handleLinkFieldChange(field, val, records)"
              @edit-end="handleLinkFieldEditEnd"
              @remove="(targetId) => handleLinkFieldRemove(field, targetId)" />
          </template>

          <!-- 地理位置类型 -->
          <template v-else-if="getFieldComponent(field) === 'geo'">
            <GeoField
              :model-value="(formData[field.id] as any)"
              :field="field"
              :readonly="false"
              @update:model-value="(val) => handleValueChange(field.id, val)" />
          </template>

          <!-- 默认文本类型 -->
          <template v-else>
            <ElInput
              :model-value="String(formData[field.id] || '')"
              :placeholder="t('record.inputPlaceholder', { name: field.name })"
              class="field-input"
              @update:model-value="(val) => handleValueChange(field.id, val)" />
          </template>
        </div>
      </ElForm>
    </div>

    <template #footer>
      <div class="drawer-footer">
        <ElButton @click="closeDrawer">{{ t('common.cancel') }}</ElButton>
        <ElButton type="primary" :loading="isSaving" @click="handleSave">
          {{ t('common.save') }}
        </ElButton>
      </div>
    </template>
  </ElDrawer>
</template>

<style lang="scss" scoped>
@use "@/assets/styles/variables" as *;

.drawer-content {
  padding: 0;
  height: calc(100% - 10px);
  overflow-y: auto;
}

.record-form {
  padding: 20px;
}

.form-field {
  margin-bottom: 20px;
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

.required-mark {
  color: #f56c6c;
  margin-left: 4px;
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
  display: inline-block;
  width: 12px;
  height: 12px;
  border-radius: 2px;
}

.auto-filled-hint {
  display: block;
  margin-top: 4px;
  font-size: 12px;
  color: $text-secondary;
}

.progress-value {
  margin-left: 8px;
  font-size: 14px;
  color: $text-secondary;
}

.link-hint {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 8px 12px;
  background-color: #f5f7fa;
  border-radius: 4px;
  color: $text-secondary;
  font-size: 12px;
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

.drawer-footer {
  display: flex;
  justify-content: flex-end;
  gap: 12px;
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

// 自动编号预览样式
.auto-number-preview {
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 8px 12px;
  background-color: #f5f7fa;
  border: 1px dashed #dcdfe6;
  border-radius: 4px;
  min-height: 32px;

  .auto-number-value {
    font-family: "SF Mono", Monaco, monospace;
    font-size: 14px;
    font-weight: 600;
    color: #409eff;
    letter-spacing: 0.5px;
  }

  .auto-number-hint {
    font-size: 12px;
    color: $text-secondary;
    font-style: italic;
  }
}
</style>
