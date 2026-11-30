<template>
  <div ref="editorRootRef" class="document-editor">
    <!-- 编辑器头部 -->
    <div class="document-editor__header">
      <el-input
        v-model="documentName"
        class="document-editor__title"
        :placeholder="t('document.titlePlaceholder')"
        @blur="handleSaveName"
      />
      <div class="document-editor__save-status">
        <span v-if="saveStatus === 'saved'" class="save-status saved">{{ t('document.saved') }}</span>
        <span v-else-if="saveStatus === 'saving'" class="save-status saving">{{ t('document.saving') }}</span>
        <span v-else-if="saveStatus === 'unsaved'" class="save-status unsaved">{{ t('document.unsavedChanges') }}</span>
      </div>
      <div class="document-editor__actions">
        <el-button
          :disabled="!canUndoDoc"
          :title="t('document.undo')"
          @click="handleUndo">
          <el-icon><RefreshLeft /></el-icon>
        </el-button>
        <el-button
          :disabled="!canRedoDoc"
          :title="t('document.redo')"
          @click="handleRedo">
          <el-icon><RefreshRight /></el-icon>
        </el-button>
        <el-button @click="handleShowVersionHistory">
          <el-icon><Clock /></el-icon>
          {{ t('document.versionHistory') }}
        </el-button>
        <el-button @click="handleExportPdf">
          <el-icon><Download /></el-icon>
          {{ t('document.exportPdf') }}
        </el-button>
        <el-button @click="toggleFullscreen">
          <el-icon><FullScreen v-if="!isFullscreen" /><Crop v-else /></el-icon>
          {{ isFullscreen ? t('document.exitFullscreen') : t('document.fullscreen') }}
        </el-button>
        <el-button type="primary" @click="handleSave">
          <el-icon><FolderChecked /></el-icon>
          {{ t('document.save') }}
        </el-button>
      </div>
    </div>

    <!-- 编辑器主体 -->
    <div class="document-editor__main">
      <!-- 编辑器区域（工具栏 + 内容区横向布局） -->
      <div ref="containerRef" class="document-editor__container">
        <div ref="editorRef" class="document-editor__content"></div>
        <!-- 左侧：文档标题列表导航，定位在编辑内容区左侧 -->
        <div class="document-editor__header-list">
          <p class="document-editor__header-list-title">{{ t('document.outline') }}</p>
          <div ref="headerListRef" class="document-editor__header-list-wrapper"></div>
        </div>
      </div>
    </div>

    <!-- 版本历史侧边栏 -->
    <el-drawer
      v-model="versionHistoryVisible"
      :title="t('document.versionHistory')"
      size="400px"
      destroy-on-close
    >
      <DocumentVersionHistory
        :document-id="props.document.id"
        @close="versionHistoryVisible = false"
        @restore="handleVersionRestored"
      />
    </el-drawer>
  </div>
</template>

<script setup lang="ts">
import { ref, onMounted, onBeforeUnmount, watch, nextTick } from 'vue';
import { useI18n } from 'vue-i18n';
import { getI18nLanguage } from '@/i18n';
import { Download, Clock, FullScreen, Crop, FolderChecked, RefreshLeft, RefreshRight } from '@element-plus/icons-vue';
import debounce from 'lodash-es/debounce';
import FluentEditor from '@opentiny/fluent-editor';
import '@opentiny/fluent-editor/style.css';
import MarkdownShortcuts from 'quill-markdown-shortcuts';
import HeaderList from 'quill-header-list';
import { HeaderWithIDFixed } from '@/utils/quillHeaderFix';
import QuillToolbarTip, { createI18nToolbarTipMap } from 'quill-toolbar-tip';
import 'quill-toolbar-tip/dist/index.css';
import 'quill-table-up/index.css';
import 'quill-table-up/table-creator.css';
import { documentApiService } from '@/services/api/documentApiService';
import { uploadFile } from '@/services/api/attachmentApiService';
import { ElMessage } from 'element-plus';
import DocumentVersionHistory from './DocumentVersionHistory.vue';
import type { Document } from '@/types/document';
import type { DocumentVersion } from '@/types/documentVersion';

// 注册 Markdown 模块
FluentEditor.register('modules/markdownShortcuts', MarkdownShortcuts);
// 注册 HeaderList 模块（注册 HeaderWithID 格式 + 工具栏按钮）
FluentEditor.register('modules/header-list', HeaderList, true);
// 覆盖 HeaderWithID，修复工具栏传入字符串标题 value 时生成 <undefined> 节点的问题
FluentEditor.register({ 'formats/header': HeaderWithIDFixed }, true);
// 注册工具栏提示模块
FluentEditor.register({ [`modules/${QuillToolbarTip.moduleName}`]: QuillToolbarTip }, true);

