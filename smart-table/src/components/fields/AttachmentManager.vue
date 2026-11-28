<script setup lang="ts">
import { ref, computed, watch, onMounted, onUnmounted } from 'vue';
import { useI18n } from 'vue-i18n';
import { useRouter } from 'vue-router';
import { ElMessage, ElMessageBox } from 'element-plus';
import type { UploadFile } from 'element-plus';
import {
  UploadFilled,
  Document,
  Picture,
  VideoCamera,
  Headset,
  Delete,
  Download,
  View,
  Loading,
  ZoomIn,
  ZoomOut,
  RefreshRight,
  Close,
  FullScreen,
  ArrowLeft,
  ArrowRight
} from '@element-plus/icons-vue';
import type { FieldEntity } from '@/db/schema';
import type { CellValue } from '@/types';
import type { AttachmentFile, AttachmentFieldOptions } from '@/types/attachment';
import {
  DEFAULT_ATTACHMENT_LIMITS,
  formatFileSize,
  isImageFile,
  isVideoFile,
  isAudioFile,
  isPdfFile
} from '@/types/attachment';
import { attachmentService } from '@/db/services';
import { AttachmentError } from '@/utils/attachment';
import { useBaseStore } from '@/stores';

const baseStore = useBaseStore();

const { t } = useI18n();
const router = useRouter();

interface Props {
  field: FieldEntity;
  recordId?: string;
  modelValue: CellValue;
  position: { x: number; y: number };
}

const props = withDefaults(defineProps<Props>(), {});

const emit = defineEmits<{
  (e: 'update:modelValue', value: CellValue): void;
  (e: 'close'): void;
}>();

// 状态
const pasteTargetRef = ref<HTMLElement | null>(null);
const files = ref<AttachmentFile[]>([]);
const uploading = ref(false);
const uploadProgress = ref(0);
const currentUploadFile = ref('');
const previewVisible = ref(false);
const previewFile = ref<AttachmentFile | null>(null);
// 多图导航：图片列表与当前预览索引
const previewIndex = ref(0);
const previewImages = computed(() => files.value.filter(f => isImageFile(f)));
const hasMultipleImages = computed(() => previewImages.value.length > 1);
// 记录传入的 modelValue 是否为 ID 字符串数组，删除时保持相同格式回传
const modelValueIsIdArray = ref(false);

// 图片预览状态
const imageScale = ref(1);
const imagePosition = ref({ x: 0, y: 0 });
const isDragging = ref(false);
const dragStart = ref({ x: 0, y: 0 });

// 图片预览样式
const imagePreviewStyle = computed(() => ({
  transform: `scale(${imageScale.value}) translate(${imagePosition.value.x}px, ${imagePosition.value.y}px)`,
  cursor: isDragging.value ? 'grabbing' : 'grab'
}));

// 初始化预览
function initPreview() {
  imageScale.value = 1;
  imagePosition.value = { x: 0, y: 0 };
}

// 放大
function zoomIn() {
  if (imageScale.value < 5) {
    imageScale.value = Math.min(5, imageScale.value + 0.25);
  }
}

// 缩小
function zoomOut() {
  if (imageScale.value > 0.25) {
    imageScale.value = Math.max(0.25, imageScale.value - 0.25);
  }
}

// 重置缩放
function resetZoom() {
  imageScale.value = 1;
  imagePosition.value = { x: 0, y: 0 };
}

// 处理鼠标滚轮缩放
function handleImageWheel(e: WheelEvent) {
  e.preventDefault();
  if (e.deltaY < 0) {
    zoomIn();
  } else {
    zoomOut();
  }
}

// 开始拖拽
function startImageDrag(e: MouseEvent) {
  isDragging.value = true;
  dragStart.value = {
    x: e.clientX - imagePosition.value.x,
    y: e.clientY - imagePosition.value.y
  };
}

// 拖拽中
function handleImageDrag(e: MouseEvent) {
  if (!isDragging.value) return;
  imagePosition.value = {
    x: e.clientX - dragStart.value.x,
    y: e.clientY - dragStart.value.y
  };
}

