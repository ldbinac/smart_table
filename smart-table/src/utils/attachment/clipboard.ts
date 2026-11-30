const SAMPLE_SIZE = 64 * 1024;
const claimedPasteEvents = new WeakSet<Event>();

/** 同一 paste 事件仅允许一个附件组件处理，避免事件冒泡导致重复上传。 */
export function claimClipboardEvent(event: ClipboardEvent): boolean {
  if (claimedPasteEvents.has(event)) return false;
  claimedPasteEvents.add(event);
  return true;
}

function concatBuffers(buffers: ArrayBuffer[]): Uint8Array {
  const total = buffers.reduce((sum, buffer) => sum + buffer.byteLength, 0);
  const result = new Uint8Array(total);
  let offset = 0;
  for (const buffer of buffers) {
    result.set(new Uint8Array(buffer), offset);
    offset += buffer.byteLength;
  }
  return result;
}

function fallbackHash(bytes: Uint8Array): string {
  let hash1 = 0x811c9dc5;
  let hash2 = 0x01000193;
  for (let i = 0; i < bytes.length; i++) {
    hash1 = Math.imul(hash1 ^ bytes[i], 0x01000193);
    hash2 = Math.imul(hash2 + bytes[i] + 0x9e3779b9, 0x85ebca6b);
  }
  return `fnh:${(hash1 >>> 0).toString(16)}:${(hash2 >>> 0).toString(16)}`;
}

async function getFileFingerprint(file: File): Promise<string> {
  try {
    const buffers = [await file.slice(0, SAMPLE_SIZE).arrayBuffer()];
    if (file.size > SAMPLE_SIZE * 2) {
      buffers.push(await file.slice(file.size - SAMPLE_SIZE, file.size).arrayBuffer());
    }
    const bytes = concatBuffers(buffers);

    let hash: string;
    if (globalThis.crypto?.subtle) {
      const digest = await globalThis.crypto.subtle.digest('SHA-256', bytes.buffer as ArrayBuffer);
      hash = Array.from(new Uint8Array(digest), b => b.toString(16).padStart(2, '0')).join('');
    } else {
      hash = fallbackHash(bytes);
    }
    return `${file.size}:${file.type}:${hash}`;
  } catch {
    // 极端情况下无法读取文件内容时，退化为元数据判重
    return `${file.size}:${file.type}:${file.name}:${file.lastModified}`;
  }
}

export function hasClipboardFiles(dataTransfer: DataTransfer | null | undefined): boolean {
  if ((dataTransfer?.files?.length || 0) > 0) return true;
  return Array.from(dataTransfer?.items || []).some(item => item.kind === 'file');
}

function collectClipboardFiles(dataTransfer: DataTransfer | null | undefined): File[] {
  const candidates: File[] = [];
  const seenRefs = new Set<File>();

  const add = (file: File | null) => {
    if (!file || seenRefs.has(file)) return;
    seenRefs.add(file);
    candidates.push(file);
  };

  for (const file of Array.from(dataTransfer?.files || [])) {
    add(file);
  }
  for (const item of Array.from(dataTransfer?.items || [])) {
    if (item.kind !== 'file') continue;
    add(item.getAsFile());
  }

  return candidates;
}

/**
 * 读取剪贴板中的文件并按内容去重。
 *
 * 截图工具（微信截图、Snipaste 等）可能把同一张图片同时放进
 * clipboardData.files 与 clipboardData.items，且两处 File 的 name / lastModified
 * 不一致。仅按元数据去重会偶发重复上传，因此这里按内容指纹去重。
 */
export async function getUniqueClipboardFiles(
  dataTransfer: DataTransfer | null | undefined
): Promise<File[]> {
  const candidates = collectClipboardFiles(dataTransfer);
  const seen = new Map<string, File>();
  const result: File[] = [];

  for (const file of candidates) {
    const fingerprint = await getFileFingerprint(file);
    if (seen.has(fingerprint)) continue;
    seen.set(fingerprint, file);
    result.push(file);
  }

  return result;
}