// 基于官方语言包构建 toolbar 嵌套键，供 createI18nToolbarTipMap 使用
// 官方翻译使用扁平键（如 bold、list-ordered），toolbar-tip 需要 toolbar.bold、toolbar.list.ordered
const toolbarI18nMessages = {
  'zh-CN': {
    toolbar: {
      'format-painter': '格式刷',
      'header-list': '标题列表',
      header: { '': '正文', '1': '标题1', '2': '标题2', '3': '标题3', '4': '标题4', '5': '标题5', '6': '标题6' },
      size: { '': '字体大小', '12px': '12px', '13px': '13px', '14px': '14px', '15px': '15px', '16px': '16px', '19px': '19px', '22px': '22px', '24px': '24px', '29px': '29px', '32px': '32px', '40px': '40px', '48px': '48px' },
      bold: '粗体',
      italic: '斜体',
      underline: '下划线',
      strike: '删除线',
      script: { sub: '下标', super: '上标' },
      code: '行内代码',
      color: '字体颜色',
      background: '背景色',
      align: { '': '左对齐', center: '居中对齐', right: '右对齐', justify: '两端对齐' },
      list: { ordered: '有序列表', bullet: '无序列表', check: '任务列表' },
      indent: { '-1': '减少缩进', '+1': '增加缩进' },
      'line-height': { '': '行距', '1': '1倍行距', '1.15': '1.15倍行距', '1.5': '1.5倍行距', '2': '2倍行距', '2.5': '2.5倍行距', '3': '3倍行距' },
      link: '超链接',
      blockquote: '引用',
      divider: '分割线',
      'code-block': '代码块',
      image: '图片',
      video: '视频',
      'table-up': { '': '表格' },
      clean: '清除格式',
    }
  },
  'en-US': {
    toolbar: {
      'format-painter': 'Format Painter',
      'header-list': 'Heading List',
      header: { '': 'Normal', '1': 'Heading 1', '2': 'Heading 2', '3': 'Heading 3', '4': 'Heading 4', '5': 'Heading 5', '6': 'Heading 6' },
      size: { '': 'Font Size', '12px': '12px', '13px': '13px', '14px': '14px', '15px': '15px', '16px': '16px', '19px': '19px', '22px': '22px', '24px': '24px', '29px': '29px', '32px': '32px', '40px': '40px', '48px': '48px' },
      bold: 'Bold',
      italic: 'Italic',
      underline: 'Underline',
      strike: 'Strikethrough',
      script: { sub: 'Subscript', super: 'Superscript' },
      code: 'Inline Code',
      color: 'Text Color',
      background: 'Background Color',
      align: { '': 'Left Align', center: 'Center Align', right: 'Right Align', justify: 'Justify' },
      list: { ordered: 'Ordered List', bullet: 'Bullet List', check: 'Task List' },
      indent: { '-1': 'Decrease Indent', '+1': 'Increase Indent' },
      'line-height': { '': 'Line Height', '1': '1.0', '1.15': '1.15', '1.5': '1.5', '2': '2.0', '2.5': '2.5', '3': '3.0' },
      link: 'Link',
      blockquote: 'Blockquote',
      divider: 'Divider',
      'code-block': 'Code Block',
      image: 'Image',
      video: 'Video',
      'table-up': { '': 'Table' },
      clean: 'Clear Formatting',
    }
  }
};

// 使用 createI18nToolbarTipMap 生成基于 i18n 的提示映射
// 传入自定义 formats 以覆盖 divider、table-up、line-height 等不在默认列表中的按钮
const toolbarTipTextMap = createI18nToolbarTipMap({
  formats: {
    simple: ['format-painter', 'header-list', 'bold', 'italic', 'underline', 'strike', 'color', 'background', 'blockquote', 'code-block', 'code', 'link', 'image', 'video', 'formula', 'clean', 'divider'],
    withValues: {
      list: ['ordered', 'bullet', 'check'],
      script: ['sub', 'super'],
      indent: ['-1', '+1'],
      header: ['', '1', '2', '3', '4', '5', '6'],
      align: ['', 'center', 'right', 'justify'],
      size: ['12px', '13px', '14px', '15px', '16px', '19px', '22px', '24px', '29px', '32px', '40px', '48px'],
      'line-height': ['1', '1.15', '1.5', '2', '2.5', '3'],
      'table-up': [''],
      
    }
  }
});

const { t } = useI18n();

const props = defineProps<{
  document: Document;
  baseId: string;
}>();

const emit = defineEmits<{
  (e: 'save', doc: Document): void;
  (e: 'export-pdf'): void;
  (e: 'restored'): void;
}>();