// 停止拖拽
function stopImageDrag() {
  isDragging.value = false;
}

// 计算属性
const options = computed<AttachmentFieldOptions>(() => {
  return (props.field.options as AttachmentFieldOptions) || {};
});

const acceptTypes = computed(() => {
  const types = options.value.acceptTypes;
  return types?.join(',') || '*';
});

const maxSize = computed(() => {
  return options.value.maxSize ?? DEFAULT_ATTACHMENT_LIMITS.maxFileSize;
});

const maxCount = computed(() => {
  return options.value.maxCount ?? DEFAULT_ATTACHMENT_LIMITS.maxFileCount;
});

const canUpload = computed(() => {
  return files.value.length < maxCount.value;
});

const reachedMaxCount = computed(() => {
  return files.value.length >= maxCount.value;
});

// 监听值变化
watch(
  () => props.modelValue,
  async (newVal) => {
    // 解析可能的多种数据格式
    let items: any[] = [];
    if (Array.isArray(newVal)) {
      items = newVal;
    } else if (typeof newVal === 'string') {
      try { const p = JSON.parse(newVal); if (Array.isArray(p)) items = p; } catch {}
    } else if (newVal && typeof newVal === 'object') {
      items = [newVal];
    }

    // 记录原始值是否为 ID 字符串数组
    modelValueIsIdArray.value = items.length > 0 && items.every(item => typeof item === 'string');

    if (items.length > 0) {
      const processedFiles: AttachmentFile[] = [];

      for (const item of items) {
        if (typeof item === 'string') {
          try {
            const attachment = await attachmentService.getAttachment(item);
            if (attachment) {
              processedFiles.push({
                id: attachment.id,
                name: attachment.name,
                originalName: attachment.originalName,
                size: attachment.size,
                type: attachment.type,
                fileType: attachment.fileType as any,
                extension: attachment.extension,
                url: (attachment as any).url,
                thumbnail: attachment.thumbnail as any,
                createdAt: attachment.createdAt
              });
            }
          } catch (error) {
            console.error('获取附件详情失败:', item, error);
          }
        } else if (item && typeof item === 'object') {
          // 处理各种文件对象格式
          if (item.id) {
            // 标准格式：{ id, name, url, ... }
            processedFiles.push(item as AttachmentFile);
          } else if (item.fileId || item.uuid) {
            // 其他常见 ID 字段名
            processedFiles.push({ id: item.fileId || item.uuid, ...item } as unknown as AttachmentFile);
          } else if (item.name || item.fileName || item.originalName || item.url) {
            // 没有 ID 但有文件属性（兼容无 id 的缓存数据）
            processedFiles.push({
              id: item.url || item.name || item.fileName || item.originalName,
              name: item.name || item.fileName || item.originalName || '',
              originalName: item.originalName || item.name || item.fileName || '',
              size: item.size || 0,
              type: item.type || '',
              url: item.url || '',
              thumbnail: item.thumbnail || '',
              createdAt: item.createdAt || Date.now()
            } as AttachmentFile);
          }
        }
      }

      files.value = processedFiles;
    } else {
      files.value = [];
    }
  },
  { immediate: true }
);

// 获取文件图标
function getFileIcon(file: AttachmentFile) {
  if (isImageFile(file)) return Picture;
  if (isVideoFile(file)) return VideoCamera;
  if (isAudioFile(file)) return Headset;
  return Document;
}

// 获取文件图标颜色
function getFileIconColor(file: AttachmentFile): string {
  if (isImageFile(file)) return '#67C23A';
  if (isVideoFile(file)) return '#409EFF';
  if (isAudioFile(file)) return '#E6A23C';
  return '#909399';
}

