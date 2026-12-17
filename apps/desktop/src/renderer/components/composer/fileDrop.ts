/**
 * Drag-and-drop non-image file classification, workspace-relative path
 * resolution, and bounded base64 staging helpers for `Composer`.
 */
import type { TurnAttachment } from '../../../rpc/protocol';
import { extractClipboardImages } from './imagePaste';

export const MAX_UPLOAD_FILE_BYTES = 20 * 1024 * 1024;
export const MAX_PENDING_FILES = 10;

export class FileValidationError extends Error {
  code: 'too_large' | 'read_failed';
  fileName: string;

  constructor(code: 'too_large' | 'read_failed', fileName: string) {
    super(code);
    this.code = code;
    this.fileName = fileName;
  }
}

/** Separate dropped `DataTransfer` entries into image files vs. general files. */
export function splitDroppedFiles(dt: DataTransfer | null | undefined): {
  images: File[];
  files: File[];
} {
  if (!dt) return { images: [], files: [] };
  const images = extractClipboardImages(dt);
  const imageKeys = new Set(images.map((f) => `${f.name}:${f.size}:${f.type}`));

  const files: File[] = [];
  const seenFiles = new Set<string>();
  const pushIfOther = (file: File | null | undefined) => {
    if (!file) return;
    const rawKey = `${file.name}:${file.size}:${file.type}`;
    if (imageKeys.has(rawKey) || seenFiles.has(rawKey)) return;
    seenFiles.add(rawKey);
    files.push(file);
  };

  let sawItemFiles = false;
  if (dt.items) {
    for (let i = 0; i < dt.items.length; i += 1) {
      const item = dt.items[i];
      if (item.kind === 'file') {
        sawItemFiles = true;
        pushIfOther(item.getAsFile());
      }
    }
  }
  if (!sawItemFiles && dt.files) {
    for (let i = 0; i < dt.files.length; i += 1) {
      pushIfOther(dt.files[i]);
    }
  }
  return { images, files };
}

function normalizePathSlashes(p: string): string {
  return p.replace(/\\/g, '/').replace(/\/+$/, '');
}

/**
 * Return the workspace-relative path when `localPath` lives strictly inside
 * `workspaceRoot`, or `null` when outside or empty.
 */
export function resolveWorkspaceRelativePath(
  localPath: string,
  workspaceRoot?: string | null,
): string | null {
  if (!localPath || !workspaceRoot) return null;
  const normFile = normalizePathSlashes(localPath.trim());
  const normRoot = normalizePathSlashes(workspaceRoot.trim());
  if (!normFile || !normRoot) return null;

  const isWinDrive = /^[a-zA-Z]:\//.test(normRoot);
  const cmpFile = isWinDrive ? normFile.toLowerCase() : normFile;
  const cmpRoot = isWinDrive ? normRoot.toLowerCase() : normRoot;
  if (!cmpFile.startsWith(`${cmpRoot}/`)) return null;
  const rel = normFile.slice(normRoot.length + 1);
  return rel || null;
}

function readFileAsDataUrl(file: File, fileName: string): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => {
      if (typeof reader.result === 'string') resolve(reader.result);
      else reject(new FileValidationError('read_failed', fileName));
    };
    reader.onerror = () => reject(new FileValidationError('read_failed', fileName));
    reader.readAsDataURL(file);
  });
}

/** Convert a dropped non-image `File` into a `TurnAttachment`. */
export async function fileToTurnAttachment(
  file: File,
  workspaceRoot?: string | null,
): Promise<TurnAttachment> {
  const fileName = file.name || 'file';
  let localPath = '';
  try {
    localPath = window.tobi?.getPathForFile?.(file) || '';
  } catch {
    localPath = '';
  }

  const relPath = resolveWorkspaceRelativePath(localPath, workspaceRoot);
  if (relPath) {
    return {
      kind: 'file',
      ref: relPath,
      label: fileName,
      icon: 'description',
      metadata: {
        size_bytes: file.size,
        ...(file.type ? { mime_type: file.type } : {}),
      },
    };
  }

  if (file.size > MAX_UPLOAD_FILE_BYTES) {
    throw new FileValidationError('too_large', fileName);
  }
  const dataUrl = await readFileAsDataUrl(file, fileName);
  return {
    kind: 'file',
    ref: fileName,
    label: fileName,
    icon: 'description',
    content: dataUrl,
    metadata: {
      upload_b64: true,
      size_bytes: file.size,
      mime_type: file.type || 'application/octet-stream',
      ...(localPath ? { source_path: localPath } : {}),
    },
  };
}

/** Return a short uppercase extension badge label (e.g. `ZIP`, `PDF`, `FILE`). */
export function fileExtensionBadge(filename: string): string {
  const base = filename.split(/[/\\]/).pop() ?? '';
  const dot = base.lastIndexOf('.');
  if (dot <= 0 || dot === base.length - 1) return 'FILE';
  const ext = base.slice(dot + 1).toUpperCase().replace(/[^A-Z0-9]/g, '');
  return ext ? ext.slice(0, 5) : 'FILE';
}

/** Format byte size into a compact human-readable label. */
export function formatFileSize(bytes: number): string {
  if (!Number.isFinite(bytes) || bytes < 0) return '';
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${Math.round(bytes / 1024)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}