const editorRef = ref<HTMLDivElement>();
const headerListRef = ref<HTMLDivElement>();
const containerRef = ref<HTMLDivElement>();
const editorRootRef = ref<HTMLElement>();
const documentName = ref(props.document.name);
const versionHistoryVisible = ref(false);
const isFullscreen = ref(false);
const saveStatus = ref<'saved' | 'saving' | 'unsaved'>('saved');

// 撤销/重做：基于 Quill(FluentEditor) 内置 history 模块
const canUndoDoc = ref(false);
const canRedoDoc = ref(false);

type HistoryModule = {
  undo(): void;
  redo(): void;
  stack?: { undo?: unknown[]; redo?: unknown[] };
};

const getHistoryModule = (): HistoryModule | undefined =>
  (editor as unknown as { history?: HistoryModule } | null)?.history;

const syncHistoryStackState = () => {
  const history = getHistoryModule();
  canUndoDoc.value = (history?.stack?.undo?.length ?? 0) > 0;
  canRedoDoc.value = (history?.stack?.redo?.length ?? 0) > 0;
};

const handleUndo = () => {
  getHistoryModule()?.undo();
  syncHistoryStackState();
};

const handleRedo = () => {
  getHistoryModule()?.redo();
  syncHistoryStackState();
};
const savedContent = ref(props.document.content);
// 乐观锁基准时间：始终保存服务端最近一次返回的 updatedAt。
// 若保存后不刷新，下一次保存会把过期的时间戳发给后端，被判定为版本冲突（409）。
const baselineUpdatedAt = ref<string | number | undefined>(props.document.updatedAt);

// 生成传给后端的 expected_updated_at（统一为 ISO 字符串）
const getExpectedUpdatedAt = (): string | undefined => {
  const value = baselineUpdatedAt.value ?? props.document.updatedAt;
  if (value === undefined || value === null || value === '') return undefined;
  return typeof value === 'number' ? new Date(value).toISOString() : String(value);
};

// 用服务端返回的最新文档刷新乐观锁基准
const refreshBaseline = (doc?: Document | null) => {
  const latest = doc?.updatedAt ?? doc?.updated_at;
  if (latest !== undefined && latest !== null && latest !== '') {
    baselineUpdatedAt.value = latest;
  }
};
let isSaving = false;
let editor: FluentEditor | null = null;
let scrollContainer: HTMLElement | null = null;
let scrollHandler: (() => void) | null = null;
let headerClickHandler: ((e: MouseEvent) => void) | null = null;
let textChangeHandler: (() => void) | null = null;
let updateTimer: ReturnType<typeof setTimeout> | null = null;
let currentHighlightId = '';
let resizeObserver: ResizeObserver | null = null;

// 动态计算导航目录位置：始终在工具栏下方
const updateHeaderListPosition = () => {
  if (!containerRef.value || !editor) return;

  const toolbar = containerRef.value.querySelector('.ql-toolbar') as HTMLElement;
  const headerList = containerRef.value.querySelector('.document-editor__header-list') as HTMLElement;
  if (!toolbar || !headerList) return;

  const toolbarHeight = toolbar.offsetHeight;
  headerList.style.top = `${toolbarHeight}px`;
  headerList.style.height = `calc(100% - ${toolbarHeight}px)`;
};

// 加载内容到编辑器的函数
const loadContentToEditor = async (doc: Document) => {
  if (!editor) return;

  const contentFormat = doc.contentFormat || doc.content_format || 'delta';
  const content = doc.content;

  console.log('[DocumentEditor] 加载内容到编辑器', {
    docId: doc.id,
    content,
    contentFormat,
    rawDoc: doc
  });

  try {
    if (contentFormat === 'delta') {
      const parsedContent = JSON.parse(content);
      editor.setContents(parsedContent);
    } else {
      // HTML 格式：使用 clipboard API 加载
      (editor as any).clipboard.dangerouslyPasteHTML(content);
    }
  } catch (e) {
    console.error('[DocumentEditor] setContents 失败，尝试回退加载:', e);
    // setContents 失败时（如表格 blot 不兼容导致 sortMergeChildren 报错），
    // 回退到 dangerouslyPasteHTML 方式加载
    try {
      if (contentFormat === 'delta') {
        const parsedContent = JSON.parse(content);
        // 将 Delta 转为 HTML 后通过 clipboard 加载
        const { QuillDeltaToHtmlConverter } = await import('quill-delta-to-html');
        const converter = new QuillDeltaToHtmlConverter(parsedContent.ops || parsedContent, {});
        const html = converter.convert();
        (editor as any).clipboard.dangerouslyPasteHTML(html);
      }
    } catch (e2) {
      console.error('[DocumentEditor] 回退加载也失败:', e2);
    }
  }
};