// 格式化上传时间
function formatUploadTime(timestamp: number): string {
  const now = Date.now();
  const diff = now - timestamp;

  if (diff < 60000) return t('view.attachment.justNow');
  if (diff < 3600000) return t('view.attachment.minutesAgo', { count: Math.floor(diff / 60000) });
  if (diff < 86400000) return t('view.attachment.hoursAgo', { count: Math.floor(diff / 3600000) });
  if (diff < 604800000) return t('view.attachment.daysAgo', { count: Math.floor(diff / 86400000) });

  const date = new Date(timestamp);
  const year = date.getFullYear();
  const month = String(date.getMonth() + 1).padStart(2, '0');
  const day = String(date.getDate()).padStart(2, '0');
  const hours = String(date.getHours()).padStart(2, '0');
  const minutes = String(date.getMinutes()).padStart(2, '0');

  if (year === new Date(now).getFullYear()) {
    return `${month}-${day} ${hours}:${minutes}`;
  }
  return `${year}-${month}-${day} ${hours}:${minutes}`;
}

// 根据原始值格式构造回传的 modelValue：ID 数组或完整对象数组
function buildModelValue(): CellValue {
  if (modelValueIsIdArray.value) {
    return files.value.map(f => f.id);
  }
  return files.value;
}

function focusPasteTarget() {
  pasteTargetRef.value?.focus({ preventScroll: true });
}

function getClipboardFiles(event: ClipboardEvent): File[] {
  const filesFromDataTransfer = Array.from(event.clipboardData?.files || []);
  const seen = new Set(filesFromDataTransfer.map(f => `${f.name}:${f.size}:${f.lastModified}`));
  const result = [...filesFromDataTransfer];

  for (const item of Array.from(event.clipboardData?.items || [])) {
    if (item.kind !== 'file') continue;
    const file = item.getAsFile();
    if (!file) continue;
    const key = `${file.name}:${file.size}:${file.lastModified}`;
    if (seen.has(key)) continue;
    seen.add(key);
    result.push(file);
  }

  return result;
}

// 处理粘贴上传
function handlePaste(event: ClipboardEvent) {
  const pastedFiles = getClipboardFiles(event);
  if (pastedFiles.length === 0) return;
  event.preventDefault();
  void uploadFilesToField(pastedFiles);
}

// 处理上传
async function handleUpload(uploadFile: UploadFile) {
  if (uploadFile.raw) {
    await uploadFilesToField([uploadFile.raw]);
  }
}

async function uploadFilesToField(selectedFiles: File[]) {
  if (uploading.value || selectedFiles.length === 0) return;

  if (!props.recordId) {
    ElMessage.error(t('view.attachment.saveRecordFirst'));
    return;
  }

  if (reachedMaxCount.value) {
    ElMessage.warning(t('view.attachment.maxCountReached', { count: maxCount.value }));
    return;
  }

  const remaining = maxCount.value - files.value.length;
  const filesToUpload = selectedFiles.slice(0, remaining);
  if (filesToUpload.length < selectedFiles.length) {
    ElMessage.warning(t('view.attachment.pasteCountExceeded', { count: remaining }));
  }

  uploading.value = true;
  uploadProgress.value = 0;
  currentUploadFile.value = filesToUpload[0]?.name || '';

  try {
    const context = {
      recordId: props.recordId,
      fieldId: props.field.id,
      tableId: props.field.tableId,
      baseId: baseStore.currentBaseId || '',
      existingFiles: files.value
    };

    const uploadedFiles = await attachmentService.uploadFiles(
      filesToUpload,
      context,
      options.value,
      (progress, name) => {
        uploadProgress.value = progress;
        currentUploadFile.value = name;
      }
    );

    files.value = [...files.value, ...uploadedFiles];
    emit('update:modelValue', buildModelValue());

    if (uploadedFiles.length === 1) {
      ElMessage.success(t('view.attachment.fileUploadSuccess', { name: uploadedFiles[0].name }));
    } else {
      ElMessage.success(t('view.attachment.filesUploadSuccess', { count: uploadedFiles.length }));
    }
  } catch (error) {
    if (error instanceof AttachmentError) {
      ElMessage.error(error.message);
    } else {
      ElMessage.error(t('view.attachment.fileUploadFailed'));
      console.error('Upload error:', error);
    }
  } finally {
    uploading.value = false;
    uploadProgress.value = 0;
    currentUploadFile.value = '';
  }
}

