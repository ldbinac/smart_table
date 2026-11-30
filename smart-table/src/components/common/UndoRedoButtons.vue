<template>
  <el-button-group>
    <el-tooltip :content="t('view.undoTooltip')" placement="bottom">
      <el-button size="default" :disabled="!state.canUndo" @click="handleUndo">
        <el-icon><RefreshLeft /></el-icon>
      </el-button>
    </el-tooltip>
    <el-tooltip :content="t('view.redoTooltip')" placement="bottom">
      <el-button size="default" :disabled="!state.canRedo" @click="handleRedo">
        <el-icon><RefreshRight /></el-icon>
      </el-button>
    </el-tooltip>
  </el-button-group>
</template>

<script setup lang="ts">
import { useI18n } from 'vue-i18n'
import { RefreshLeft, RefreshRight } from '@element-plus/icons-vue'
import { undoRedoManager } from '@/services/undoRedoManager'

const { t } = useI18n()
const state = undoRedoManager.state

const handleUndo = () => undoRedoManager.undo()
const handleRedo = () => undoRedoManager.redo()
</script>