// 计算标题相对于滚动容器顶部的偏移位置
const getHeaderOffsetTop = (headerEl: HTMLElement, container: HTMLElement): number => {
  const containerRect = container.getBoundingClientRect();
  const headerRect = headerEl.getBoundingClientRect();
  return headerRect.top - containerRect.top + container.scrollTop;
};

// 实时重建标题列表（全量替换，避免 quill-header-list update 方法的 bug）
const rebuildHeaderList = () => {
  if (!editor || !headerListRef.value) return;

  const quillRoot = editor.root;
  const headers = quillRoot.querySelectorAll<HTMLElement>(':scope > h1, :scope > h2, :scope > h3, :scope > h4, :scope > h5, :scope > h6');

  const wrapper = headerListRef.value;
  // 清空现有列表
  wrapper.innerHTML = '';

  if (headers.length === 0) {
    const emptyTip = document.createElement('div');
    emptyTip.className = 'header-list-empty';
    emptyTip.textContent = t('document.noHeadings');
    wrapper.appendChild(emptyTip);
    return;
  }

  const listRoot = document.createElement('div');
  listRoot.classList.add('hl-header-list');

  headers.forEach(headerEl => {
    const tagName = headerEl.tagName.toLowerCase();
    const level = parseInt(tagName.replace('h', ''), 10);
    const id = headerEl.getAttribute('data-block-id') || '';
    const text = headerEl.textContent || '';

    const item = document.createElement('div');
    item.classList.add('hl-header-list__item', `level-${level}`);
    item.dataset.id = id;
    item.textContent = text;

    // 恢复之前的高亮状态
    if (id === currentHighlightId) {
      item.classList.add('is-highlight');
    }

    listRoot.appendChild(item);
  });

  wrapper.appendChild(listRoot);
};

// 节流的标题列表更新（避免频繁重建导致性能问题）
const scheduleHeaderListUpdate = () => {
  if (updateTimer) clearTimeout(updateTimer);
  updateTimer = setTimeout(() => {
    rebuildHeaderList();
  }, 300);
};

// 滚动高亮：检测当前视口内最顶部的标题并高亮
const handleScrollHighlight = () => {
  if (!editor || !headerListRef.value || !scrollContainer) return;

  const scrollTop = scrollContainer.scrollTop;
  const headerItems = headerListRef.value.querySelectorAll<HTMLElement>('.hl-header-list__item');
  if (headerItems.length === 0) return;

  const quillRoot = editor.root;
  const headers = quillRoot.querySelectorAll<HTMLElement>(':scope > h1, :scope > h2, :scope > h3, :scope > h4, :scope > h5, :scope > h6');

  // 找到当前视口顶部对应的标题
  let activeId = '';
  for (let i = headers.length - 1; i >= 0; i--) {
    const headerEl = headers[i];
    const offsetTop = getHeaderOffsetTop(headerEl, scrollContainer);
    if (offsetTop <= scrollTop + 40) {
      activeId = headerEl.getAttribute('data-block-id') || '';
      break;
    }
  }

  // 记住当前高亮 ID，供 rebuildHeaderList 恢复
  currentHighlightId = activeId;

  // 更新高亮状态
  headerItems.forEach(item => {
    if (item.dataset.id === activeId) {
      item.classList.add('is-highlight');
    } else {
      item.classList.remove('is-highlight');
    }
  });
};

// 点击标题导航：平滑滚动到对应标题位置
const handleHeaderClick = (e: MouseEvent) => {
  const target = e.target as HTMLElement;
  if (!target || !target.classList.contains('hl-header-list__item')) return;

  const id = target.dataset.id;
  if (!id || !editor || !scrollContainer) return;

  const quillRoot = editor.root;
  const headerEl = quillRoot.querySelector(`:scope > h1[data-block-id="${id}"], :scope > h2[data-block-id="${id}"], :scope > h3[data-block-id="${id}"], :scope > h4[data-block-id="${id}"], :scope > h5[data-block-id="${id}"], :scope > h6[data-block-id="${id}"]`) as HTMLElement;
  if (!headerEl) return;

  const offsetTop = getHeaderOffsetTop(headerEl, scrollContainer);

  scrollContainer.scrollTo({
    top: offsetTop - 20,
    behavior: 'smooth'
  });
};