// 处理删除
async function handleRemove(fileId: string) {
  try {
    await ElMessageBox.confirm(t('view.attachment.deleteAttachmentConfirm'), t('view.base.deleteTitle'), {
      confirmButtonText: t('view.base.confirmDelete'),
      cancelButtonText: t('view.cancel'),
      type: 'warning'
    });

    // 先调用后端删除附件文件，再清理本地缓存
    await attachmentService.deleteAttachment(fileId);

    files.value = files.value.filter(f => f.id !== fileId);
    emit('update:modelValue', buildModelValue());

    ElMessage.success(t('view.attachment.attachmentDeleted'));
  } catch (error) {
    if (error !== 'cancel') {
      ElMessage.error(t('view.attachment.deleteAttachmentFailed'));
      console.error('Delete error:', error);
    }
  }
}

// 处理下载
async function handleDownload(file: AttachmentFile) {
  try {
    await attachmentService.downloadAttachment(file.id);
  } catch (error) {
    if (error instanceof AttachmentError) {
      ElMessage.error(error.message);
    } else {
      ElMessage.error(t('view.attachment.downloadFailed'));
      console.error('Download error:', error);
    }
  }
}

// 确保图片/视频有原图 URL（高清预览），缺失时异步补齐
async function ensureImageUrl(file: AttachmentFile) {
  if ((isImageFile(file) || isVideoFile(file)) && !file.url) {
    try {
      const url = await attachmentService.getAttachmentUrl(file.id);
      file.url = url;
    } catch (error) {
      console.error('获取预览 URL 失败:', error);
    }
  }
}

// 处理预览
async function handlePreview(file: AttachmentFile) {
  previewFile.value = file;
  previewVisible.value = true;

  // 记录当前图片在图片列表中的位置，用于上一张/下一张导航
  const idx = previewImages.value.findIndex(f => f.id === file.id);
  previewIndex.value = idx >= 0 ? idx : 0;

  await ensureImageUrl(file);
}

// 上一张/下一张（仅图片之间循环切换）
function showPrevImage() {
  const len = previewImages.value.length;
  if (len < 2) return;
  switchPreviewImage((previewIndex.value - 1 + len) % len);
}

function showNextImage() {
  const len = previewImages.value.length;
  if (len < 2) return;
  switchPreviewImage((previewIndex.value + 1) % len);
}

function switchPreviewImage(index: number) {
  const target = previewImages.value[index];
  if (!target) return;
  isDragging.value = false;
  previewFile.value = target;
  previewIndex.value = index;
  initPreview();
  ensureImageUrl(target);
}

// 判断是否可以预览（图片/视频/音频）
function canPreview(file: AttachmentFile): boolean {
  return isImageFile(file) || isVideoFile(file) || isAudioFile(file);
}

// 判断是否为可预览类型（含 PDF）
function isPreviewable(file: AttachmentFile): boolean {
  return canPreview(file) || isPdfFile(file);
}

// 预览点击：PDF 打开新标签，其余走弹窗
function handlePreviewClick(file: AttachmentFile) {
  if (isPdfFile(file)) {
    openPdfNewTab(file);
  } else {
    handlePreview(file);
  }
}

// 在新标签页打开 PDF 预览页（保留原数据页可见）
function openPdfNewTab(file: AttachmentFile) {
  const query: Record<string, string> = { id: file.id, name: file.originalName };
  const href = router.resolve({ name: 'PdfPreview', query }).href;
  window.open(href, '_blank', 'noopener');
}

// 图片全屏
const imageWrapperRef = ref<HTMLElement | null>(null);
const isImageFullscreen = ref(false);
function toggleImageFullscreen() {
  const el = imageWrapperRef.value;
  if (!el) return;
  if (document.fullscreenElement) {
    document.exitFullscreen().catch(() => {});
  } else {
    el.requestFullscreen?.().catch(() => {});
  }
}
function onFullscreenChange() {
  isImageFullscreen.value = !!document.fullscreenElement;
}

