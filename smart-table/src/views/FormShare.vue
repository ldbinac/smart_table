<script setup lang="ts">
import { ref, computed, onMounted } from "vue";
import { useRoute, useRouter } from "vue-router";
import { useI18n } from "vue-i18n";
import { ElMessage, ElLoading } from "element-plus";
import type { FieldEntity } from "@/db/schema";
import { FieldType, type CellValue, type FieldTypeValue, getFieldTypeIconComponent } from "@/types";
import {
  formShareApi,
  type FormFieldSchema,
} from "@/api/formShare";
import { useAuthStore } from "@/stores/authStore";
import { generateId } from "@/utils/id";
import dayjs from "dayjs";
import AttachmentField from "@/components/fields/AttachmentField.vue";
import SignatureField from "@/components/fields/SignatureField.vue";
import RichTextField from "@/components/fields/RichTextField.vue";
import LinkField from "@/components/fields/LinkField/LinkField.vue";
import GeoField from "@/components/fields/geo/GeoField.vue";
import type { LinkedRecord, RelationshipType } from "@/types/link";
import DateInput from "@/components/fields/DateInput.vue";
import { normalizeFieldType, type FieldOptions } from "@/types/fields";
import { Search as SearchIcon } from '@element-plus/icons-vue';
import { useDebounceFn } from '@vueuse/core';
import { FormulaEngine } from "@/utils/formula";
import { formatFormulaResult } from "@/utils/formula/format";
import { formatNumberField, createNumberInputFormatter, createNumberInputParser, getNumberFieldPrefix, getNumberFieldSuffix } from "@/utils/numberFormat";
import { stripHtml } from "@/utils/helpers";
import type { RecordEntity } from "@/db/schema";

const route = useRoute();
const router = useRouter();
const { t } = useI18n();
const authStore = useAuthStore();

// 加载状态
const isLoading = ref(true);
const loadError = ref("");

// 表单数据
const shareToken = ref("");
const tableId = ref("");
const tableName = ref("");
const fields = ref<FormFieldSchema[]>([]);
const formValues = ref<Record<string, CellValue>>({});
const formErrors = ref<Record<string, string>>({});
const isSubmitting = ref(false);
const submitSuccess = ref(false);
const newRecordId = ref(generateId());

// 关联字段本地状态（新增模式下关联数据先暂存，提交后再建立关联）
const linkFieldRecords = ref<Map<string, LinkedRecord[]>>(new Map());
const editingLinkField = ref<string | null>(null);

// 验证码
const captchaCode = ref("");
const captchaImage = ref("");

// 成员搜索状态（用于成员字段）
interface MemberOption {
  id: string;
  name: string;
  email: string;
  avatar?: string;
}
const memberSearchResults = ref<Record<string, MemberOption[]>>({});
const memberLoading = ref<Record<string, boolean>>({});

// 防抖函数缓存（避免每次渲染创建新函数导致死循环）
const debounceCache = new Map<string, (query: string) => void>();

// 获取或创建字段的防抖搜索函数
function getDebouncedSearch(fieldId: string): (query: string) => void {
  if (!debounceCache.has(fieldId)) {
    const debouncedFn = useDebounceFn(async (query: string) => {
      console.log('[FormShare] Searching members for field:', fieldId, 'query:', query);
      
      if (!query.trim() || !shareToken.value) {
        memberSearchResults.value[fieldId] = [];
        return;
      }
      
      memberLoading.value[fieldId] = true;
      try {
        const response = await formShareApi.searchMembers(shareToken.value, query.trim());
        console.log('[FormShare] Search results:', response);
        memberSearchResults.value[fieldId] = response.users.map((user: any) => ({
          id: user.id,
          name: user.name,
          email: user.email,
          avatar: user.avatar,
        }));
      } catch (error) {
        console.error('[FormShare] Search members failed:', error);
        memberSearchResults.value[fieldId] = [];
      } finally {
        memberLoading.value[fieldId] = false;
      }
    }, 300);
    
    debounceCache.set(fieldId, debouncedFn);
  }
  
  return debounceCache.get(fieldId)!;
}

// 表单配置
const formConfig = ref({
  title: t("view.formDefaultTitle"),
  description: "",
  submitButtonText: t("view.formSubmit"),
  successMessage: t("view.formSuccessMessage"),
  requireCaptcha: false,
  columns: 1,
});

// 可见字段（根据表单配置和表格配置综合判断）
const visibleFields = computed(() => {
  const systemFieldTypes: string[] = [
    FieldType.CREATED_BY,
    FieldType.CREATED_TIME,
    FieldType.UPDATED_BY,
    FieldType.UPDATED_TIME,
    FieldType.AUTO_NUMBER,
  ];

  // 过滤掉系统字段
  return fields.value.filter(
    (f) => !systemFieldTypes.includes(f.type as FieldTypeValue),
  );
});

// 每行显示字段数（1-4）
const effectiveColumns = computed(() => {
  const c = Math.round(Number(formConfig.value.columns) || 1);
  return Math.min(4, Math.max(1, c));
});

const isMultiColumn = computed(() => effectiveColumns.value > 1);

// 以下字段类型内容较宽，自动占满整行，避免多列布局下显示拥挤
function isFullWidthField(field: FormFieldSchema): boolean {
  return (
    field.type === FieldType.LONG_TEXT ||
    field.type === FieldType.RICH_TEXT ||
    field.type === FieldType.ATTACHMENT ||
    field.type === FieldType.LINK
  );
}

// ==================== 关联字段（LINK）交互 ====================
function getLinkFieldConfig(field: FormFieldSchema) {
  if (field.type !== FieldType.LINK) return null;
  const config = (field.config || {}) as Record<string, unknown>;
  return {
    targetTableId: config.linkedTableId as string,
    relationshipType: (config.relationshipType as RelationshipType) || "one_to_many",
    displayFieldId: config.displayFieldId as string,
    isSelfLink: config.linkedTableId === tableId.value,
  };
}

function getLinkedRecords(field: FormFieldSchema): LinkedRecord[] {
  return linkFieldRecords.value.get(field.id) || [];
}

function handleLinkFieldEdit(fieldId: string) {
  editingLinkField.value = fieldId;
}

function handleLinkFieldEditEnd() {
  editingLinkField.value = null;
}

function handleLinkFieldChange(
  field: FormFieldSchema,
  value: string[],
  records: LinkedRecord[],
) {
  formValues.value[field.id] = value as CellValue;
  linkFieldRecords.value.set(field.id, records);
  editingLinkField.value = null;
}

