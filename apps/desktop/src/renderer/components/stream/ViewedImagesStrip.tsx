/**
 * Codex-style horizontal rounded thumbnail gallery (`ViewedImagesStrip`) for
 * model-inspected images (`view_image` or auto-visual `read_file`).
 *
 * Strictly obeys Tobi's Pure-RPC Desktop invariant: images are fetched lazily
 * through `fs.read` (`encoding: 'binary'`), cached in a bounded in-memory LRU,
 * and opened in the shared `ImageLightbox` on click.
 */
import { memo, useEffect, useMemo, useState } from 'react';
import type { TobiRpcClient } from '../../../rpc/client';
import type { ToolCallItem } from '../../../rpc/protocol';
import { useI18n } from '../../i18n';
import { ImageLightbox, type LightboxImageItem } from '../composer/ImageLightbox';
import { ExpandChevron, Icon, cx } from '../ui';

export interface ViewedImageEntry {
  id: string;
  path: string;
  name: string;
  mimeType: string;
  width?: number;
  height?: number;
  bytes?: number;
}

const IMAGE_DATA_CACHE = new Map<string, string>();
const MAX_CACHED_IMAGES = 48;

function cacheImageDataUrl(key: string, dataUrl: string): void {
  if (IMAGE_DATA_CACHE.has(key)) {
    IMAGE_DATA_CACHE.delete(key);
  }
  IMAGE_DATA_CACHE.set(key, dataUrl);
  while (IMAGE_DATA_CACHE.size > MAX_CACHED_IMAGES) {
    const oldest = IMAGE_DATA_CACHE.keys().next().value;
    if (oldest !== undefined) IMAGE_DATA_CACHE.delete(oldest);
    else break;
  }
}

function inferMimeFromPath(filePath: string): string {
  const lower = filePath.toLowerCase();
  if (lower.endsWith('.jpg') || lower.endsWith('.jpeg')) return 'image/jpeg';
  if (lower.endsWith('.webp')) return 'image/webp';
  if (lower.endsWith('.gif')) return 'image/gif';
  return 'image/png';
}

function baseNameOf(p: string): string {
  const norm = p.replace(/\\/g, '/');
  const idx = norm.lastIndexOf('/');
  return idx >= 0 ? norm.slice(idx + 1) : norm;
}

/** Extract viewed raster image metadata from a list of tool calls. */
export function extractViewedImages(calls: ToolCallItem[]): ViewedImageEntry[] {
  const out: ViewedImageEntry[] = [];
  const seen = new Set<string>();
  for (const call of calls) {
    const res =
      typeof call.result === 'object' && call.result !== null
        ? (call.result as Record<string, unknown>)
        : null;
    const metas = Array.isArray(res?.images_meta) ? res.images_meta : null;
    if (metas && metas.length > 0) {
      metas.forEach((raw, idx) => {
        if (!raw || typeof raw !== 'object') return;
        const m = raw as Record<string, unknown>;
        const p = typeof m.path === 'string' && m.path ? m.path : '';
        if (!p) return;
        const id = `${call.item_id}:${idx}:${p}`;
        if (seen.has(id)) return;
        seen.add(id);
        out.push({
          id,
          path: p,
          name: typeof m.name === 'string' && m.name ? m.name : baseNameOf(p),
          mimeType:
            typeof m.mime_type === 'string' && m.mime_type.startsWith('image/')
              ? m.mime_type
              : inferMimeFromPath(p),
          width: typeof m.width === 'number' ? m.width : undefined,
          height: typeof m.height === 'number' ? m.height : undefined,
          bytes: typeof m.bytes === 'number' ? m.bytes : undefined,
        });
      });
      continue;
    }
    if (call.tool_name.toLowerCase() === 'view_image' && call.ok !== false) {
      const argPath =
        typeof call.arguments?.path === 'string' && call.arguments.path
          ? call.arguments.path
          : '';
      if (!argPath) continue;
      const id = `${call.item_id}:0:${argPath}`;
      if (seen.has(id)) continue;
      seen.add(id);
      out.push({
        id,
        path: argPath,
        name: baseNameOf(argPath),
        mimeType: inferMimeFromPath(argPath),
      });
    }
  }
  return out;
}