// 关闭面板
function closePanel() {
  previewVisible.value = false;
  emit('close');
}

// 处理 Escape 键与图片预览键盘导航
function handleKeydown(e: KeyboardEvent) {
  if (e.key === 'Escape') {
    closePanel();
    return;
  }
  // 左右方向键：仅图片预览时响应
  if (previewVisible.value && previewFile.value && isImageFile(previewFile.value)) {
    if (e.key === 'ArrowLeft') showPrevImage();
    else if (e.key === 'ArrowRight') showNextImage();
  }
}

// 生命周期
onMounted(() => {
  document.addEventListener('keydown', handleKeydown);
  document.addEventListener('fullscreenchange', onFullscreenChange);
  pasteTargetRef.value?.focus({ preventScroll: true });
});

onUnmounted(() => {
  document.removeEventListener('keydown', handleKeydown);
  document.removeEventListener('fullscreenchange', onFullscreenChange);
  // 防御性兜底：确保卸载时移除可能残留的全局模态遮罩，避免页面卡死
  document.querySelectorAll('.attachment-manager-overlay').forEach((el) => el.remove());
});
</script>

<template>
  <teleport to="body">
    <!-- 遮罩层 -->
    <div class="attachment-manager-overlay" />

    <!-- 面板 -->
    <div
      ref="pasteTargetRef"
      class="attachment-manager-panel"
      tabindex="0"
      :style="{
        left: position.x + 'px',
        top: position.y + 'px'
      }"
      @click.stop="focusPasteTarget"
      @paste="handlePaste"
    >
      <!-- 面板头部 -->
      <div class="panel-header">
        <span class="panel-title">{{ t('view.attachment.attachmentManage') }}</span>
        <el-button
          class="panel-close-btn"
          link
          size="small"
          @click="closePanel"
        >
          <el-icon><Close /></el-icon>
        </el-button>
      </div>

      <!-- 面板内容 -->
      <div class="panel-body">
        <!-- 上传区域 -->
        <div v-if="canUpload" class="upload-area">
          <el-upload
            :auto-upload="false"
            :show-file-list="false"
            :accept="acceptTypes"
            :on-change="handleUpload"
            :disabled="uploading"
            drag
            multiple
            class="attachment-uploader"
          >
            <el-icon class="upload-icon" :class="{ 'is-uploading': uploading }">
              <UploadFilled v-if="!uploading" />
              <Loading v-else class="is-loading" />
            </el-icon>
            <div class="upload-text">
              <template v-if="!uploading">
                {{ t('view.attachment.dragOrClick') }}<em>{{ t('view.attachment.clickUpload') }}</em>
              </template>
              <template v-else>
                {{ t('view.attachment.uploading', { file: currentUploadFile, percent: uploadProgress }) }}
              </template>
            </div>
            <template #tip>
              <div class="upload-tip">
                <div>{{ t('view.attachment.fileMax', { size: formatFileSize(maxSize) }) }}<span v-if="maxCount">&nbsp;{{ t('view.attachment.maxFiles', { count: maxCount }) }}</span></div>
                <div>{{ t('view.attachment.pasteHint') }}</div>
              </div>
            </template>
          </el-upload>
        </div>
        <div v-else-if="reachedMaxCount" class="upload-limit-hint">
          {{ t('view.attachment.maxCountReached', { count: maxCount }) }}
        </div>

        <!-- 文件列表 -->
        <div v-if="files.length > 0" class="file-list">
          <div
            v-for="file in files"
            :key="file.id"
            class="file-item"
          >
            <!-- 文件预览图 -->
            <div
              class="file-preview"
              :class="{ 'is-clickable': isPreviewable(file) }"
              @click="isPreviewable(file) && handlePreviewClick(file)"
            >
              <img
                v-if="file.thumbnail"
                :src="file.thumbnail"
                class="file-thumbnail"
                :alt="file.originalName"
              />
              <div
                v-else
                class="file-icon-wrapper"
                :style="{ backgroundColor: getFileIconColor(file) + '20' }"
              >
                <el-icon class="file-icon" :style="{ color: getFileIconColor(file) }">
                  <component :is="getFileIcon(file)" />
                </el-icon>
              </div>
            </div>

            <!-- 文件信息 -->
            <div class="file-info">
              <span class="file-name" :title="file.originalName">{{ file.originalName }}</span>
              <div class="file-meta">
                <span class="file-size">{{ formatFileSize(file.size) }}</span>
                <span class="file-time">{{ formatUploadTime(file.createdAt) }}</span>
              </div>
            </div>

            <!-- 文件操作 -->
            <div class="file-actions">
              <el-button
                v-if="isPreviewable(file)"
                link
                size="small"
                @click="handlePreviewClick(file)"
              >
                <el-icon><View /></el-icon>
              </el-button>
              <el-button link size="small" @click="handleDownload(file)">
                <el-icon><Download /></el-icon>
              </el-button>
              <el-button
                link
                size="small"
                type="danger"
                @click="handleRemove(file.id)"
              >
                <el-icon><Delete /></el-icon>
              </el-button>
            </div>
          </div>
        </div>

        <!-- 空状态 -->
        <div v-else class="empty-state">
          <el-icon class="empty-icon"><Document /></el-icon>
          <span class="empty-text">{{ t('view.attachment.noAttachment') }}</span>
        </div>
      </div>
    </div>
  </teleport>

    <!-- 预览对话框 - 独立于面板之外，避免被面板 CSS 约束尺寸 -->
    <el-dialog
      v-model="previewVisible"
      :title="previewFile?.originalName || t('view.attachment.previewTitle')"
      width="90%"
      top="5vh"
      fullscreen
      destroy-on-close
      append-to-body
      class="attachment-preview-dialog"
      @opened="initPreview"
    >
      <div v-if="previewFile" class="preview-content">
        <!-- 图片预览 -->
        <div v-if="isImageFile(previewFile)" class="image-preview-container">
          <div ref="imageWrapperRef" class="image-preview-wrapper" @wheel="handleImageWheel">
            <img
              :src="previewFile.url || previewFile.thumbnail"
              class="preview-image"
              :alt="previewFile.originalName"
              :style="imagePreviewStyle"
              @mousedown="startImageDrag"
              @mousemove="handleImageDrag"
              @mouseup="stopImageDrag"
              @mouseleave="stopImageDrag"
            />
            <!-- 上一张/下一张导航按钮 -->
            <template v-if="hasMultipleImages">
              <el-tooltip :content="t('view.attachment.prevImage')" placement="top">
                <button class="image-nav-btn is-prev" type="button" @click.stop="showPrevImage">
                  <el-icon><ArrowLeft /></el-icon>
                </button>
              </el-tooltip>
              <el-tooltip :content="t('view.attachment.nextImage')" placement="top">
                <button class="image-nav-btn is-next" type="button" @click.stop="showNextImage">
                  <el-icon><ArrowRight /></el-icon>
                </button>
              </el-tooltip>
            </template>
          </div>
          <div class="preview-toolbar">
            <span v-if="hasMultipleImages" class="image-counter">{{ previewIndex + 1 }} / {{ previewImages.length }}</span>
            <el-button-group>
              <el-button size="small" @click="zoomOut">
                <el-icon><ZoomOut /></el-icon>
              </el-button>
              <el-button size="small" disabled>{{ Math.round(imageScale * 100) }}%</el-button>
              <el-button size="small" @click="zoomIn">
                <el-icon><ZoomIn /></el-icon>
              </el-button>
              <el-button size="small" @click="resetZoom">
                <el-icon><RefreshRight /></el-icon> {{ t('view.attachment.resetZoom') }}
              </el-button>
            </el-button-group>
            <el-button size="small" @click="toggleImageFullscreen">
              <el-icon><FullScreen /></el-icon> {{ isImageFullscreen ? t('view.attachment.exitFullscreen') : t('view.attachment.fullscreen') }}
            </el-button>
            <el-button size="small" type="primary" @click="handleDownload(previewFile)">
              <el-icon><Download /></el-icon> {{ t('view.attachment.download') }}
            </el-button>
          </div>
        </div>
        <!-- 视频预览 -->
        <video
          v-else-if="isVideoFile(previewFile)"
          controls
          class="preview-video"
        >
          <source :src="previewFile.url" :type="previewFile.type" />
          {{ t('view.attachment.browserNoVideo') }}
        </video>
        <!-- 音频预览 -->
        <audio
          v-else-if="isAudioFile(previewFile)"
          controls
          class="preview-audio"
        >
          <source :src="previewFile.url" :type="previewFile.type" />
          {{ t('view.attachment.browserNoAudio') }}
        </audio>
        <!-- 其他文件 -->
        <div v-else class="preview-other">
          <el-icon size="64"><Document /></el-icon>
          <p>{{ t('view.attachment.previewNotSupported') }}</p>
          <el-button type="primary" @click="handleDownload(previewFile)">
            {{ t('view.attachment.downloadFile') }}
          </el-button>
        </div>
      </div>
    </el-dialog>
