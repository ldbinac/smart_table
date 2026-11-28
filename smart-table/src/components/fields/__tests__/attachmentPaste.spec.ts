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

function createPasteEvent(files: File[]): Event {
  const event = new Event('paste', { bubbles: true, cancelable: true })
  Object.defineProperty(event, 'clipboardData', {
    value: { files, items: [] }
  })
  return event
}

describe('附件字段粘贴上传', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    uploadFiles.mockResolvedValue([])
  })

  it('点击附件字段后可直接粘贴文件', async () => {
    const file = new File(['x'], 'pasted.png', { type: 'image/png' })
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
    await flushPromises()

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
    const first = new File(['1'], 'first.png', { type: 'image/png' })
    const second = new File(['2'], 'second.png', { type: 'image/png' })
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
    await flushPromises()

    expect(uploadFiles).toHaveBeenCalledTimes(1)
    expect(uploadFiles.mock.calls[0][0]).toEqual([first])
  })
})