onMounted(async () => {
  if (!editorRef.value || !headerListRef.value || !containerRef.value) return;

  console.log('[DocumentEditor] 初始化编辑器');

  // 动态导入表格模块（SSR 兼容）
  const { defaultCustomSelect, TableUp, TableSelection, TableMenuContextmenu, TableResizeLine } = await import('quill-table-up');
  const { generateTableUp } = await import('@opentiny/fluent-editor');
  // 注册表格模块
  FluentEditor.register({ 'modules/table-up': generateTableUp(TableUp) }, true);

  editor = new FluentEditor(editorRef.value, {
    theme: 'snow',
    placeholder: t('document.editorPlaceholder'),
    modules: {
      toolbar: [
        ['format-painter',
         { 'header': [1, 2, 3, 4, 5, false] }],
        [{ size: ['12px', '13px', '14px', '15px', '16px', '19px', '22px', '24px', '29px', '32px', '40px', '48px'] },
         'bold', 'italic', 'underline', 'strike',
         { script: 'super' }, { script: 'sub' },
         'code',
         { 'color': [] }, { 'background': [] }],
        [{ 'align': [] },
         { 'list': 'ordered' }, { 'list': 'bullet' }, { list: 'check' },
         { 'indent': '-1' }, { 'indent': '+1' },
         { 'line-height': ['1', '1.15', '1.5', '2', '2.5', '3'] },
        ],
        ['link', 'image', 
        //  'video', 
         'blockquote', 'divider', 'code-block'],
        [{ 'table-up': [] }],
        ['clean'],
      ],
      uploader: {
        mimetypes: {
          image: ['image/png', 'image/jpeg', 'image/gif', 'image/webp']
        },
        maxSize: 10 * 1024 * 1024, // 10MB
        multiple: false,
        handler: async (_range, files) => {
          const urls: string[] = [];
          for (const file of files) {
            try {
              const result = await uploadFile(file, {
                table_id: props.baseId,
                record_id: 'document',
                field_id: 'content'
              });
              urls.push(result.attachment.url || '');
            } catch (error) {
              ElMessage.error(t('document.imageUploadFailed'));
              console.error('Image upload error:', error);
            }
          }
          return urls;
        }
      },
      markdownShortcuts: {},
      // header-list 模块仅用于注册 HeaderWithID 格式和工具栏按钮
      // 标题列表的构建和更新由自定义逻辑处理
      'header-list': {
        container: headerListRef.value,
        scrollContainer: containerRef.value
      },
      // 表格模块：右键菜单 + 单元格选择 + 大小调整
      // full: true 使用百分比列宽，表格自适应容器宽度
      'table-up': {
        full: true,
        customSelect: defaultCustomSelect,
        modules: [
          { module: TableSelection },
          { module: TableMenuContextmenu },
          { module: TableResizeLine },
        ],
      },
      // 国际化：根据当前语言设置，并注入 toolbar 嵌套键供 toolbar-tip 模块使用
      i18n: {
        locale: getI18nLanguage(),
        messages: toolbarI18nMessages,
      },
      // 工具栏提示
      [QuillToolbarTip.moduleName]: {
        tipTextMap: toolbarTipTextMap,
      },
      counter: {
        count: 25000,
      },
    }
  });

  // 实际滚动容器是 .ql-editor（Quill 编辑器自带 overflow-y: auto）
  scrollContainer = editor.root;

  // 触发 i18n 初始化：设置 locale 会触发 I18N_LOCALE_CHANGE 事件，
  // Snow 主题监听此事件来更新工具栏文本
  const i18nModule = editor.getModule('i18n') as { setLocale: (locale: string) => void };
  if (i18nModule) {
    i18nModule.setLocale(getI18nLanguage());
  }

  // 编辑器初始化完成后立即加载内容
  loadContentToEditor(props.document);

  // 自动显示标题列表（模块默认隐藏）
  const headerListModule = editor.getModule('header-list') as { show: () => void };
  if (headerListModule) {
    headerListModule.show();
  }

  // 监听编辑器内容变化，实时更新标题列表并触发自动保存
  textChangeHandler = () => {
    scheduleHeaderListUpdate();
    syncHistoryStackState();
    if (hasUnsavedChanges()) {
      saveStatus.value = 'unsaved';
      debouncedAutoSave();
    }
  };
  editor.on('text-change', textChangeHandler);

  // 初始构建标题列表（延迟等待内容渲染完成）
  nextTick(() => {
    rebuildHeaderList();
    updateHeaderListPosition();
    // 内容加载完成后同步撤销/重做按钮可用态
    syncHistoryStackState();
  });

  // 监听工具栏高度变化（窗口调整、工具栏换行等），动态更新导航目录位置
  const toolbar = containerRef.value.querySelector('.ql-toolbar') as HTMLElement;
  if (toolbar) {
    resizeObserver = new ResizeObserver(() => {
      updateHeaderListPosition();
    });
    resizeObserver.observe(toolbar);
  }

  // 自定义滚动高亮监听
  scrollHandler = () => handleScrollHighlight();
  scrollContainer.addEventListener('scroll', scrollHandler);

  // 自定义标题点击导航
  headerClickHandler = handleHeaderClick;
  headerListRef.value.addEventListener('click', headerClickHandler);

  // ESC 退出全屏
  document.addEventListener('keydown', handleKeydown);

  // 注册页面离开提示
  window.addEventListener('beforeunload', handleBeforeUnload);
});