</template>

<style lang="scss" scoped>
@use "@/assets/styles/variables" as *;

.attachment-manager-overlay {
  position: fixed;
  top: 0;
  left: 0;
  width: 100%;
  height: 100%;
  background-color: rgba(0, 0, 0, 0.3);
  z-index: 1998;
}

.attachment-manager-panel {
  outline: none;
  position: fixed;
  z-index: 1999;
  max-width: 420px;
  width: 380px;
  max-height: 480px;
  overflow: hidden;
  display: flex;
  flex-direction: column;
  background-color: $surface-color;
  border-radius: $border-radius-lg;
  box-shadow: $shadow-xl;
  transform: translateY(0);
}

.panel-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: $spacing-md $spacing-lg;
  border-bottom: 1px solid $border-color;
  flex-shrink: 0;
}

.panel-title {
  font-size: $font-size-base;
  font-weight: 600;
  color: $text-primary;
}

.panel-close-btn {
  color: $text-disabled;

  &:hover {
    color: $text-primary;
  }
}

.panel-body {
  flex: 1;
  overflow-y: auto;
  padding: $spacing-md $spacing-lg;
}

.upload-limit-hint {
  margin-bottom: $spacing-md;
  padding: $spacing-md;
  border: 1px dashed var(--el-border-color);
  border-radius: $border-radius-md;
  color: $text-disabled;
  font-size: $font-size-xs;
  text-align: center;
}