const ViewedImageThumb = memo(function ViewedImageThumb({
  entry,
  client,
  threadId,
  onClick,
}: {
  entry: ViewedImageEntry;
  client?: TobiRpcClient;
  threadId?: string;
  onClick: () => void;
}) {
  const cacheKey = threadId ? `${threadId}:${entry.path}` : entry.path;
  const [src, setSrc] = useState<string | null>(() => IMAGE_DATA_CACHE.get(cacheKey) ?? null);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    const cached = IMAGE_DATA_CACHE.get(cacheKey);
    if (cached) {
      setSrc(cached);
      setFailed(false);
      return undefined;
    }
    if (!client || !threadId) return undefined;
    let alive = true;
    void client
      .call('fs.read', {
        thread_id: threadId,
        path: entry.path,
        encoding: 'binary',
        max_bytes: 12_000_000,
      })
      .then((res) => {
        if (!alive) return;
        if (!res?.content) {
          setFailed(true);
          return;
        }
        const dataUrl = `data:${entry.mimeType};base64,${res.content}`;
        cacheImageDataUrl(cacheKey, dataUrl);
        setSrc(dataUrl);
      })
      .catch(() => {
        if (alive) setFailed(true);
      });
    return () => {
      alive = false;
    };
  }, [cacheKey, client, entry.mimeType, entry.path, threadId]);

  const aspectStyle =
    entry.width && entry.height && entry.width > 0 && entry.height > 0
      ? { aspectRatio: `${entry.width} / ${entry.height}` }
      : undefined;

  return (
    <button
      type="button"
      onClick={onClick}
      title={entry.path}
      style={aspectStyle}
      className={cx(
        'group relative h-28 shrink-0 overflow-hidden rounded-xl border border-hairline/80 bg-surface-container-low/70',
        'transition-all duration-state-change ease-state-change hover:border-outline hover:shadow-sm',
        !aspectStyle && 'min-w-[112px] max-w-[200px]',
      )}
    >
      {src ? (
        <img
          src={src}
          alt={entry.name}
          loading="lazy"
          className="h-full w-full object-cover transition-transform duration-200 group-hover:scale-[1.02]"
        />
      ) : failed ? (
        <div className="flex h-full w-32 flex-col items-center justify-center gap-1 px-2 text-on-surface-variant">
          <Icon name="broken_image" size={20} />
          <span className="max-w-full truncate font-code text-[11px]">{entry.name}</span>
        </div>
      ) : (
        <div className="flex h-full w-36 animate-pulse items-center justify-center bg-surface-container/60 text-on-surface-variant/60">
          <Icon name="image" size={20} />
        </div>
      )}
    </button>
  );
});

/** Collapsible horizontal thumbnail strip for model-inspected images. */
export const ViewedImagesStrip = memo(function ViewedImagesStrip({
  images,
  client,
  threadId,
  defaultOpen = true,
  showHeader = true,
}: {
  images: ViewedImageEntry[];
  client?: TobiRpcClient;
  threadId?: string;
  defaultOpen?: boolean;
  showHeader?: boolean;
}) {
  const { t } = useI18n();
  const [open, setOpen] = useState(defaultOpen);
  const [lightboxIdx, setLightboxIdx] = useState<number | null>(null);

  const lightboxItems = useMemo<LightboxImageItem[]>(
    () =>
      images.map((img) => {
        const key = threadId ? `${threadId}:${img.path}` : img.path;
        const cached = IMAGE_DATA_CACHE.get(key);
        return {
          id: img.id,
          label: img.name,
          filePath: img.path,
          mimeType: img.mimeType,
          previewSrc: cached,
          fullSrc: cached,
        };
      }),
    [images, threadId, lightboxIdx],
  );

  if (images.length === 0) return null;

  return (
    <div className="flex flex-col gap-2">
      {showHeader && (
        <button
          type="button"
          onClick={() => setOpen((v) => !v)}
          aria-expanded={open}
          className="inline-flex items-center gap-2 self-start rounded px-1 py-1 -ml-1 text-on-surface-variant transition-colors hover:text-on-surface"
        >
          <Icon name="photo_library" size={15} className="shrink-0 text-on-surface-variant/80" />
          <span className="font-body text-body-sm tabular-nums">
            {t('stream.viewedImagesSummary', { count: images.length })}
          </span>
          <ExpandChevron open={open} size={14} className="text-on-surface-variant/75" />
        </button>
      )}

      {open && (
        <div
          className={cx(
            'flex items-center gap-2 overflow-x-auto pb-1',
            showHeader && 'border-l border-hairline/70 pl-3 ml-2',
          )}
        >
          {images.map((img, idx) => (
            <ViewedImageThumb
              key={img.id}
              entry={img}
              client={client}
              threadId={threadId}
              onClick={() => setLightboxIdx(idx)}
            />
          ))}
        </div>
      )}

      <ImageLightbox
        images={lightboxItems}
        activeIndex={lightboxIdx}
        onChangeIndex={setLightboxIdx}
        onClose={() => setLightboxIdx(null)}
        client={client}
        threadId={threadId}
      />
    </div>
  );
});
