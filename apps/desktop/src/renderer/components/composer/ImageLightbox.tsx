/**
 * ImageLightbox — clean frosted-canvas image preview viewer with zoom/pan,
 * copy/download controls, keyboard shortcuts, and lazy `fs.read` full-res
 * loading for `PromptBubble` and `Composer`.
 */
import {
  memo,
  useCallback,
  useEffect,
  useRef,
  useState,
  type PointerEvent as ReactPointerEvent,
  type WheelEvent as ReactWheelEvent,
} from 'react';
import { createPortal } from 'react-dom';
import type { TobiRpcClient } from '../../../rpc/client';
import { useI18n } from '../../i18n';
import { Icon, cx } from '../ui';

export interface LightboxImageItem {
  id: string;
  label: string;
  previewSrc?: string;
  fullSrc?: string;
  filePath?: string;
  mimeType?: string;
}

export interface ImageLightboxProps {
  images: LightboxImageItem[];
  activeIndex: number | null;
  onChangeIndex: (next: number) => void;
  onClose: () => void;
  client?: TobiRpcClient;
  threadId?: string;
}

const MIN_ZOOM = 0.25;
const MAX_ZOOM = 4;
const ZOOM_STEP = 0.25;

function clampZoom(val: number): number {
  return Math.min(MAX_ZOOM, Math.max(MIN_ZOOM, Math.round(val * 100) / 100));
}

function inferImageMime(item: LightboxImageItem): string {
  const raw = (item.mimeType || '').trim().toLowerCase();
  if (raw === 'image/jpg') return 'image/jpeg';
  if (raw.startsWith('image/')) return raw;
  const pathOrLabel = (item.filePath || item.label || '').toLowerCase();
  if (pathOrLabel.endsWith('.jpg') || pathOrLabel.endsWith('.jpeg')) return 'image/jpeg';
  if (pathOrLabel.endsWith('.webp')) return 'image/webp';
  if (pathOrLabel.endsWith('.gif')) return 'image/gif';
  return 'image/png';
}

async function copyImageDataUrlToClipboard(src: string): Promise<boolean> {
  if (typeof navigator === 'undefined' || !navigator.clipboard?.write || typeof ClipboardItem === 'undefined') {
    return false;
  }
  try {
    const img = await new Promise<HTMLImageElement>((resolve, reject) => {
      const el = new Image();
      el.onload = () => resolve(el);
      el.onerror = () => reject(new Error('Failed to decode image'));
      el.src = src;
    });
    const canvas = document.createElement('canvas');
    canvas.width = img.naturalWidth || img.width || 1;
    canvas.height = img.naturalHeight || img.height || 1;
    const ctx = canvas.getContext('2d');
    if (!ctx) return false;
    ctx.drawImage(img, 0, 0);
    const blob = await new Promise<Blob | null>((resolve) => canvas.toBlob(resolve, 'image/png'));
    if (!blob) return false;
    await navigator.clipboard.write([new ClipboardItem({ 'image/png': blob })]);
    return true;
  } catch {
    return false;
  }
}