.upload-area {
  margin-bottom: $spacing-md;

  :deep(.el-upload-dragger) {
    padding: $spacing-lg;
    border-radius: $border-radius-md;
    border-style: dashed;
    transition: all 0.3s ease;

    &:hover {
      border-color: $primary-color;
    }

    &.is-dragover {
      border-color: $primary-color;
      background-color: rgba($primary-color, 0.05);
    }
  }

  .upload-icon {
    font-size: 28px;
    color: $text-disabled;
    margin-bottom: $spacing-xs;
    transition: all 0.3s ease;

    &.is-uploading {
      color: $primary-color;
    }

    &.is-loading {
      animation: rotating 2s linear infinite;
    }
  }

  .upload-text {
    font-size: $font-size-sm;
    color: $text-secondary;
    text-align: center;

    em {
      color: $primary-color;
      font-style: normal;
      font-weight: 500;
      cursor: pointer;

      &:hover {
        text-decoration: underline;
      }
    }
  }

  .upload-tip {
    font-size: $font-size-xs;
    color: $text-disabled;
    margin-top: $spacing-xs;
    text-align: center;
    line-height: 1.5;
  }
}

.file-list {
  display: flex;
  flex-direction: column;
  gap: $spacing-xs;
}

.file-item {
  display: flex;
  align-items: center;
  gap: $spacing-sm;
  padding: $spacing-sm;
  background-color: $bg-color;
  border-radius: $border-radius-sm;
  border: 1px solid $border-color;
  transition: all 0.2s ease;

  &:hover {
    border-color: $primary-color;
    background-color: rgba($primary-color, 0.02);
  }
}

