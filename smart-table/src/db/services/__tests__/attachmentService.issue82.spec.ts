import { beforeEach, describe, expect, it, vi } from 'vitest'

const attachmentsWhereToArray = vi.fn()

vi.mock('@/db/schema', () => ({
  db: {
    attachments: {
      where: vi.fn(() => ({ toArray: attachmentsWhereToArray })),
      get: vi.fn(),
      add: vi.fn(),
      delete: vi.fn(),
      bulkDelete: vi.fn()
    }
  }
}))

vi.mock('@/services/api/attachmentApiService', () => ({
  attachmentApiService: {
    uploadFile: vi.fn(async () => ({
      attachment: {
        id: 'new-file',
        filename: 'photo.jpg',
        original_name: 'photo.jpg',
        file_size: 10,
        mime_type: 'image/jpeg',
        url: '/uploads/photo.jpg',
        created_at: new Date().toISOString()
      }
    }))
  }
}))

vi.mock('@/utils/attachment', () => ({
  validateFiles: vi.fn(() => ({ valid: true })),
  checkStorageSpace: vi.fn(async () => ({ valid: true })),
  generateThumbnail: vi.fn(async () => new Blob()),
  generateVideoThumbnail: vi.fn(async () => new Blob()),
  createAttachmentNotFoundError: vi.fn(() => new Error('not found'))
}))

import { validateFiles } from '@/utils/attachment'
import { AttachmentService } from '@/db/services/attachmentService'

describe('AttachmentService 上传数量校验口径（issue #82）', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    attachmentsWhereToArray.mockResolvedValue([
      { id: 'orphan-cache', recordId: 'record-1', fieldId: 'field-1' }
    ])
  })

  it('优先使用记录值中的附件校验，忽略 IndexedDB 孤儿缓存', async () => {
    const service = new AttachmentService()
    const file = new File(['x'], 'photo.jpg', { type: 'image/jpeg' }) as File & {
      arrayBuffer: () => Promise<ArrayBuffer>
    }
    file.arrayBuffer = async () => new ArrayBuffer(1)

    await service.uploadFiles(
      [file],
      {
        recordId: 'record-1',
        fieldId: 'field-1',
        tableId: 'table-1',
        baseId: 'base-1',
        existingFiles: []
      },
      { maxCount: 1 }
    )

    expect(validateFiles).toHaveBeenCalledWith([file], [], { maxCount: 1 })
    expect(attachmentsWhereToArray).not.toHaveBeenCalled()
  })

  it('未提供记录值附件时仍兼容 IndexedDB 缓存校验', async () => {
    const service = new AttachmentService()
    const file = new File(['x'], 'photo.jpg', { type: 'image/jpeg' }) as File & {
      arrayBuffer: () => Promise<ArrayBuffer>
    }
    file.arrayBuffer = async () => new ArrayBuffer(1)

    await service.uploadFiles(
      [file],
      {
        recordId: 'record-1',
        fieldId: 'field-1',
        tableId: 'table-1',
        baseId: 'base-1'
      },
      { maxCount: 2 }
    )

    expect(attachmentsWhereToArray).toHaveBeenCalled()
    expect(validateFiles).toHaveBeenCalledWith(
      [file],
      [expect.objectContaining({ id: 'orphan-cache' })],
      { maxCount: 2 }
    )
  })
})