onBeforeUnmount(() => {
  // 清理定时器
  if (updateTimer) clearTimeout(updateTimer);
  // 清理 ResizeObserver
  if (resizeObserver) {
    resizeObserver.disconnect();
    resizeObserver = null;
  }
  // 清理编辑器事件监听
  if (textChangeHandler && editor) {
    editor.off('text-change', textChangeHandler);
  }
  // 清理滚动监听
  if (scrollHandler && scrollContainer) {
    scrollContainer.removeEventListener('scroll', scrollHandler);
  }
  // 清理点击监听
  if (headerClickHandler && headerListRef.value) {
    headerListRef.value.removeEventListener('click', headerClickHandler);
  }
  // 清理键盘监听
  document.removeEventListener('keydown', handleKeydown);
  // 清理页面离开提示
  window.removeEventListener('beforeunload', handleBeforeUnload);
  // 取消未执行的自动保存
  debouncedAutoSave.cancel();
  // 退出全屏
  if (isFullscreen.value) {
    editorRootRef.value?.classList.remove('document-editor--fullscreen');
  }
  scrollContainer = null;
  editor = null;
});

watch(() => props.document, (newDoc, oldDoc) => {
  console.log('[DocumentEditor] props.document 变化:', newDoc.id, '旧值:', oldDoc?.id);
  documentName.value = newDoc.name;

  // props 变化说明服务端推送了最新文档，同步乐观锁基准时间
  if (newDoc.updatedAt !== undefined && newDoc.updatedAt !== null && newDoc.updatedAt !== '') {
    baselineUpdatedAt.value = newDoc.updatedAt;
  }

  // 切换文档时重置保存状态
  if (newDoc.id !== oldDoc?.id) {
    savedContent.value = newDoc.content;
    saveStatus.value = 'saved';
  }

  // 只有在文档实际发生变化时才重新加载内容
  if (editor && newDoc.id !== oldDoc?.id) {
    // 等待 DOM 更新后再加载内容
    nextTick(() => {
      loadContentToEditor(newDoc);
    });
  }
}, { deep: true });

const handleSaveName = async () => {
  if (documentName.value !== props.document.name) {
    try {
      const updated = await documentApiService.update(props.document.id, {
        name: documentName.value,
        expected_updated_at: getExpectedUpdatedAt(),
      });
      refreshBaseline(updated);
    } catch (error: any) {
      if (error?.response?.status === 409) {
        ElMessage.warning(t('document.modifiedByOther'));
      } else {
        ElMessage.error(t('document.renameFailed'));
      }
    }
  }
};

const doSave = async (showMessage = true) => {
  if (!editor || isSaving) return;
  const content = JSON.stringify(editor.getContents());
  if (content === savedContent.value) {
    saveStatus.value = 'saved';
    return;
  }

  isSaving = true;
  saveStatus.value = 'saving';
  try {
    // 乐观锁：传递 expected_updated_at 让后端检测并发冲突
    const updated = await documentApiService.update(props.document.id, {
      content,
      contentFormat: 'delta',
      expected_updated_at: getExpectedUpdatedAt(),
    });
    // 刷新基准时间，保证可以连续多次保存
    refreshBaseline(updated);
    savedContent.value = content;
    saveStatus.value = 'saved';
    emit('save', updated);
    if (showMessage) {
      ElMessage.success(t('document.saveSuccess'));
    }
  } catch (error: any) {
    console.error('[DocumentEditor] 保存失败:', error);
    saveStatus.value = 'unsaved';
    // 409 冲突：文档已被他人修改
    if (error?.response?.status === 409) {
      ElMessage.warning(t('document.modifiedByOther'));
    } else {
      ElMessage.error(t('document.saveFailedRetry'));
    }
  } finally {
    isSaving = false;
  }
};

// 20 秒 debounce 自动保存
const debouncedAutoSave = debounce(() => {
  doSave(false);
}, 20000);

const handleSave = async () => {
  debouncedAutoSave.cancel();
  await doSave(true);
};

const hasUnsavedChanges = () => {
  if (!editor) return false;
  return JSON.stringify(editor.getContents()) !== savedContent.value;
};

const handleBeforeUnload = (e: BeforeUnloadEvent) => {
  if (hasUnsavedChanges()) {
    e.preventDefault();
    e.returnValue = '';
    return '';
  }
};

defineExpose({
  hasUnsavedChanges,
  save: handleSave
});

const handleExportPdf = () => {
  emit('export-pdf');
};

// 全屏切换
const toggleFullscreen = () => {
  const root = editorRootRef.value;
  if (!root) return;

  if (isFullscreen.value) {
    root.classList.remove('document-editor--fullscreen');
    isFullscreen.value = false;
  } else {
    root.classList.add('document-editor--fullscreen');
    isFullscreen.value = true;
  }
};

