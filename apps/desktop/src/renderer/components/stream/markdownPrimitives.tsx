/**
 * Shared leaf primitives for `MarkdownView`: link safety, external/local links,
 * lazy-failing Markdown images, and memoized fenced `CodeBlock`.
 */
import { createContext, memo, useContext, useEffect, useState, type ReactNode } from 'react';
import { Icon, ScrollArea, cx } from '../ui';
import { AnimatedStreamText, type StreamRenderContext } from './StreamTextEffects';

// ---------------------------------------------------------------------------
// Constants & Context
// ---------------------------------------------------------------------------

export const LINK_CLS =
  'cursor-pointer text-on-surface underline decoration-outline-variant underline-offset-2 hover:text-primary hover:decoration-primary';

export const LocalLinkContext = createContext<((href: string) => void) | null>(null);

// ---------------------------------------------------------------------------
// Pure Helpers
// ---------------------------------------------------------------------------

/**
 * Normalizes a safe local/workspace file link (`docs/README.md`, `./a.ts#L10`,
 * `/abs/path.md`, or `file:///abs/path.md#L10-L20`) into a clean path suitable
 * for `fs.read` RPC, rejecting dangerous schemes (`javascript:`, `data:`, etc.).
 */
export function normalizeLocalFileHref(url: string): string | null {
  const clean = url.trim();
  if (!clean || clean.startsWith('#')) return null;
  const low = clean.toLowerCase();
  if (
    low.startsWith('javascript:') ||
    low.startsWith('vbscript:') ||
    low.startsWith('data:') ||
    low.startsWith('mailto:') ||
    low.startsWith('http://') ||
    low.startsWith('https://')
  ) {
    return null;
  }

  let pathPart = clean;
  if (low.startsWith('file://')) {
    pathPart = clean.slice('file://'.length);
    if (pathPart.toLowerCase().startsWith('localhost/')) {
      pathPart = pathPart.slice('localhost'.length);
    }
    // Strip leading slash before Windows drive letter: `/C:/foo` -> `C:/foo`
    if (/^\/[a-zA-Z]:[\\/]/.test(pathPart)) {
      pathPart = pathPart.slice(1);
    }
  } else if (clean.includes('://') || low.startsWith('file:')) {
    return null;
  }

  // Strip fragment (#L10-L20) and query string before passing to fs.read.
  const hashIdx = pathPart.indexOf('#');
  if (hashIdx >= 0) pathPart = pathPart.slice(0, hashIdx);
  const queryIdx = pathPart.indexOf('?');
  if (queryIdx >= 0) pathPart = pathPart.slice(0, queryIdx);

  try {
    pathPart = decodeURIComponent(pathPart);
  } catch {
    // Keep raw path if percent-encoding is malformed.
  }

  const trimmed = pathPart.trim();
  return trimmed ? trimmed : null;
}

/** Returns true for safe workspace-relative paths (rejecting scheme/protocol injections). */
export function isSafeRelativeWorkspaceLink(url: string): boolean {
  const clean = url.trim();
  if (!clean || clean.startsWith('#') || clean.startsWith('/')) return false;
  const low = clean.toLowerCase();
  if (
    low.startsWith('javascript:') ||
    low.startsWith('vbscript:') ||
    low.startsWith('data:') ||
    low.startsWith('file:') ||
    low.startsWith('mailto:') ||
    clean.includes('://')
  ) {
    return false;
  }
  return true;
}

/** Finds the byte/character offset of `needle` inside `source` starting at `cursor`. */
export function findOffset(
  source: string,
  needle: string,
  cursor: number,
): { offset: number; next: number } {
  if (!needle) return { offset: cursor, next: cursor };
  const idx = source.indexOf(needle, cursor);
  if (idx >= 0) return { offset: idx, next: idx + needle.length };
  return { offset: cursor, next: cursor + needle.length };
}

// ---------------------------------------------------------------------------
// Subcomponents
// ---------------------------------------------------------------------------

/** Renders an external HTTP/HTTPS/mailto link routed through `window.tobi.openExternal`. */
export const ExternalLink = memo(function ExternalLink({
  href,
  title,
  className,
  ariaLabel,
  children,
}: {
  href: string;
  title?: string;
  className: string;
  ariaLabel?: string;
  children: ReactNode;
}) {
  const open = (e: { preventDefault: () => void }) => {
    e.preventDefault();
    void window.tobi?.openExternal?.(href);
  };
  return (
    <a
      href={href}
      title={title || href}
      aria-label={ariaLabel}
      onClick={open}
      onAuxClick={(e) => {
        if (e.button === 1) open(e);
      }}
      className={className}
    >
      {children}
    </a>
  );
});