.file-preview {
  width: 36px;
  height: 36px;
  display: flex;
  align-items: center;
  justify-content: center;
  background-color: $surface-color;
  border-radius: $border-radius-sm;
  overflow: hidden;
  flex-shrink: 0;

  &.is-clickable {
    cursor: pointer;

    &:hover {
      opacity: 0.8;
    }
  }
}

.file-thumbnail {
  width: 100%;
  height: 100%;
  object-fit: cover;
}

.file-icon-wrapper {
  width: 100%;
  height: 100%;
  display: flex;
  align-items: center;
  justify-content: center;
  border-radius: $border-radius-sm;
}

.file-icon {
  font-size: 20px;
}

.file-info {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.file-name {
  font-size: $font-size-sm;
  color: $text-primary;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.file-meta {
  display: flex;
  align-items: center;
  gap: $spacing-sm;
  font-size: $font-size-xs;
  color: $text-disabled;
}

.file-time {
  &::before {
    content: '·';
    margin-right: $spacing-sm;
  }
}

.file-actions {
  display: flex;
  gap: 2px;
  opacity: 0;
  transition: opacity 0.2s ease;

  .file-item:hover & {
    opacity: 1;
  }
}

.empty-state {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: $spacing-sm;
  padding: $spacing-3xl $spacing-md;
  color: $text-disabled;
}

.empty-icon {
  font-size: 40px;
}

.empty-text {
  font-size: $font-size-sm;
}

// 预览对话框样式
:deep(.attachment-preview-dialog) {
  .el-dialog__body {
    padding: 0;
  }
}

.preview-content {
  display: flex;
  align-items: center;
  justify-content: center;
  min-height: 300px;
  background-color: #f5f5f5;
  padding: $spacing-lg;
}

.preview-image {
  max-width: 100%;
  max-height: 70vh;
  object-fit: contain;
}

.preview-video {
  max-width: 100%;
  max-height: 70vh;
}

.preview-audio {
  width: 100%;
  max-width: 500px;
}

.preview-other {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: $spacing-md;
  color: $text-secondary;
}

// 图片预览容器
.image-preview-container {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: $spacing-md;
  width: 100%;
  max-height: 80vh;
}

.image-preview-wrapper {
  flex: 1;
  position: relative;
  display: flex;
  align-items: center;
  justify-content: center;
  width: 100%;
  min-height: 400px;
  overflow: hidden;
  background-color: #1a1a1a;
  border-radius: $border-radius-md;

  img {
    max-width: 100%;
    max-height: 70vh;
    object-fit: contain;
    transition: transform 0.1s ease;
    user-select: none;
  }
}

// 图片导航按钮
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
    left: $spacing-lg;
  }

  &.is-next {
    right: $spacing-lg;
  }
}

.image-counter {
  font-size: $font-size-sm;
  color: $text-secondary;
  min-width: 48px;
  text-align: center;
}

.image-preview-wrapper:fullscreen {
  border-radius: 0;

  img {
    width: 100%;
    height: 100%;
    max-height: none;
    object-fit: contain;
  }
}

:deep(.attachment-preview-dialog.is-fullscreen) {
  .el-dialog__body {
    height: 100%;
  }
}

.preview-toolbar {
  display: flex;
  align-items: center;
  gap: $spacing-md;
  padding: $spacing-sm $spacing-md;
  background-color: $surface-color;
  border-radius: $border-radius-md;
  box-shadow: $shadow-sm;
}

@keyframes rotating {
  from {
    transform: rotate(0deg);
  }
  to {
    transform: rotate(360deg);
  }
}
</style>

<!-- 非 scoped 样式：保证预览对话框在面板之上 -->
<style lang="scss">
.attachment-preview-dialog.el-dialog {
  z-index: 10001 !important;
}

.el-overlay:has(.attachment-preview-dialog) {
  z-index: 10000 !important;
}
</style>