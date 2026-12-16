/**
 * Clipboard & drag-drop image attachment extraction, validation, and
 * lightweight thumbnail generation for `Composer`.
 */
import type { TurnAttachment } from '../../../rpc/protocol';

export const MAX_IMAGE_BYTES = 10 * 1024 * 1024;
export const MAX_PENDING_IMAGES = 6;
export const SUPPORTED_IMAGE_MIMES = new Set([
  'image/png',
  'image/jpeg',
  'image/webp',
  'image/gif',
]);

const MAX_PREVIEW_DIM = 256;
const MAX_FALLBACK_PREVIEW_CHARS = 100_000;

let imageSeq = 0;

function normalizeImageMime(file: File): string {
  const raw = (file.type || '').trim().toLowerCase();
  if (raw === 'image/jpg') return 'image/jpeg';
  if (raw) return raw;
  const name = (file.name || '').toLowerCase();
  if (name.endsWith('.png')) return 'image/png';
  if (name.endsWith('.jpg') || name.endsWith('.jpeg')) return 'image/jpeg';
  if (name.endsWith('.webp')) return 'image/webp';
  if (name.endsWith('.gif')) return 'image/gif';
  return '';
}

/** Extract unique image `File` objects from clipboard or drop `DataTransfer`. */
export function extractClipboardImages(dt: DataTransfer | null | undefined): File[] {
  if (!dt) return [];
  const out: File[] = [];
  const seen = new Set<string>();
  const pushIfImage = (file: File | null | undefined) => {
    if (!file) return;
    const mime = normalizeImageMime(file);
    if (!mime.startsWith('image/')) return;
    const key = `${file.name}:${file.size}:${mime}`;
    if (seen.has(key)) return;
    seen.add(key);
    out.push(file);
  };

  let sawItemFiles = false;
  if (dt.items) {
    for (let i = 0; i < dt.items.length; i += 1) {
      const item = dt.items[i];
      if (item.kind === 'file') {
        sawItemFiles = true;
        pushIfImage(item.getAsFile());
      }
    }
  }
  if (!sawItemFiles && dt.files) {
    for (let i = 0; i < dt.files.length; i += 1) {
      pushIfImage(dt.files[i]);
    }
  }
  return out;
}

function readFileAsDataUrl(file: File): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => {
      if (typeof reader.result === 'string') resolve(reader.result);
      else reject(new Error('Failed to read image data'));
    };
    reader.onerror = () => reject(reader.error ?? new Error('Failed to read image'));
    reader.readAsDataURL(file);
  });
}

async function createPreviewDataUrl(dataUrl: string, mime: string): Promise<string | undefined> {
  if (typeof document === 'undefined' || typeof Image === 'undefined') {
    return dataUrl.length <= MAX_FALLBACK_PREVIEW_CHARS ? dataUrl : undefined;
  }
  try {
    const img = await new Promise<HTMLImageElement>((resolve, reject) => {
      const el = new Image();
      el.onload = () => resolve(el);
      el.onerror = () => reject(new Error('Failed to decode image'));
      el.src = dataUrl;
    });
    const w = img.naturalWidth || img.width;
    const h = img.naturalHeight || img.height;
    if (!w || !h) {
      return dataUrl.length <= MAX_FALLBACK_PREVIEW_CHARS ? dataUrl : undefined;
    }
    const scale = Math.min(1, MAX_PREVIEW_DIM / Math.max(w, h));
    const targetW = Math.max(1, Math.round(w * scale));
    const targetH = Math.max(1, Math.round(h * scale));
    const canvas = document.createElement('canvas');
    canvas.width = targetW;
    canvas.height = targetH;
    const ctx = canvas.getContext('2d');
    if (!ctx) {
      return dataUrl.length <= MAX_FALLBACK_PREVIEW_CHARS ? dataUrl : undefined;
    }
    ctx.drawImage(img, 0, 0, targetW, targetH);
    const outMime = mime === 'image/png' ? 'image/png' : 'image/jpeg';
    const preview = canvas.toDataURL(outMime, 0.82);
    return preview.startsWith('data:image/') ? preview : undefined;
  } catch {
    return dataUrl.length <= MAX_FALLBACK_PREVIEW_CHARS ? dataUrl : undefined;
  }
}

export class ImageValidationError extends Error {
  readonly code: 'unsupported' | 'too_large';
  readonly fileName: string;

  constructor(code: 'unsupported' | 'too_large', fileName: string) {
    super(`${code}: ${fileName}`);
    this.code = code;
    this.fileName = fileName;
  }
}

/** Validate and encode a `File` into an image `TurnAttachment`. */
export async function fileToImageAttachment(file: File): Promise<TurnAttachment> {
  const mime = normalizeImageMime(file);
  const name = file.name?.trim() || `image.${mime.split('/')[1] || 'png'}`;
  if (!SUPPORTED_IMAGE_MIMES.has(mime)) {
    throw new ImageValidationError('unsupported', name);
  }
  if (file.size <= 0 || file.size > MAX_IMAGE_BYTES) {
    throw new ImageValidationError('too_large', name);
  }

  let dataUrl = await readFileAsDataUrl(file);
  // Normalize `data:application/octet-stream;base64,` or missing mime header if needed.
  if (!dataUrl.startsWith('data:image/') && dataUrl.includes(';base64,')) {
    const idx = dataUrl.indexOf(';base64,');
    dataUrl = `data:${mime}${dataUrl.slice(idx)}`;
  }

  const preview = await createPreviewDataUrl(dataUrl, mime);
  imageSeq += 1;
  const ref = `img_${Date.now()}_${imageSeq}`;
  return {
    kind: 'image',
    ref,
    label: name,
    content: dataUrl,
    metadata: {
      mime_type: mime,
      size_bytes: file.size,
      data_url: dataUrl,
      ...(preview ? { preview_data_url: preview } : {}),
    },
  };
}
