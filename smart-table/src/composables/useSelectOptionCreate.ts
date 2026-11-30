import { ElMessage } from "element-plus";
import { t } from "@/i18n";
import { useTableStore } from "@/stores/tableStore";
import type { FieldEntity } from "@/db/schema";

export interface SelectFieldOption {
  id: string;
  name: string;
  color: string;
}

// 与字段配置面板（FieldDialog presetColors）保持一致
export const SELECT_OPTION_COLORS = [
  "#3370FF",
  "#34D399",
  "#FBBF24",
  "#EF4444",
  "#8B5CF6",
  "#EC4899",
  "#14B8A6",
  "#F59E0B",
  "#6366F1",
  "#10B981",
];

// 兼容 choices / options 两种历史格式
export function getSelectFieldChoices(
  field?: Partial<FieldEntity> | null,
): SelectFieldOption[] {
  const opts = field?.options as
    | { choices?: SelectFieldOption[]; options?: SelectFieldOption[] }
    | undefined;
  return (opts?.choices || opts?.options || []) as SelectFieldOption[];
}

// 字段配置开关：填写时是否允许添加选项（历史字段未配置时默认关闭）
export function isAllowAddOptions(field?: Partial<FieldEntity> | null): boolean {
  return (
    (field?.options as { allowAddOptions?: boolean } | undefined)
      ?.allowAddOptions ?? false
  );
}

/**
 * 单选/多选字段在填写过程中即时补充选项：
 * - 同名选项已存在时直接复用，避免产生意义重复的选项
 * - 新选项通过 tableStore.updateField 持久化（后端 + 本地 + 协作同步）
 */
export function useSelectOptionCreate() {
  const tableStore = useTableStore();

  const ensureSelectOption = async (
    field: Partial<FieldEntity> | null | undefined,
    name: string,
  ): Promise<SelectFieldOption | null> => {
    const trimmed = name?.trim();
    if (!field?.id || !trimmed) return null;

    const choices = getSelectFieldChoices(field);
    const existing = choices.find((o) => o.name === trimmed);
    if (existing) return existing;

    const option: SelectFieldOption = {
      id: `opt_${Date.now()}_${Math.random().toString(36).slice(2, 8)}`,
      name: trimmed,
      color: SELECT_OPTION_COLORS[choices.length % SELECT_OPTION_COLORS.length],
    };
    const newChoices = [...choices, option];

    try {
      await tableStore.updateField(field.id, {
        options: {
          ...((field.options as Record<string, unknown>) || {}),
          choices: newChoices,
        },
      } as Partial<FieldEntity>);
    } catch (error) {
      console.error("[useSelectOptionCreate] add option failed:", error);
      ElMessage.error(t("common.addOptionFailed"));
      return null;
    }

    // tableStore.updateField 内部吞掉错误，此处校验选项是否真正落库
    const updated = tableStore.fields.find((f) => f.id === field.id);
    const ok = getSelectFieldChoices(updated).some((o) => o.id === option.id);
    if (!ok) {
      ElMessage.error(t("common.addOptionFailed"));
      return null;
    }
    return option;
  };

  // 单选：过滤 el-select allow-create 产生的原始文本值，转换为新建选项的 id
  const resolveSingleSelectValue = async (
    field: Partial<FieldEntity> | null | undefined,
    val: string | null | undefined,
  ): Promise<string | null> => {
    if (!val) return null;
    if (getSelectFieldChoices(field).some((o) => o.id === val)) return val;
    const opt = await ensureSelectOption(field, val);
    return opt?.id ?? null;
  };

  // 多选：将数组中可能出现的原始文本值（新建项）转换为选项 id
  const resolveMultiSelectValue = async (
    field: Partial<FieldEntity> | null | undefined,
    vals: string[] | null | undefined,
  ): Promise<string[]> => {
    const arr = Array.isArray(vals) ? vals : [];
    const resolved: string[] = [];
    for (const v of arr) {
      if (getSelectFieldChoices(field).some((o) => o.id === v)) {
        if (!resolved.includes(v)) resolved.push(v);
        continue;
      }
      const opt = await ensureSelectOption(field, v);
      if (opt && !resolved.includes(opt.id)) resolved.push(opt.id);
    }
    return resolved;
  };

  return { ensureSelectOption, resolveSingleSelectValue, resolveMultiSelectValue };
}