function handleLinkFieldRemove(field: FormFieldSchema, targetRecordId: string) {
  const currentRecords = linkFieldRecords.value.get(field.id) || [];
  linkFieldRecords.value.set(
    field.id,
    currentRecords.filter((r) => r.record_id !== targetRecordId),
  );
  const currentValue = (formValues.value[field.id] as string[]) || [];
  formValues.value[field.id] = currentValue.filter(
    (id) => id !== targetRecordId,
  ) as CellValue;
}

// 页面加载时获取表单数据
onMounted(async () => {
  const token = route.params.token as string;

  if (!token) {
    loadError.value = t("view.formInvalidLink");
    isLoading.value = false;
    return;
  }

  shareToken.value = token;

  try {
    await loadFormData(token);
  } catch (error) {
    console.error("加载表单失败:", error);
    loadError.value = t("view.formLoadFailedRetry");
  } finally {
    isLoading.value = false;
  }
});

// 加载表单数据
async function loadFormData(token: string) {
  console.log("[FormShare] Loading form data for token:", token);

  try {
    // 1. 先验证表单分享是否有效
    const validation = await formShareApi.validateFormShare(token);
    console.log("[FormShare] Form validation:", validation);

    if (!validation.valid) {
      loadError.value = t("view.formShareInvalidOrExpired");
      return;
    }

    // 未开启匿名提交且用户未登录时，先跳转登录页（登录后跳回本表单）
    if (!validation.allow_anonymous && !authStore.isAuthenticated) {
      router.replace({
        path: "/login",
        query: { redirect: route.fullPath },
      });
      return;
    }

    // 2. 获取表单结构
    const schema = await formShareApi.getFormSchema(token);
    console.log("[FormShare] Form schema:", schema);

    tableId.value = schema.table_id;
    tableName.value = schema.table_name;
    // 将后端字段类型归一化为前端类型（与表单视图一致）。
    // 后端存储的是 'link_to_record' 等，而前端 FormFieldSchema 使用 'link'，
    // 否则关联字段会因类型不匹配走到“不支持的字段类型”分支而无法正常操作。
    fields.value = (schema.fields || []).map((f: any) => ({
      ...f,
      type: normalizeFieldType(f.type),
    }));

    // 加载表单配置
    formConfig.value = {
      title: schema.form_title || t("view.formDefaultTitle"),
      description: schema.form_description || "",
      submitButtonText: schema.submit_button_text || t("view.formSubmit"),
      successMessage: schema.success_message || t("view.formSuccessMessage"),
      requireCaptcha: schema.require_captcha || false,
      columns: schema.columns ?? 1,
    };

    // 如果需要验证码，加载验证码
    if (schema.require_captcha) {
      await refreshCaptcha();
    }

    // 初始化表单值
    resetForm();
  } catch (error: any) {
    console.error("[FormShare] Error loading form data:", error);
    if (error.response?.status === 404) {
      loadError.value = t("view.formShareNotFound");
    } else if (error.response?.status === 403) {
      loadError.value = t("view.formShareReachedLimit");
    } else {
      loadError.value = t("view.formLoadFailedRetry");
    }
    throw error;
  }
}

// 刷新验证码
async function refreshCaptcha() {
  if (!shareToken.value) return;

  try {
    const result = await formShareApi.getCaptcha(shareToken.value);
    captchaImage.value = result.image;
  } catch (error) {
    console.error("[FormShare] 获取验证码失败:", error);
    ElMessage.error(t("view.captchaFetchFailed"));
  }
}

// 验证字段
function validateField(
  field: FormFieldSchema,
  value: CellValue,
): string | null {
  if (
    field.required &&
    (value === null || value === undefined || value === "" || value === false ||
      (Array.isArray(value) && value.length === 0))
  ) {
    return t("view.formIsRequired", { name: field.name });
  }

  if (value === null || value === undefined || value === "") {
    return null;
  }

  // 单行文本字段正则校验
  if (field.type === FieldType.SINGLE_LINE_TEXT) {
    const regexPattern = (field.config?.regex as string | undefined) || "";
    if (regexPattern) {
      try {
        const regex = new RegExp(regexPattern);
        if (!regex.test(String(value))) {
          return (
            (field.config?.regexMessage as string | undefined) ||
            t("view.formFormatInvalid", { name: field.name })
          );
        }
      } catch {
        // 非法正则，放行
      }
    }
  }

  switch (field.type) {
    case FieldType.EMAIL:
      if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(String(value))) {
        return t("view.formInvalidEmail");
      }
      break;
    case FieldType.PHONE:
      if (!/^1[3-9]\d{9}$/.test(String(value))) {
        return t("view.formInvalidPhone");
      }
      break;
    case FieldType.URL:
      try {
        new URL(String(value));
      } catch {
        return t("view.formInvalidUrl");
      }
      break;
    case FieldType.NUMBER:
    case FieldType.RATING:
    case FieldType.PERCENT:
    case FieldType.CURRENCY:
      if (typeof value === "number" || !isNaN(Number(value))) {
        const numValue = Number(value);
        const config = field.config || {};
        if (config.min !== undefined && numValue < Number(config.min)) {
          return t("view.formCannotLessThan", {
            name: field.name,
            min: String(config.min),
          });
        }
        if (config.max !== undefined && numValue > Number(config.max)) {
          return t("view.formCannotGreaterThan", {
            name: field.name,
            max: String(config.max),
          });
        }
      }
      break;
    case FieldType.SINGLE_LINE_TEXT:
    case FieldType.LONG_TEXT:
    case FieldType.RICH_TEXT:
    case FieldType.MULTI_SELECT: {
      // 文本类字段长度校验（多行/富文本/多选合并到此处统一处理）
      const config = field.config || {};
      if (
        field.type === FieldType.MULTI_SELECT &&
        Array.isArray(value)
      ) {
        const minLength = config.minLength as number | undefined;
        if (minLength !== undefined && value.length < Number(minLength)) {
          return t("view.formAtLeastItems", {
            name: field.name,
            count: minLength,
          });
        }
        const maxLength = config.maxLength as number | undefined;
        if (maxLength !== undefined && value.length > Number(maxLength)) {
          return t("view.formAtMostItems", {
            name: field.name,
            count: maxLength,
          });
        }
        break;
      }
      // 富文本存储的是 HTML，需按纯文本长度进行字数限制校验，
      // 否则带样式标签时 HTML 字符数会远多于可见文字数，导致提前超限。
      const strValue =
        field.type === FieldType.RICH_TEXT
          ? stripHtml(String(value))
          : String(value);
      const minLength = config.minLength as number | undefined;
      if (minLength !== undefined && strValue.length < Number(minLength)) {
        return t("view.formAtLeastChars", {
          name: field.name,
          count: minLength,
        });
      }
      const maxLength = config.maxLength as number | undefined;
      if (maxLength !== undefined && strValue.length > Number(maxLength)) {
        return t("view.formAtMostChars", {
          name: field.name,
          count: maxLength,
        });
      }
      break;
    }
  }

  // 自定义验证规则（与表单视图一致，支持 options.validation.pattern）
  const validation = field.config?.validation as
    | { pattern?: string; message?: string }
    | undefined;
  if (validation?.pattern) {
    try {
      const pattern = new RegExp(validation.pattern);
      if (!pattern.test(String(value))) {
        return validation.message || t("view.formFormatInvalid", { name: field.name });
      }
    } catch {
      // 非法正则，放行
    }
  }

  return null;
}