// 键盘快捷键处理
const handleKeydown = (e: KeyboardEvent) => {
  // ESC 退出全屏
  if (e.key === 'Escape' && isFullscreen.value) {
    toggleFullscreen();
    return;
  }
  // Ctrl+S / Cmd+S 保存文档
  if (e.key === 's' && (e.ctrlKey || e.metaKey)) {
    e.preventDefault();
    handleSave();
  }
};

const handleShowVersionHistory = () => {
  versionHistoryVisible.value = true;
};

const handleVersionRestored = (version: DocumentVersion) => {
  if (editor && version.content) {
    const content = version.contentFormat === 'delta'
      ? JSON.parse(version.content)
      : version.content;
    editor.setContents(content);
    // 服务端已写入恢复后的内容，同步保存基准避免误显示“未保存”
    savedContent.value = JSON.stringify(editor.getContents());
  }
  // 去除版本名中的语言前缀（如中文“版本 1”、英文“Version 1”），只保留名称
  const versionPrefix = t('document.versionNamePrefix');
  if (versionPrefix) {
    documentName.value = version.name.replace(new RegExp(`^${versionPrefix}\\s+`), '');
  } else {
    documentName.value = version.name;
  }
  ElMessage.success(t('document.restoreSuccess'));
  // 恢复后服务端文档的 updated_at 已变化，通知外部刷新文档详情以更新乐观锁基准
  emit('restored');
};
</script>

<style scoped lang="scss">
.document-editor {
  display: flex;
  flex-direction: column;
  height: 100%;
  background: var(--el-bg-color);

  &__header {
    display: flex;
    align-items: center;
    justify-content: space-between;
    padding: 16px 24px;
    border-bottom: 1px solid var(--el-border-color-light);
    background: var(--el-bg-color);
    flex-shrink: 0;
  }

  &__save-status {
    margin-right: 12px;
    font-size: 13px;
    white-space: nowrap;

    .save-status {
      &.saved {
        color: var(--el-text-color-secondary);
      }

      &.saving {
        color: var(--el-color-primary);
      }

      &.unsaved {
        color: var(--el-color-warning);
      }
    }
  }

  &__title {
    flex: 1;
    margin-right: 16px;

    :deep(.el-input__wrapper) {
      box-shadow: none;
      padding: 0;
    }

    :deep(.el-input__inner) {
      font-size: 24px;
      font-weight: 600;
      height: 40px;
    }
  }

  &__main {
    display: flex;
    flex: 1;
    min-height: 0;
    // overflow: visible 确保 toolbar-tip 提示文字不被裁切
    // 编辑器内容滚动由 .ql-editor 的 overflow-y: auto 控制
    overflow: visible;
    padding-bottom: 10px;
  }

  &__container {
    flex: 1;
    position: relative;
    padding: 0;
    min-width: 0;
    height: 100%;
    display: flex;
    flex-direction: column;

    // Quill 工具栏：居中展示，允许换行
    :deep(.ql-toolbar) {
      position: sticky;
      top: 0;
      z-index: 10;
      background: var(--el-bg-color);
      border-bottom: 1px solid var(--el-border-color-light);
      text-align: center;
      white-space: normal;
      padding: 8px 12px;

      .ql-formats {
        display: inline-flex;
        align-items: center;
      }
    }

    // Quill 编辑器容器：灰色背景衬托白色内容区
    // overflow: visible 确保 toolbar-tip 提示文字不被裁切
    // display:flex 让 .ql-editor 和 .ql-counter 正确排列
    :deep(.ql-container) {
      flex: 1;
      min-height: 0;
      overflow: visible;
      display: flex;
      flex-direction: column;
      background: var(--el-bg-color-page);
    }

    // 编辑内容区：预留左侧导航空间后居中展示
    :deep(.ql-editor) {
      flex: 1;
      height: auto;
      padding: 24px 0 24px 220px;
      background: var(--el-bg-color-page);
      outline: none;

      // 文本内容元素：居中 + 最大宽度 + 白色背景
      > h1, > h2, > h3, > h4, > h5, > h6,
      > p, > ul, > ol, > blockquote {
        max-width: 800px;
        margin-left: auto;
        margin-right: auto;
        padding-left: 32px;
        padding-right: 32px;
        background: var(--el-bg-color);
      }

      // 代码块容器：与文本元素保持一致的宽度约束
      > .ql-code-block-container {
        max-width: 800px;
        margin-left: auto;
        margin-right: auto;
        margin-top: 0%;
        margin-bottom: 0%;
        background: var(--el-bg-color);
        padding-left: 32px;
        padding-right: 32px;
        padding-top: 16px;
        padding-bottom: 16px;
        white-space: pre;
        color: #d4d4d4;
        border: none;
        border-radius: 0px;
        overflow-x: auto;
        word-break: normal;
        word-wrap: normal;
        font-family: Menlo, Monaco, Consolas, "Courier New", monospace;
        font-size: 13px;
        .ql-code-block {
          padding-left: 8px;
          padding-right: 8px;
          background-color: #1e1e1e;
        }
      }

      // 行内代码：浅灰背景
      code {
        background: #f0f0f0;
        color: #e83e8c;
        padding: 2px 6px;
        border-radius: 3px;
        font-size: 95%;
      }

      // 表格：与文本元素保持一致的宽度约束，超出时可横向滚动
      > .ql-table-wrapper {
        max-width: 800px;
        margin-left: auto;
        margin-right: auto;
        overflow-x: auto;
        padding-left: 32px;
        padding-right: 32px;
        // 表格默认填满 wrapper 宽度，避免少列时出现横向滚动条
        background: var(--el-bg-color);
        .ql-table {
          width: 100% !important;
        }
      }
    }

    // 占位符文本：居中到内容区域，支持换行
    :deep(.ql-editor.ql-blank::before) {
      max-width: 800px;
      margin-left: auto;
      margin-right: auto;
      padding: 0 16px;
      left: 235px;
      right: 10px;
      top: 39px;
      font-style: normal;
      white-space: normal;
      word-break: break-all;
    }

    // 空白文档时，白色纸张区域最小高度，避免内容区看起来太小
    :deep(.ql-editor.ql-blank > p) {
      min-height: 400px;
    }

    // 文字统计条：flex-shrink:0 确保不被压缩，padding 确保不被遮挡
    :deep(.ql-counter) {
      flex-shrink: 0;
      position: relative;
      bottom: auto;
      background: var(--el-bg-color);
      // 精确对齐 .ql-editor > p 内容区左边缘
      // 推导: >p左边缘 = 220px + ((容器宽-220px)-800px)/2 = 50% - 290px
      max-width: 800px;
      margin-left: calc(50% - 296px);
      text-align: center;
    }
  }

  &__content {
    // FluentEditor 挂载点，样式由 :deep 控制
  }

  &__header-list {
    position: absolute;
    top: 0;
    left: 0;
    width: 210px;
    // top 偏移到工具栏下方，通过 JS 动态计算
    height: 100%;
    background: var(--el-bg-color-page);
    border-right: 1px solid var(--el-border-color-light);
    overflow-y: auto;
    padding: 12px;
    box-sizing: border-box;
    z-index: 5;
    transition: top 0.15s ease;
  }

  &__header-list-title {
    font-size: 14px;
    font-weight: 700;
    padding-bottom: 8px;
    color: var(--el-text-color-primary);
    border-bottom: 1px solid var(--el-border-color-lighter);
    margin-bottom: 8px;
  }

  &__header-list-wrapper {
    width: 100%;
  }
}
</style>

