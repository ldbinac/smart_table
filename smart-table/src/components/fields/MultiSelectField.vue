<script setup lang="ts">
import { ref, computed } from "vue";
import { useI18n } from "vue-i18n";
import type { FieldOption } from "@/types/fields";
import MultiSelectDropdown from "@/components/common/MultiSelectDropdown.vue";
import { useSelectOptionCreate, isAllowAddOptions } from "@/composables/useSelectOptionCreate";
import type { FieldEntity } from "@/db/schema";

const { t } = useI18n();

interface Props {
  modelValue: string[] | null;
  field?: {
    id: string;
    name: string;
    type: string;
    options?: {
      options?: FieldOption[];
      allowAddOptions?: boolean;
    };
  };
  readonly?: boolean;
  placeholder?: string;
  allowAddOptions?: boolean;
}

const props = withDefaults(defineProps<Props>(), {
  modelValue: null,
  readonly: false,
  placeholder: "",
  allowAddOptions: undefined,
});

const emit = defineEmits<{
  (e: "update:modelValue", value: string[] | null): void;
  (e: "blur"): void;
}>();

const { ensureSelectOption } = useSelectOptionCreate();

// 开关优先级：组件 prop > 字段配置 options.allowAddOptions > 默认允许
const effectiveAllowAddOptions = computed(() =>
  props.allowAddOptions ?? isAllowAddOptions(props.field as Partial<FieldEntity>),
);

const options = computed(() => {
  return (props.field?.options as any)?.choices ?? (props.field?.options?.options ?? []);
});

const selectedOptions = computed(() => {
  if (!props.modelValue || props.modelValue.length === 0) return [];
  return options.value.filter((opt: any) => props.modelValue!.includes(opt.id));
});

const localValue = computed({
  get: () => props.modelValue ?? [],
  set: (val: string[]) =>
    emit("update:modelValue", val.length > 0 ? val : null),
});

const dropdownRef = ref<InstanceType<typeof MultiSelectDropdown>>();

const focus = () => {
  dropdownRef.value?.open();
};

const handleConfirm = () => {
  emit("blur");
};

const handleCancel = () => {
  emit("blur");
};

// 在填写过程中即时补充新选项：创建后自动选中
const handleAddOption = async (name: string) => {
  if (!effectiveAllowAddOptions.value) return;
  const option = await ensureSelectOption(props.field as Partial<FieldEntity>, name);
  if (!option) return;
  const val = Array.isArray(props.modelValue) ? [...props.modelValue] : [];
  if (!val.includes(option.id)) val.push(option.id);
  emit("update:modelValue", val);
};

defineExpose({ focus });
</script>

<template>
  <div class="multi-select-field" :class="{ 'is-readonly': readonly }">
    <template v-if="readonly">
      <div class="multi-select-readonly">
        <template v-if="selectedOptions.length > 0">
          <span
            v-for="option in selectedOptions"
            :key="option.id"
            class="select-tag"
            :style="{
              backgroundColor: option.color + '20',
              color: option.color,
              borderColor: option.color + '40',
            }">
            {{ option.name }}
          </span>
        </template>
        <span v-else class="empty-value">-</span>
      </div>
    </template>
    <template v-else>
      <MultiSelectDropdown
        ref="dropdownRef"
        v-model="localValue"
        :options="options"
        :placeholder="placeholder || t('field.placeholderSelect')"
        :allow-add-option="effectiveAllowAddOptions"
        @add-option="handleAddOption"
        @confirm="handleConfirm"
        @cancel="handleCancel" />
    </template>
  </div>
</template>

<style lang="scss" scoped>
@use "@/assets/styles/variables" as *;

.multi-select-field {
  width: 100%;

  &.is-readonly {
    .multi-select-readonly {
      padding: $spacing-sm;
      min-height: 32px;
      display: flex;
      flex-wrap: wrap;
      gap: 4px;
      align-items: center;
    }

    .empty-value {
      color: $text-disabled;
    }
  }

  .select-tag {
    display: inline-flex;
    align-items: center;
    padding: 2px 8px;
    border-radius: 4px;
    font-size: $font-size-sm;
    font-weight: 500;
    border: 1px solid;
    white-space: nowrap;
  }
}
</style>