// 处理字段值变化
function handleFieldChange(fieldId: string, value: CellValue) {
  formValues.value[fieldId] = value;

  const field = fields.value.find((f) => f.id === fieldId);
  if (field) {
    const error = validateField(field, value);
    if (error) {
      formErrors.value[fieldId] = error;
    } else {
      delete formErrors.value[fieldId];
    }
  }
}

// 提交表单
async function handleSubmit() {
  formErrors.value = {};

  visibleFields.value.forEach((field) => {
    const error = validateField(field, formValues.value[field.id]);
    if (error) {
      formErrors.value[field.id] = error;
    }
  });

  if (Object.keys(formErrors.value).length > 0) {
    const firstError = Object.values(formErrors.value)[0];
    ElMessage.error(firstError);
    return;
  }

  if (!shareToken.value) {
    ElMessage.error(t("view.formConfigError"));
    return;
  }

  // 验证验证码
  if (formConfig.value.requireCaptcha && !captchaCode.value) {
    ElMessage.error(t("view.formEnterCaptcha"));
    return;
  }

  isSubmitting.value = true;

  try {
    // 公式字段为只读自动计算，不纳入提交数据
    const formulaFieldIds = new Set(
      fields.value
        .filter((f) => getFieldType(f) === FieldType.FORMULA)
        .map((f) => f.id)
    );
    const submitValues: Record<string, CellValue> = {};
    for (const [fieldId, val] of Object.entries(formValues.value)) {
      if (formulaFieldIds.has(fieldId)) continue;
      submitValues[fieldId] = val as CellValue;
    }

    const submitData: any = {
      values: submitValues,
    };

    // 如果需要验证码，添加验证码
    if (formConfig.value.requireCaptcha) {
      submitData.captcha = captchaCode.value;
    }

    await formShareApi.submitForm(shareToken.value, submitData);

    submitSuccess.value = true;
    ElMessage.success(formConfig.value.successMessage);
  } catch (error: any) {
    console.error("提交表单失败:", error);

    // 处理验证错误
    if (error.response?.status === 400 && error.response?.data?.details) {
      const details = error.response.data.details;
      Object.entries(details).forEach(([fieldId, message]) => {
        formErrors.value[fieldId] = message as string;
      });
      // 显示详细的验证错误信息
      const errorMessages = Object.values(details).join("；");
      ElMessage.error(errorMessages || t("view.formDataValidationFailed"));
    } else {
      // 兼容没有 details 的情况：后端错误统一放在 error 字段，部分接口用 message 字段
      const errorMessage =
        error.response?.data?.error ||
        error.response?.data?.message ||
        t("view.submitFailedRetry");
      ElMessage.error(errorMessage);
    }

    // 刷新验证码
    if (formConfig.value.requireCaptcha) {
      await refreshCaptcha();
      captchaCode.value = "";
    }
  } finally {
    isSubmitting.value = false;
  }
}

// 重置表单
function resetForm() {
  // 重置提交成功状态，显示表单
  submitSuccess.value = false;

  formValues.value = {};
  formErrors.value = {};
  newRecordId.value = generateId();
  captchaCode.value = "";
  linkFieldRecords.value.clear();
  editingLinkField.value = null;

  // 设置默认值（优先级：分享表单配置默认值 > 字段自身默认值，由后端 schema 统一解析为 field.defaultValue）
  visibleFields.value.forEach((field) => {
    const config = field.config || {};
    const defaultValue =
      field.defaultValue !== undefined && field.defaultValue !== null
        ? field.defaultValue
        : (config.defaultValue ?? config.default ?? null);

    // 成员字段「添加记录用户」默认值：登录用户填写时自动填充当前用户
    if (field.type === FieldType.MEMBER) {
      const isCurrentUser =
        config.memberDefaultType === "current_user" ||
        defaultValue === "current_user";
      if (isCurrentUser) {
        const currentUserId = authStore.user?.id || null;
        if (currentUserId) {
          formValues.value[field.id] = [currentUserId];
        }
        return; // 跳过通用默认值逻辑
      }
    }

    if (
      defaultValue !== null &&
      defaultValue !== undefined &&
      defaultValue !== ""
    ) {
      // 特殊处理日期字段的动态默认值 'now'
      if ((field.type === FieldType.DATE || field.type === FieldType.DATE_TIME) && defaultValue === "now") {
        if (field.type === FieldType.DATE_TIME) {
          formValues.value[field.id] = new Date().toISOString();
        } else {
          const fmt = (field.config?.dateFormat as string) || "YYYY-MM-DD";
          formValues.value[field.id] = dayjs().format(fmt);
        }
      } else if (
        field.type === FieldType.MULTI_SELECT &&
        !Array.isArray(defaultValue)
      ) {
        // 多选字段默认值必须是数组
        formValues.value[field.id] = [defaultValue] as CellValue;
      } else {
        formValues.value[field.id] = defaultValue as CellValue;
      }
    }
  });

  // 关联字段统一初始化为空数组
  visibleFields.value.forEach((field) => {
    if (field.type === FieldType.LINK) {
      const v = formValues.value[field.id];
      formValues.value[field.id] = Array.isArray(v) ? v : [];
    }
  });
}