/** Render a clean frosted-canvas image lightbox with zoom, pan, copy, and download. */
export const ImageLightbox = memo(function ImageLightbox({
  images,
  activeIndex,
  onChangeIndex,
  onClose,
  client,
  threadId,
}: ImageLightboxProps) {
  const { t } = useI18n();
  const resolvedCacheRef = useRef(new Map<string, string>());
  const [resolvedMap, setResolvedMap] = useState<Record<string, string>>({});
  const [zoom, setZoom] = useState(1);
  const [pan, setPan] = useState<{ x: number; y: number }>({ x: 0, y: 0 });
  const [isDragging, setIsDragging] = useState(false);
  const [copied, setCopied] = useState(false);

  const dragRef = useRef<{ startX: number; startY: number; originX: number; originY: number } | null>(null);
  const copiedTimerRef = useRef<number | null>(null);

  const isOpen = activeIndex !== null && activeIndex >= 0 && activeIndex < images.length;
  const current = isOpen ? images[activeIndex] : undefined;

  const resetZoom = useCallback(() => {
    setZoom(1);
    setPan({ x: 0, y: 0 });
  }, []);

  const stepZoom = useCallback((delta: number) => {
    setZoom((prev) => {
      const next = clampZoom(prev + delta);
      if (next <= 1) setPan({ x: 0, y: 0 });
      return next;
    });
  }, []);

  useEffect(() => {
    resetZoom();
    setCopied(false);
    setIsDragging(false);
    dragRef.current = null;
  }, [activeIndex, isOpen, resetZoom]);

  useEffect(() => {
    return () => {
      if (copiedTimerRef.current !== null) window.clearTimeout(copiedTimerRef.current);
    };
  }, []);

  useEffect(() => {
    if (!isOpen) return undefined;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        e.preventDefault();
        onClose();
        return;
      }
      if (e.key === '=' || e.key === '+') {
        e.preventDefault();
        stepZoom(ZOOM_STEP);
        return;
      }
      if (e.key === '-') {
        e.preventDefault();
        stepZoom(-ZOOM_STEP);
        return;
      }
      if (e.key === '0') {
        e.preventDefault();
        resetZoom();
        return;
      }
      if (images.length > 1 && e.key === 'ArrowLeft') {
        e.preventDefault();
        onChangeIndex((activeIndex - 1 + images.length) % images.length);
      } else if (images.length > 1 && e.key === 'ArrowRight') {
        e.preventDefault();
        onChangeIndex((activeIndex + 1) % images.length);
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [activeIndex, images.length, isOpen, onChangeIndex, onClose, resetZoom, stepZoom]);

  useEffect(() => {
    if (!current || current.fullSrc || !current.filePath || !client || !threadId) {
      return undefined;
    }
    const cacheKey = `${threadId}:${current.filePath}`;
    if (resolvedCacheRef.current.has(cacheKey)) return undefined;

    let alive = true;
    const mime = inferImageMime(current);
    void client
      .call('fs.read', {
        thread_id: threadId,
        path: current.filePath,
        encoding: 'binary',
        max_bytes: 12_000_000,
      })
      .then((res) => {
        if (!alive || !res?.content) return;
        const dataUrl = `data:${mime};base64,${res.content}`;
        resolvedCacheRef.current.set(cacheKey, dataUrl);
        setResolvedMap((prev) => (prev[cacheKey] === dataUrl ? prev : { ...prev, [cacheKey]: dataUrl }));
      })
      .catch(() => {
        /* keep preview thumbnail when disk attachment cannot be read */
      });
    return () => {
      alive = false;
    };
  }, [client, current, threadId]);

  if (!isOpen || !current || typeof document === 'undefined') return null;

  const cacheKey = current.filePath && threadId ? `${threadId}:${current.filePath}` : '';
  const src =
    current.fullSrc ||
    (cacheKey ? resolvedMap[cacheKey] || resolvedCacheRef.current.get(cacheKey) : undefined) ||
    current.previewSrc;

  const handleCopy = () => {
    if (!src) return;
    void copyImageDataUrlToClipboard(src).then((ok) => {
      if (!ok) return;
      setCopied(true);
      if (copiedTimerRef.current !== null) window.clearTimeout(copiedTimerRef.current);
      copiedTimerRef.current = window.setTimeout(() => setCopied(false), 1500);
    });
  };

  const handleDownload = () => {
    if (!src) return;
    const a = document.createElement('a');
    a.href = src;
    a.download = current.label || 'image.png';
    document.body.appendChild(a);
    a.click();
    document.body.removeChild(a);
  };

  const handleWheel = (e: ReactWheelEvent<HTMLDivElement>) => {
    stepZoom(e.deltaY < 0 ? ZOOM_STEP : -ZOOM_STEP);
  };

  const handlePointerDown = (e: ReactPointerEvent<HTMLImageElement>) => {
    if (zoom <= 1) return;
    e.preventDefault();
    e.stopPropagation();
    e.currentTarget.setPointerCapture(e.pointerId);
    setIsDragging(true);
    dragRef.current = {
      startX: e.clientX,
      startY: e.clientY,
      originX: pan.x,
      originY: pan.y,
    };
  };

  const handlePointerMove = (e: ReactPointerEvent<HTMLImageElement>) => {
    if (!dragRef.current) return;
    setPan({
      x: dragRef.current.originX + (e.clientX - dragRef.current.startX),
      y: dragRef.current.originY + (e.clientY - dragRef.current.startY),
    });
  };

  const handlePointerUp = () => {
    dragRef.current = null;
    setIsDragging(false);
  };

  const actionBtnClass =
    'inline-flex h-9 w-9 items-center justify-center rounded-full border border-hairline bg-surface-container-lowest/95 text-on-surface-variant shadow-sm transition-colors hover:bg-surface-container hover:text-on-surface';

  return createPortal(
    <div
      role="dialog"
      aria-modal="true"
      aria-label={current.label}
      onClick={onClose}
      onWheel={handleWheel}
      className="fixed inset-0 z-50 flex select-none items-center justify-center bg-surface-container-lowest/90 backdrop-blur-md"
    >
      <div
        onClick={(e) => e.stopPropagation()}
        className="fixed right-6 top-12 z-10 flex items-center gap-2"
      >
        {src && (
          <>
            <button
              type="button"
              aria-label={copied ? t('composer.copiedImage') : t('composer.copyImage')}
              title={copied ? t('composer.copiedImage') : t('composer.copyImage')}
              onClick={handleCopy}
              className={actionBtnClass}
            >
              <Icon name={copied ? 'check' : 'content_copy'} size={16} />
            </button>
            <button
              type="button"
              aria-label={t('composer.downloadImage')}
              title={t('composer.downloadImage')}
              onClick={handleDownload}
              className={actionBtnClass}
            >
              <Icon name="download" size={16} />
            </button>
          </>
        )}
        <button
          type="button"
          aria-label={t('composer.closePreview')}
          title={t('composer.closePreview')}
          onClick={onClose}
          className={actionBtnClass}
        >
          <Icon name="close" size={18} />
        </button>
      </div>

      {images.length > 1 && (
        <>
          <button
            type="button"
            aria-label={t('composer.prevImage')}
            title={t('composer.prevImage')}
            onClick={(e) => {
              e.stopPropagation();
              onChangeIndex((activeIndex - 1 + images.length) % images.length);
            }}
            className="fixed left-6 top-1/2 z-10 inline-flex h-10 w-10 -translate-y-1/2 items-center justify-center rounded-full border border-hairline bg-surface-container-lowest/95 text-on-surface shadow-popover transition-colors hover:bg-surface-container"
          >
            <Icon name="chevron_left" size={20} />
          </button>
          <button
            type="button"
            aria-label={t('composer.nextImage')}
            title={t('composer.nextImage')}
            onClick={(e) => {
              e.stopPropagation();
              onChangeIndex((activeIndex + 1) % images.length);
            }}
            className="fixed right-6 top-1/2 z-10 inline-flex h-10 w-10 -translate-y-1/2 items-center justify-center rounded-full border border-hairline bg-surface-container-lowest/95 text-on-surface shadow-popover transition-colors hover:bg-surface-container"
          >
            <Icon name="chevron_right" size={20} />
          </button>
        </>
      )}

      {src ? (
        <img
          src={src}
          alt={current.label}
          draggable={false}
          onClick={(e) => e.stopPropagation()}
          onDoubleClick={(e) => {
            e.stopPropagation();
            if (zoom > 1.05) {
              resetZoom();
            } else {
              setZoom(2);
              setPan({ x: 0, y: 0 });
            }
          }}
          onPointerDown={handlePointerDown}
          onPointerMove={handlePointerMove}
          onPointerUp={handlePointerUp}
          onPointerCancel={handlePointerUp}
          style={{
            transform: `translate3d(${pan.x}px, ${pan.y}px, 0) scale(${zoom})`,
          }}
          className={cx(
            'max-h-[82vh] max-w-[88vw] rounded-xl border border-hairline/60 bg-surface-container-lowest object-contain shadow-popover',
            !isDragging && 'transition-transform duration-100 ease-out',
            zoom > 1 ? (isDragging ? 'cursor-grabbing' : 'cursor-grab') : 'cursor-zoom-in',
          )}
        />
      ) : (
        <div
          onClick={(e) => e.stopPropagation()}
          className="flex h-48 w-64 items-center justify-center rounded-xl border border-hairline bg-surface-container-lowest text-on-surface-variant shadow-popover"
        >
          <Icon name="image" size={28} />
        </div>
      )}

      <div
        onClick={(e) => e.stopPropagation()}
        className="fixed bottom-6 left-1/2 z-10 flex -translate-x-1/2 items-center gap-1 rounded-full border border-hairline bg-surface-container-lowest/95 px-2 py-1 shadow-popover"
      >
        <button
          type="button"
          aria-label={t('composer.zoomOut')}
          title={t('composer.zoomOut')}
          disabled={zoom <= MIN_ZOOM}
          onClick={() => stepZoom(-ZOOM_STEP)}
          className="inline-flex h-8 w-8 items-center justify-center rounded-full text-on-surface-variant transition-colors hover:bg-surface-container hover:text-on-surface disabled:opacity-40"
        >
          <Icon name="remove" size={16} />
        </button>
        <button
          type="button"
          aria-label={t('composer.resetZoom')}
          title={t('composer.resetZoom')}
          onClick={resetZoom}
          className="min-w-[56px] rounded-full px-2 py-1 font-label text-label-md text-on-surface tabular-nums transition-colors hover:bg-surface-container"
        >
          {Math.round(zoom * 100)}%
        </button>
        <button
          type="button"
          aria-label={t('composer.zoomIn')}
          title={t('composer.zoomIn')}
          disabled={zoom >= MAX_ZOOM}
          onClick={() => stepZoom(ZOOM_STEP)}
          className="inline-flex h-8 w-8 items-center justify-center rounded-full text-on-surface-variant transition-colors hover:bg-surface-container hover:text-on-surface disabled:opacity-40"
        >
          <Icon name="add" size={16} />
        </button>
        {images.length > 1 && (
          <>
            <span className="mx-1 h-4 w-px bg-hairline" aria-hidden="true" />
            <span className="px-2 font-label text-label-sm text-on-surface-variant tabular-nums">
              {activeIndex + 1} / {images.length}
            </span>
          </>
        )}
      </div>
    </div>,
    document.body,
  );
});