<style lang="scss">
/* 全屏模式样式 */
.document-editor--fullscreen {
  position: fixed !important;
  top: 0 !important;
  left: 0 !important;
  right: 0 !important;
  bottom: 0 !important;
  width: 100% !important;
  height: 100% !important;
  z-index: 9999 !important;
  background: var(--el-bg-color);
}

/* quill-header-list 样式（包的 exports 字段导致 CSS 无法直接导入） */
.hl-header-list {
  display: flex;
  flex-direction: column;
  width: 100%;

  &__item {
    width: 100%;
    height: 26px;
    padding: 2px 10px 2px 0;
    margin-bottom: 6px;
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
    font-size: 14px;
    line-height: 22px;
    cursor: pointer;
    font-weight: 500;
    transition: background-color 0.25s linear, border-color 0.25s linear;

    &:hover {
      background-color: #f5f5f5;
      font-weight: 900;
    }

    &.level-1 { padding-left: 16px; }
    &.level-2 { padding-left: 32px; }
    &.level-3 { padding-left: 48px; }
    &.level-4 { padding-left: 64px; }
    &.level-5 { padding-left: 80px; }
    &.level-6 { padding-left: 96px; }

    &.is-highlight {
      border-left: 2px solid currentColor;
      font-weight: 900;
    }
  }
}

.header-list-empty {
  color: var(--el-text-color-placeholder);
  font-size: 13px;
  text-align: center;
  padding: 20px 0;
}

.is-hidden {
  display: none;
}

.document-editor__header-list-title {
  font-size: 14px;
  font-weight: 700;
  padding-bottom: 8px;
  color: var(--el-text-color-primary);
  border-bottom: 1px solid var(--el-border-color-lighter);
  margin-bottom: 8px;
}
</style>