// 处理附件上传
function handleAttachmentUpload(fieldId: string, newFiles: unknown[]) {
  const currentFiles = (formValues.value[fieldId] as unknown[]) || [];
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

  formValues.value[fieldId] = Array.from(fileMap.values()) as CellValue;
}

// 处理附件删除
function handleAttachmentDelete(fieldId: string, fileId: string) {
  const currentFiles = (formValues.value[fieldId] as unknown[]) || [];
  formValues.value[fieldId] = currentFiles.filter(
    (f: unknown) => (f as { id: string }).id !== fileId,
  ) as CellValue;
}

// 返回首页
function goHome() {
  router.push("/");
}

// 重新加载
function reload() {
  window.location.reload();
}

// 获取字段组件类型
function getFieldComponentType(field: FormFieldSchema): string {
  switch (field.type) {
    case FieldType.SINGLE_LINE_TEXT:
    case FieldType.LONG_TEXT:
    case FieldType.RICH_TEXT:
    case FieldType.URL:
    case FieldType.EMAIL:
    case FieldType.PHONE:
    case FieldType.BARCODE:
      return "text";
    case FieldType.NUMBER:
    case FieldType.CURRENCY:
      return "number";
    case FieldType.RATING:
      return "rating";
    case FieldType.PERCENT:
    case FieldType.PROGRESS:
      return "progress";
    case FieldType.SINGLE_SELECT:
      return "single_select";
    case FieldType.MULTI_SELECT:
      return "multi_select";
    case FieldType.DATE:
      return "date";
    case FieldType.DATE_TIME:
      return "datetime";
    case FieldType.CHECKBOX:
      return "checkbox";
    case FieldType.FORMULA:
      return "formula";
    case FieldType.ATTACHMENT:
      return "attachment";
    case FieldType.SIGNATURE:
      return "signature";
    case FieldType.COLLABORATOR:
    case FieldType.CREATED_BY:
    case FieldType.LAST_MODIFIED_BY:
      return "collaborator";
    case FieldType.PROGRESS:
      return "progress";
    case FieldType.AUTO_NUMBER:
      return "auto_number";
    case FieldType.MEMBER:
      return "member";
    case FieldType.GEOLOCATION:
      return "geolocation";
    default:
      return "text";
  }
}

// 获取选项
function getSelectOptions(field: FormFieldSchema) {
  const config = field.config || {};

  // 支持多种选项格式
  let options = config.choices || config.options || [];

  // 确保选项是数组
  if (!Array.isArray(options)) {
    console.warn(
      `[FormShare] Field ${field.name} options is not an array:`,
      options,
    );
    return [];
  }

  // 规范化选项格式
  return options.map((opt: any) => ({
    id: opt.id || opt.value || String(opt),
    name: opt.name || opt.label || String(opt),
    color: opt.color || opt.colorCode || "#3370FF",
  }));
}



// 获取评分最大值
function getMaxRating(field: FormFieldSchema): number {
  return (
    (field.config?.maxRating as number) ??
    5
  );
}

// 获取进度最大值
function getProgressMax(field: FormFieldSchema): number {
  return (field.config?.max as number) ?? 100;
}

// 获取进度最小值
function getProgressMin(field: FormFieldSchema): number {
  return (field.config?.min as number) ?? 0;
}

// 获取字段类型（直接返回字段类型，不再需要转换）
function getFieldType(field: FormFieldSchema): FieldTypeValue {
  return field.type as FieldTypeValue;
}

// 字段是否只读（分享表单中设置为只读，填写者不可编辑）
function isReadonly(field: FormFieldSchema): boolean {
  return !!field.readOnly;
}

// 计算公式字段值（参照表单视图逻辑）
function calculateFormulaValue(field: FormFieldSchema): string {
  const config = field.config || {};
  const formula = config.formula as string | undefined;
  if (!formula) return "";

  try {
    const engine = new FormulaEngine(fields.value as unknown as FieldEntity[]);
    // 构建当前记录对象，公式引擎按字段 id 读取表单值
    const record: RecordEntity = {
      id: "temp",
      tableId: "",
      values: formValues.value as Record<string, CellValue>,
      createdAt: Date.now(),
      updatedAt: Date.now(),
    };
    const result = engine.calculate(record, formula);

    if (result === "#ERROR") {
      return t("view.calcError");
    }

    // 数字格式化：沿用数值字段的展示格式（精度/前后缀/千分位）
    if (typeof result === "number" && !isNaN(result)) {
      return formatNumberField(result, {
        precision: (config.precision as number) ?? 2,
        format: (config.format as "number" | "currency" | "percent") ?? "number",
        currencySymbol: config.currencySymbol as string | undefined,
        prefix: config.prefix as string | undefined,
        suffix: config.suffix as string | undefined,
        thousandsSeparator: config.thousandsSeparator as boolean | undefined,
      });
    }

    return formatFormulaResult(result, t("view.calcError"));
  } catch (error) {
    console.error("FormShare formula calculation error:", error);
    return t("view.calcError");
  }
}
</script>