/** Renders a protocol-checked Markdown image with fallback card on load failure. */
export const MarkdownImage = memo(function MarkdownImage({
  src,
  alt,
  title,
  inLink = false,
}: {
  src: string;
  alt: string;
  title?: string;
  inLink?: boolean;
}) {
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    setFailed(false);
  }, [src]);
  const safeSrc = /^(?:https?:\/\/|data:image\/)/i.test(src);
  const isSvg = /^data:image\/svg\+xml/i.test(src);

  if (!safeSrc || failed) {
    return (
      <span className="inline-flex max-w-full items-center gap-rel-related rounded-md border border-hairline bg-surface-container-low px-inset-xs py-0 leading-5 align-middle font-body text-body-sm text-on-surface-variant">
        <Icon name="image" size={14} className="shrink-0 text-on-surface-variant" />
        <span className="truncate">{alt || title || src}</span>
        {!inLink && /^https?:\/\//i.test(src) && (
          <ExternalLink
            href={src}
            title={title || src}
            ariaLabel={title || alt || src}
            className="inline-flex items-center text-on-surface hover:text-primary"
          >
            <Icon name="open_in_new" size={12} />
          </ExternalLink>
        )}
      </span>
    );
  }

  return (
    <span className="inline-flex max-w-full flex-col gap-1 align-middle">
      <img
        src={src}
        alt={alt}
        title={title || alt}
        loading="lazy"
        referrerPolicy="no-referrer"
        onError={() => setFailed(true)}
        className={
          isSvg
            ? 'max-h-28 max-w-full object-contain'
            : 'max-h-72 max-w-full rounded-md border border-hairline bg-surface-container-low object-contain'
        }
      />
      {!inLink && !isSvg && (alt || title) && (
        <span className="font-label text-label-sm text-on-surface-variant">
          {title || alt}
        </span>
      )}
    </span>
  );
});

/** Renders a workspace/local clickable link when a local-link handler is present. */
export const LocalOrStaticLink = memo(function LocalOrStaticLink({
  url,
  title,
  children,
}: {
  url: string;
  title?: string;
  children: ReactNode;
}) {
  const onOpenLocalLink = useContext(LocalLinkContext);
  const normalizedTarget = onOpenLocalLink ? normalizeLocalFileHref(url) : null;
  if (onOpenLocalLink && normalizedTarget) {
    return (
      <button
        type="button"
        title={title || normalizedTarget}
        onClick={() => onOpenLocalLink(normalizedTarget)}
        className={cx('inline p-0 text-left', LINK_CLS)}
      >
        {children}
      </button>
    );
  }
  return (
    <span
      title={title || url}
      className="underline decoration-outline-variant underline-offset-2 text-on-surface"
    >
      {children}
    </span>
  );
});

/** Renders a fenced code block with language badge, copy button, and optional stream FX. */
export const CodeBlock = memo(function CodeBlock({
  lang,
  code,
  startOffset = 0,
  codeCtx,
}: {
  lang?: string;
  code: string;
  startOffset?: number;
  codeCtx?: StreamRenderContext;
}) {
  const [copied, setCopied] = useState(false);
  const copy = () => {
    void navigator.clipboard?.writeText(code);
    setCopied(true);
    setTimeout(() => setCopied(false), 1200);
  };
  return (
    <div className="overflow-clip rounded-lg border border-hairline bg-surface-container-low">
      <div className="flex items-center justify-between border-b border-hairline bg-surface-container px-gutter-sm py-1">
        <span className="font-code text-code-sm text-on-surface-variant">{lang || 'text'}</span>
        <button
          type="button"
          onClick={copy}
          className="inline-flex items-center gap-1 rounded-sm px-2 py-0 font-label text-label-sm text-on-surface-variant transition-colors hover:bg-surface-container-high hover:text-on-surface"
        >
          <Icon name={copied ? 'check' : 'content_copy'} size={13} />
          <span>{copied ? 'Copied' : 'Copy'}</span>
        </button>
      </div>
      <ScrollArea axis="x" stickyHorizontal noEndClearance>
        <pre className="p-gutter-sm font-code text-code-md leading-[1.55] text-on-surface selectable">
          <code>
            {codeCtx && !codeCtx.settled ? (
              <AnimatedStreamText text={code} startOffset={startOffset} ctx={codeCtx} preserveWhitespace />
            ) : (
              code
            )}
          </code>
        </pre>
      </ScrollArea>
    </div>
  );
});
