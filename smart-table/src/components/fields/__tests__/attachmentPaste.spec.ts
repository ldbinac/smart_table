import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import AttachmentField from '@/components/fields/AttachmentField.vue'

const { uploadFiles } = vi.hoisted(() => ({
  uploadFiles: vi.fn(async () => [])
}))

vi.mock('@/db/services', () => ({
  attachmentService: {
    uploadFiles,
    deleteAttachment: vi.fn(),
    downloadAttachment: vi.fn(),
    getAttachment: vi.fn(),
    getAttachmentUrl: vi.fn()
  }
}))

vi.mock('@/stores', () => ({
  useBaseStore: () => ({ currentBaseId: 'base-1' })
}))

vi.mock('vue-router', () => ({
  useRouter: () => ({
    resolve: () => ({ href: '/' }),
    open: vi.fn()
  })
}))

function createFile(content: string, name: string, lastModified = 0): File {
  const bytes = new TextEncoder().encode(content)
  const file = new File([bytes], name, { type: 'image/png' })
  Object.defineProperty(file, 'lastModified', { value: lastModified })
  Object.defineProperty(file, 'arrayBuffer', {
    value: async () => bytes.buffer.slice(bytes.byteOffset, bytes.byteOffset + bytes.byteLength)
  })
  Object.defineProperty(file, 'slice', {
    value: (start = 0, end = bytes.length) => ({
      arrayBuffer: async () => bytes.slice(start, end).buffer
    })
  })
  return file
}

async function flushPaste(): Promise<void> {
  await flushPromises()
  await new Promise(resolve => setTimeout(resolve, 0))
}

function createPasteEvent(
  files: File[],
  items: Array<{ kind: string; getAsFile: () => File | null }> = []
): Event {
  const event = new Event('paste', { bubbles: true, cancelable: true })
  Object.defineProperty(event, 'clipboardData', {
    value: { files, items }
  })
  return event
}

describe('附件字段粘贴上传', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    uploadFiles.mockResolvedValue([])
  })

  it('点击附件字段后可直接粘贴文件', async () => {
    const file = createFile('x', 'pasted.png')
    const wrapper = mount(AttachmentField, {
      props: {
        modelValue: [],
        recordId: 'record-1',
        field: {
          id: 'field-1',
          tableId: 'table-1',
          name: '照片',
          type: 'attachment',
          options: { maxCount: 5 }
        } as any
      }
    })

    wrapper.element.dispatchEvent(createPasteEvent([file]))
    await flushPaste()

    expect(uploadFiles).toHaveBeenCalledTimes(1)
    expect(uploadFiles).toHaveBeenCalledWith(
      [file],
      expect.objectContaining({
        recordId: 'record-1',
        fieldId: 'field-1',
        baseId: 'base-1',
        existingFiles: []
      }),
      { maxCount: 5 },
      expect.any(Function)
    )
  })

  it('粘贴数量超过剩余可上传数量时只上传前 N 个文件', async () => {
    const first = createFile('1', 'first.png')
    const second = createFile('2', 'second.png')
    const wrapper = mount(AttachmentField, {
      props: {
        modelValue: [],
        recordId: 'record-1',
        field: {
          id: 'field-1',
          tableId: 'table-1',
          name: '照片',
          type: 'attachment',
          options: { maxCount: 1 }
        } as any
      }
    })

    wrapper.element.dispatchEvent(createPasteEvent([first, second]))
    await flushPaste()

    expect(uploadFiles).toHaveBeenCalledTimes(1)
    expect(uploadFiles.mock.calls[0][0]).toEqual([first])
  })

  it('截图工具在 files 和 items 中重复提供同一图片时只上传一次', async () => {
    const fromFiles = createFile('same-screenshot-bytes', 'image.png', 0)
    const fromItems = createFile('same-screenshot-bytes', '微信截图_20261130.png', Date.now())
    const wrapper = mount(AttachmentField, {
      props: {
        modelValue: [],
        recordId: 'record-1',
        field: {
          id: 'field-1',
          tableId: 'table-1',
          name: '照片',
          type: 'attachment',
          options: { maxCount: 5 }
        } as any
      }
    })

    const event = createPasteEvent([fromFiles], [{
      kind: 'file',
      getAsFile: () => fromItems
    }])
    wrapper.element.dispatchEvent(event)
    await flushPaste()

    expect(uploadFiles).toHaveBeenCalledTimes(1)
    expect(uploadFiles.mock.calls[0][0]).toEqual([fromFiles])
  })
})