<template>
  <div class="form-share-page">
    <!-- 加载状态 -->
    <div v-if="isLoading" class="loading-container">
      <el-loading :visible="true" :text="t('common.loading')" />
    </div>

    <!-- 错误状态 -->
    <el-result
      v-else-if="loadError"
      icon="error"
      :title="t('view.cannotLoadForm')"
      :sub-title="loadError">
      <template #extra>
        <el-button @click="goHome">{{ t("view.backToHome") }}</el-button>
        <el-button type="primary" @click="reload">{{ t("view.base.reload") }}</el-button>
      </template>
    </el-result>

    <!-- 提交成功 -->
    <el-result
      v-else-if="submitSuccess"
      icon="success"
      :title="t('view.formSubmitSuccess')"
      :sub-title="formConfig.successMessage">
      <template #extra>
        <el-button type="primary" @click="resetForm">{{ t("view.formContinue") }}</el-button>
        <el-button @click="goHome">{{ t("view.backToHome") }}</el-button>
      </template>
    </el-result>

    <!-- 表单内容 -->
    <div v-else class="form-container">
      <div class="form-header">
        <h1 class="form-title">{{ formConfig.title }}</h1>
        <p v-if="formConfig.description" class="form-description">
          {{ formConfig.description }}
        </p>
      </div>

      <el-form
        label-position="top"
        class="form-content"
        :class="{ 'is-multi-col': isMultiColumn }"
        :style="{ '--form-cols': effectiveColumns }"
        @submit.prevent="handleSubmit">
        <div
          v-for="field in visibleFields"
          :key="field.id"
          class="form-item"
          :class="{
            'has-error': formErrors[field.id],
            'form-item--full': isFullWidthField(field),
          }">
          <label class="form-label">
            <el-icon class="field-icon">
              <component :is="getFieldTypeIconComponent(getFieldType(field) || field.type)" />
            </el-icon>
            {{ field.name }}
            <span v-if="field.required" class="required-mark">*</span>
            <span v-if="isReadonly(field)" class="readonly-mark">{{ t("view.formFieldReadonly") }}</span>
          </label>

          <div class="form-control">
            <!-- 关联字段类型 -->
            <template v-if="field.type === FieldType.LINK">
              <LinkField
                :value="(formValues[field.id] as string[]) || []"
                :linked-records="getLinkedRecords(field)"
                :target-table-id="getLinkFieldConfig(field)?.targetTableId"
                :display-field-id="getLinkFieldConfig(field)?.displayFieldId"
                :relationship-type="getLinkFieldConfig(field)?.relationshipType"
                :is-editing="editingLinkField === field.id"
                :record-id="newRecordId"
                :field-id="field.id"
                :is-self-link="getLinkFieldConfig(field)?.isSelfLink"
                :share-token="shareToken"
                :readonly="isReadonly(field)"
                @edit-start="handleLinkFieldEdit(field.id)"
                @change="(val, records) => handleLinkFieldChange(field, val, records)"
                @edit-end="handleLinkFieldEditEnd"
                @remove="(targetId) => handleLinkFieldRemove(field, targetId)" />
            </template>

            <!-- 文本类型 -->
            <template v-else-if="getFieldComponentType(field) === 'text'">
              <!-- 单行文本 -->
              <el-input
                v-if="getFieldType(field) === FieldType.SINGLE_LINE_TEXT"
                :model-value="String(formValues[field.id] || '')"
                :placeholder="t('view.formInputPlaceholder', { name: field.name })"
                :maxlength="(field.config?.maxLength as number | undefined)"
                :readonly="isReadonly(field)"
                @update:model-value="(val) => handleFieldChange(field.id, val)" />
              <!-- 邮箱 -->
              <el-input
                v-else-if="getFieldType(field) === FieldType.EMAIL"
                :model-value="String(formValues[field.id] || '')"
                :placeholder="t('view.formEmailPlaceholder')"
                type="email"
                :readonly="isReadonly(field)"
                @update:model-value="(val) => handleFieldChange(field.id, val)" />
              <!-- 电话 -->
              <el-input
                v-else-if="getFieldType(field) === FieldType.PHONE"
                :model-value="String(formValues[field.id] || '')"
                :placeholder="t('view.formPhonePlaceholder')"
                type="tel"
                :readonly="isReadonly(field)"
                @update:model-value="(val) => handleFieldChange(field.id, val)" />
              <!-- 链接 -->
              <el-input
                v-else-if="getFieldType(field) === FieldType.URL"
                :model-value="String(formValues[field.id] || '')"
                :placeholder="t('view.formUrlPlaceholder')"
                type="url"
                :readonly="isReadonly(field)"
                @update:model-value="(val) => handleFieldChange(field.id, val)" />
              <!-- 多行文本 -->
              <div
                v-else-if="getFieldType(field) === FieldType.LONG_TEXT"
                class="textarea-wrapper">
                <el-input
                  :model-value="String(formValues[field.id] || '')"
                  :placeholder="t('view.formInputPlaceholder', { name: field.name })"
                  :maxlength="(field.config?.maxLength as number | undefined)"
                  type="textarea"
                  :rows="4"
                  :readonly="isReadonly(field)"
                  resize="none"
                  @update:model-value="(val) => handleFieldChange(field.id, val)" />
                <div
                  v-if="field.config?.maxLength"
                  class="textarea-counter"
                  :class="{
                    'is-warning':
                      String(formValues[field.id] || '').length >=
                      (field.config.maxLength as number) * 0.9,
                    'is-error':
                      String(formValues[field.id] || '').length >=
                      (field.config.maxLength as number),
                  }">
                  {{ String(formValues[field.id] || '').length }}/{{
                    field.config.maxLength as number
                  }}
                </div>
              </div>
              <!-- 富文本 -->
              <RichTextField
                v-else-if="getFieldType(field) === FieldType.RICH_TEXT"
                :model-value="(formValues[field.id] as string) || null"
                :placeholder="t('view.formInputPlaceholder', { name: field.name })"
                :max-length="(field.config?.maxLength as number | undefined)"
                :readonly="isReadonly(field)"
                class="form-rich-text"
                @update:model-value="(val) => handleFieldChange(field.id, val)" />
            </template>

            <!-- 数字类型 -->
            <template v-else-if="getFieldComponentType(field) === 'number'">
              <el-input-number
                :model-value="Number(formValues[field.id] || 0)"
                :placeholder="t('view.formInputPlaceholder', { name: field.name })"
                :disabled="isReadonly(field)"
                :formatter="createNumberInputFormatter(field.config)"
                :parser="createNumberInputParser(field.config)"
                :min="
                  field.config?.min !== undefined
                    ? Number(field.config.min)
                    : undefined
                "
                :max="
                  field.config?.max !== undefined
                    ? Number(field.config.max)
                    : undefined
                "
                style="width: 100%"
                @update:model-value="
                  (val) => handleFieldChange(field.id, val as CellValue)
                ">
                  <template #prefix v-if="getNumberFieldPrefix(field.config)">{{ getNumberFieldPrefix(field.config) }}</template>
                  <template #suffix v-if="getNumberFieldSuffix(field.config)">{{ getNumberFieldSuffix(field.config) }}</template>
                </el-input-number>
            </template>

            <!-- 评分类型 -->
            <template v-else-if="getFieldComponentType(field) === 'rating'">
              <el-rate
                :model-value="Number(formValues[field.id] || 0)"
                :max="getMaxRating(field)"
                :disabled="isReadonly(field)"
                @update:model-value="
                  (val) => handleFieldChange(field.id, val)
                " />
            </template>

            <!-- 单选类型 -->
            <template
              v-else-if="getFieldComponentType(field) === 'single_select'">
              <el-select
                :model-value="formValues[field.id] as string | undefined"
                :placeholder="t('view.formSelectPlaceholder', { name: field.name })"
                style="width: 100%"
                :disabled="isReadonly(field)"
                clearable
                @update:model-value="(val) => handleFieldChange(field.id, val)">
                <el-option
                  v-for="option in getSelectOptions(field)"
                  :key="option.id"
                  :label="option.name"
                  :value="option.id">
                  <span
                    class="option-color"
                    :style="{ backgroundColor: option.color || '#3370FF' }" />
                  <span>{{ option.name }}</span>
                </el-option>
              </el-select>
            </template>

            <!-- 多选类型 -->
            <template
              v-else-if="getFieldComponentType(field) === 'multi_select'">
              <el-select
                :model-value="(formValues[field.id] as string[]) || []"
                :placeholder="t('view.formSelectPlaceholder', { name: field.name })"
                style="width: 100%"
                :disabled="isReadonly(field)"
                multiple
                clearable
                @update:model-value="(val) => handleFieldChange(field.id, val)">
                <el-option
                  v-for="option in getSelectOptions(field)"
                  :key="option.id"
                  :label="option.name"
                  :value="option.id">
                  <span
                    class="option-color"
                    :style="{ backgroundColor: option.color || '#3370FF' }" />
                  <span>{{ option.name }}</span>
                </el-option>
              </el-select>
            </template>

            <!-- 日期类型 -->
            <template v-else-if="getFieldComponentType(field) === 'date'">
              <DateInput
                :field="{ type: field.type, options: field.config as FieldOptions }"
                :model-value="formValues[field.id]"
                :placeholder="t('view.formSelectPlaceholder', { name: field.name })"
                style="width: 100%"
                :disabled="isReadonly(field)"
                @update:model-value="(val) => handleFieldChange(field.id, val)" />
            </template>

            <!-- 日期时间类型 -->
            <template v-else-if="getFieldComponentType(field) === 'datetime'">
              <DateInput
                :field="{ type: field.type, options: field.config as FieldOptions }"
                :model-value="formValues[field.id]"
                :placeholder="t('view.formSelectPlaceholder', { name: field.name })"
                style="width: 100%"
                :disabled="isReadonly(field)"
                @update:model-value="(val) => handleFieldChange(field.id, val)" />
            </template>

            <!-- 复选框类型 -->
            <template v-else-if="getFieldComponentType(field) === 'checkbox'">
              <el-switch
                :model-value="Boolean(formValues[field.id])"
                :disabled="isReadonly(field)"
                @update:model-value="
                  (val) => handleFieldChange(field.id, val)
                " />
            </template>

            <!-- 公式类型（只读，实时计算结果） -->
            <template v-else-if="getFieldComponentType(field) === 'formula'">
              <div class="formula-field-display">
                <el-input
                  :model-value="calculateFormulaValue(field)"
                  readonly
                  class="formula-input"
                  :placeholder="t('view.formFormulaPlaceholder')" />
                <div v-if="field.config?.formula" class="formula-hint">
                  {{ t("view.formFormula", { formula: field.config.formula }) }}
                </div>
              </div>
            </template>

            <!-- 进度类型 -->
            <template v-else-if="getFieldComponentType(field) === 'progress'">
              <div class="progress-field">
                <el-slider
                  :model-value="Number(formValues[field.id] || 0)"
                  :min="getProgressMin(field)"
                  :max="getProgressMax(field)"
                  :disabled="isReadonly(field)"
                  show-stops
                  show-input
                  @update:model-value="
                    (val: unknown) => handleFieldChange(field.id, Number(val) as CellValue)
                  " />
              </div>
            </template>

            <!-- 联系人/成员类型（collaborator 和 member 都使用远程搜索） -->
            <template v-else-if="getFieldComponentType(field) === 'collaborator' || getFieldComponentType(field) === 'member'">
              <el-select
                :model-value="(formValues[field.id] as string | string[] | null)"
                :placeholder="t('view.formSelectPlaceholder', { name: field.name })"
                filterable
                remote
                reserve-keyword
                :remote-method="getDebouncedSearch(field.id)"
                :loading="memberLoading[field.id]"
                style="width: 100%"
                :disabled="isReadonly(field)"
                clearable
                popper-class="form-share-member-dropdown"
                @update:model-value="(val: unknown) => handleFieldChange(field.id, val as CellValue)">
                <el-option
                  v-for="option in (memberSearchResults[field.id] || [])"
                  :key="option.id"
                  :label="option.name"
                  :value="option.id">
                  <div style="display: flex; align-items: center; gap: 8px; padding: 4px 0;">
                    <div
                      v-if="option.avatar"
                      style="width: 28px; height: 28px; border-radius: 50%; overflow: hidden; flex-shrink: 0;"
                    >
                      <img :src="option.avatar" :alt="option.name" style="width: 100%; height: 100%; object-fit: cover;" />
                    </div>
                    <div v-else
                      style="width: 28px; height: 28px; border-radius: 50%; background-color: #2d7cfc; display: flex; align-items: center; justify-content: center; color: white; font-size: 11px; font-weight: 600; flex-shrink: 0;">
                      {{ (option.name || '?').charAt(0).toUpperCase() }}
                    </div>
                    <div style="min-width: 0;">
                      <div style="font-size: 14px; font-weight: 500; line-height: 1.4;">{{ option.name }}</div>
                      <div style="font-size: 12px; color: #909399; line-height: 1.3;">{{ option.email }}</div>
                    </div>
                  </div>
                </el-option>
                <template #empty>
                  <div style="padding: 20px 16px; text-align: center; color: #909399;">
                    <el-icon :size="24" style="color: #c0c4cc;"><SearchIcon /></el-icon>
                    <p style="margin: 10px 0 0 0; font-size: 13px;">{{ t("view.formSearchMemberHint") }}</p>
                  </div>
                </template>
              </el-select>
            </template>

            <!-- 附件字段类型 -->
            <template v-else-if="getFieldComponentType(field) === 'attachment'">
              <AttachmentField
                :model-value="formValues[field.id]"
                :field="field as unknown as FieldEntity"
                :record-id="newRecordId"
                :form-share-token="shareToken"
                :readonly="isReadonly(field)"
                @update:model-value="(val) => handleFieldChange(field.id, val)"
                @upload="(files) => handleAttachmentUpload(field.id, files)"
                @delete="
                  (fileId) => handleAttachmentDelete(field.id, fileId)
                " />
            </template>

            <!-- 签字字段类型 -->
            <template v-else-if="getFieldComponentType(field) === 'signature'">
              <SignatureField
                :model-value="(formValues[field.id] as string | null)"
                :field="field as unknown as FieldEntity"
                :record-id="newRecordId"
                :form-share-token="shareToken"
                :readonly="isReadonly(field)"
                @update:model-value="(val) => handleFieldChange(field.id, val)" />
            </template>

            <!-- 自动编号字段类型 -->
            <template v-else-if="getFieldComponentType(field) === 'auto_number'">
              <div class="auto-number-display">
                <span class="auto-number-value">{{ formValues[field.id] || '-' }}</span>
                <span v-if="!formValues[field.id]" class="auto-number-hint">{{ t("view.formAutoGenerate") }}</span>
              </div>
            </template>

            <!-- 成员字段类型 -->
            <!-- 使用 el-select 远程搜索实现成员选择 -->
            <template v-else-if="getFieldComponentType(field) === 'member'">
              <el-select
                :model-value="(formValues[field.id] as string | string[] | null)"
                :placeholder="t('view.formSelectPlaceholder', { name: field.name })"
                filterable
                remote
                reserve-keyword
                :remote-method="getDebouncedSearch(field.id)"
                :loading="memberLoading[field.id]"
                style="width: 100%"
                :disabled="isReadonly(field)"
                clearable
                @update:model-value="(val: unknown) => handleFieldChange(field.id, val as CellValue)">
                <el-option
                  v-for="option in (memberSearchResults[field.id] || [])"
                  :key="option.id"
                  :label="option.name"
                  :value="option.id">
                  <div style="display: flex; align-items: center; gap: 8px;">
                    <div
                      v-if="option.avatar"
                      style="width: 24px; height: 24px; border-radius: 50%; overflow: hidden;"
                    >
                      <img :src="option.avatar" :alt="option.name" style="width: 100%; height: 100%; object-fit: cover;" />
                    </div>
                    <div v-else
                      style="width: 24px; height: 24px; border-radius: 50%; background-color: #2d7cfc; display: flex; align-items: center; justify-content: center; color: white; font-size: 10px; font-weight: 600;">
                      {{ (option.name || '?').charAt(0).toUpperCase() }}
                    </div>
                    <div>
                      <div style="font-size: 14px; font-weight: 500;">{{ option.name }}</div>
                      <div style="font-size: 12px; color: #909399;">{{ option.email }}</div>
                    </div>
                  </div>
                </el-option>
                <template #empty>
                  <div style="padding: 10px; text-align: center; color: #909399;">
                    <el-icon><SearchIcon /></el-icon>
                    <p style="margin: 8px 0 0 0; font-size: 13px;">{{ t("view.formSearchMemberHint") }}</p>
                  </div>
                </template>
              </el-select>
            </template>

            <!-- 地理位置字段类型 -->
            <template v-else-if="getFieldComponentType(field) === 'geolocation'">
              <GeoField
                :model-value="(formValues[field.id] as any)"
                :field="field"
                :readonly="isReadonly(field)"
                @update:model-value="(val: any) => handleFieldChange(field.id, val)"
              />
            </template>

            <!-- 不支持的字段类型 -->
            <template v-else>
              <el-alert
                :title="t('view.formUnsupportedFieldType', { type: field.type })"
                type="warning"
                :closable="false"
                show-icon />
            </template>
          </div>

          <div v-if="formErrors[field.id]" class="form-error">
            <el-icon><Warning /></el-icon>
            {{ formErrors[field.id] }}
          </div>

          <div v-if="field.config?.description" class="form-field-description">
            {{ field.config.description }}
          </div>
        </div>

        <!-- 验证码 -->
        <div v-if="formConfig.requireCaptcha" class="form-item captcha-item">
          <label class="form-label">
            {{ t("view.formEnterCaptcha") }}
            <span class="required-mark">*</span>
          </label>
          <div class="captcha-input-group">
            <el-input
              v-model="captchaCode"
              :placeholder="t('view.formEnterCaptcha')"
              maxlength="6"
              style="flex: 1" />
            <div class="captcha-image-wrapper" @click="refreshCaptcha">
              <img
                v-if="captchaImage"
                :src="captchaImage"
                :alt="t('view.formEnterCaptcha')"
                class="captcha-image" />
              <div v-else class="captcha-placeholder">
                <el-icon><Refresh /></el-icon>
                <span>{{ t("view.formClickToRefresh") }}</span>
              </div>
            </div>
          </div>
          <div class="captcha-hint">{{ t("view.formClickImageRefresh") }}</div>
        </div>

        <div class="form-actions">
          <el-button
            type="primary"
            native-type="submit"
            :loading="isSubmitting"
            size="large"
            class="submit-btn">
            {{ formConfig.submitButtonText }}
          </el-button>
        </div>
      </el-form>

      <div class="form-footer">
        <p>Powered by Smart Table</p>
      </div>
    </div>
  </div>
</template>

<style lang="scss" scoped>
@use "@/assets/styles/variables" as *;

.form-share-page {
  min-height: 100vh;
  background: linear-gradient(135deg, #f5f7fa 0%, #e4e8ec 100%);
  padding: 40px 20px;
}

.loading-container {
  display: flex;
  justify-content: center;
  align-items: center;
  min-height: 400px;
}

.form-container {
  max-width: 640px;
  margin: 0 auto;
  background: $surface-color;
  border-radius: $border-radius-lg;
  box-shadow: 0 4px 24px rgba(0, 0, 0, 0.08);
  overflow: hidden;
}

.form-header {
  text-align: center;
  padding: 40px 32px 24px;
  background: linear-gradient(135deg, $primary-color 0%, #5b8ff9 100%);
  color: white;
}

.form-title {
  font-size: 28px;
  font-weight: 600;
  margin: 0 0 12px;
  color: white;
}

.form-description {
  font-size: $font-size-base;
  margin: 0;
  opacity: 0.9;
  line-height: 1.6;
}

.form-content {
  display: grid;
  grid-template-columns: repeat(var(--form-cols, 1), minmax(0, 1fr));
  gap: 24px 32px;
  padding: 32px;

  // 单列模式下保留字段之间的分隔间距
  &:not(.is-multi-col) .form-item:not(:last-child) {
    border-bottom: 1px solid $gray-50;
    padding-bottom: 24px;
  }

  // 移动端：强制单列布局，保证可读性与操作体验
  @media (max-width: 768px) {
    grid-template-columns: 1fr;
    gap: 20px;
  }
}

.form-item {
  margin-bottom: 0;
  min-width: 0;

  // 宽字段（长文本 / 富文本 / 附件）在多列布局下占满整行
  &--full {
    grid-column: 1 / -1;
  }

  &.has-error {
    .form-label {
      color: $error-color;
    }

    :deep(.el-input__wrapper),
    :deep(.el-select__wrapper) {
      border-color: $error-color;
      box-shadow: 0 0 0 1px $error-color;
    }
  }
}

.form-label {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: $font-size-sm;
  font-weight: 500;
  color: $text-primary;
  margin-bottom: 8px;

  .field-icon {
    color: $text-secondary;
    font-size: 16px;
  }
}

.required-mark {
  color: $error-color;
  margin-left: 4px;
}

.readonly-mark {
  margin-left: 6px;
  padding: 0 6px;
  font-size: 12px;
  font-weight: 500;
  line-height: 18px;
  color: $text-secondary;
  background-color: $bg-color;
  border: 1px solid $border-color;
  border-radius: 4px;
}

.form-control {
  width: 100%;
}

.form-error {
  display: flex;
  align-items: center;
  gap: 4px;
  font-size: $font-size-xs;
  color: $error-color;
  margin-top: 4px;
}

.form-field-description {
  font-size: $font-size-xs;
  color: $text-secondary;
  margin-top: 4px;
  line-height: 1.5;
}

// 验证码样式
.captcha-item {
  // 验证码独占整行，避免在多列布局下被压缩到单列中
  grid-column: 1 / -1;

  .captcha-input-group {
    display: flex;
    gap: 12px;
    align-items: center;
  }

  .captcha-image-wrapper {
    cursor: pointer;
    width: 120px;
    height: 40px;
    background: $bg-color;
    border-radius: $border-radius-base;
    border: 1px solid $border-color;
    overflow: hidden;
    display: flex;
    align-items: center;
    justify-content: center;

    &:hover {
      border-color: $primary-color;
    }

    .captcha-image {
      width: 100%;
      height: 100%;
      object-fit: cover;
    }

    .captcha-placeholder {
      display: flex;
      flex-direction: column;
      align-items: center;
      gap: 2px;
      color: $text-secondary;
      font-size: $font-size-xs;
    }
  }

  .captcha-hint {
    font-size: $font-size-xs;
    color: $text-secondary;
    margin-top: 4px;
  }
}

// 进度条样式
.progress-field {
  padding: 8px 0;
}

.form-actions {
  // 无论每行显示几列，提交按钮与上方分割线始终占据整行
  grid-column: 1 / -1;
  margin-top: 32px;
  padding-top: 24px;
  border-top: 1px solid $border-color;
}

.submit-btn {
  width: 100%;
  height: 48px;
  font-size: 16px;
}

.form-footer {
  text-align: center;
  padding: 16px;
  background: $bg-color;
  border-top: 1px solid $border-color;

  p {
    margin: 0;
    font-size: $font-size-xs;
    color: $text-secondary;
  }
}

.option-color {
  display: inline-block;
  width: 12px;
  height: 12px;
  border-radius: 50%;
  margin-right: 8px;
  vertical-align: middle;
}

// 富文本字段样式
.form-rich-text {
  width: 100%;

  :deep(.rich-text-field) {
    border-radius: $border-radius-base;
    border: 1px solid $border-color;

    &.is-focused {
      border-color: $primary-color;
      box-shadow: 0 0 0 1px $primary-color;
    }
  }
}

// 自动编号字段样式
.auto-number-display {
  display: flex;
  align-items: center;
  gap: $spacing-md;
  padding: $spacing-sm $spacing-md;
  background-color: $bg-color;
  border: 1px dashed $border-color;
  border-radius: $border-radius-base;
  min-height: 40px;

  .auto-number-value {
    font-family: "SF Mono", Monaco, monospace;
    font-size: $font-size-base;
    font-weight: 600;
    color: $primary-color;
    letter-spacing: 0.5px;
  }

  .auto-number-hint {
    font-size: $font-size-sm;
    color: $text-secondary;
    font-style: italic;
  }
}

// 富文本字段内部样式
.form-rich-text {
  :deep(.rich-text-toolbar) {
    border-radius: $border-radius-base $border-radius-base 0 0;
  }

  :deep(.rich-text-editor) {
    border-radius: 0 0 $border-radius-base $border-radius-base;
  }
}

// 多行文本计数器样式
.textarea-wrapper {
  position: relative;

  .textarea-counter {
    position: absolute;
    bottom: 8px;
    right: 12px;
    font-size: $font-size-xs;
    color: $text-secondary;
    background: rgba($surface-color, 0.9);
    padding: 2px 6px;
    border-radius: $border-radius-sm;
    pointer-events: none;
    transition: all 0.2s ease;

    &.is-warning {
      color: $warning-color;
      background: rgba($warning-color, 0.1);
    }

    &.is-error {
      color: $error-color;
      background: rgba($error-color, 0.1);
      font-weight: 500;
    }
  }

  :deep(.el-textarea__inner) {
    padding-bottom: 28px;
  }
}

// 响应式适配
@media (max-width: 768px) {
  .form-share-page {
    padding: 0;
    background: $surface-color;
  }

  .form-container {
    border-radius: 0;
    box-shadow: none;
    max-width: none;
  }

  .form-header {
    padding: 24px 20px 16px;
  }

  .form-title {
    font-size: 22px;
  }

  .form-content {
    padding: 20px;
  }

  .captcha-item .captcha-input-group {
    flex-direction: column;
    align-items: stretch;
  }
}
</style>

<!-- 全局样式：分享表单成员选择下拉框（不能使用 scoped） -->
<style lang="scss">
.form-share-member-dropdown {
  max-height: 320px !important;  // 增加下拉框最大高度
  overflow-y: auto !important;

  .el-select-dropdown__wrap {
    max-height: 320px !important;
  }

  // 每个选项增加内边距和最小高度
  .el-select-dropdown__item {
    height: auto;
    min-height: 52px;
    padding: 8px 12px;
    line-height: 1.4;
  }

  // 滚动条美化
  &::-webkit-scrollbar {
    width: 6px;
  }

  &::-webkit-scrollbar-track {
    background: #f1f1f1;
    border-radius: 3px;
  }

  &::-webkit-scrollbar-thumb {
    background: #c0c4cc;
    border-radius: 3px;

    &:hover {
      background: #909399;
    }
  }
}
</style>
