/**
 * Core Markdown renderer (`Markdown`), inline AST node renderer (`ExternalLink`,
 * `renderInlineNodes`), collapsible `<details>` block (`MarkdownDetails`), and
 * re-exports of `AssistantMessage` and `StreamRowView`.
 */
import { Fragment, memo, useCallback, useMemo, useState, type ReactNode } from 'react';
import { useI18n } from '../../i18n';
import { ExpandChevron, Expandable } from '../ui';
import { AnimatedStreamText, type StreamRenderContext } from './StreamTextEffects';
import { MemoMarkdownBlock } from './markdownBlockViews';
import {
  parseBlocks,
  parseInline,
  splitIncrementalMarkdown,
  type InlineNode,
} from './markdownCore';
import { GlossaryTerm } from './GlossaryTerm';
import { LINK_CLS, LocalOrStaticLink, MarkdownImage } from './markdownPrimitives';

export { AssistantMessage } from './AssistantMessage';
export { StreamRowView } from './StreamRowView';

// ---------------------------------------------------------------------------
// External Link & Inline Renderer
// ---------------------------------------------------------------------------

function ExternalLink({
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
}

function renderStreamSlice(
  slice: string,
  absOffset: number,
  proseCtx?: StreamRenderContext,
): ReactNode {
  if (!proseCtx || proseCtx.settled || !slice) return slice;
  return <AnimatedStreamText text={slice} startOffset={absOffset} ctx={proseCtx} />;
}

function renderInlineNodes(
  nodes: InlineNode[],
  depth: number,
  baseOffset: number,
  proseCtx?: StreamRenderContext,
  inLink = false,
): ReactNode[] {
  const settledFast = !proseCtx || proseCtx.settled;
  return nodes.map((node, idx) => {
    switch (node.type) {
      case 'text':
        if (settledFast) return node.value;
        return (
          <Fragment key={`t-${idx}`}>
            {renderStreamSlice(node.value, baseOffset + node.offset, proseCtx)}
          </Fragment>
        );
      case 'code':
        return (
          <code
            key={`c-${idx}`}
            className="rounded-sm border border-hairline/70 bg-surface-container-low px-1 py-0 font-code text-[0.86em] [overflow-wrap:anywhere]"
          >
            {settledFast
              ? node.value
              : renderStreamSlice(node.value, baseOffset + node.offset + node.backticks, proseCtx)}
          </code>
        );
      case 'image':
        return (
          <MarkdownImage
            key={`img-${idx}`}
            src={node.src}
            alt={node.alt}
            title={node.title}
            inLink={inLink}
          />
        );
      case 'bold_italic':
        return (
          <strong key={`bi-${idx}`} className="font-semibold">
            <em>
              {renderInlineNodes(node.children, depth + 1, baseOffset + node.offset + 3, proseCtx, inLink)}
            </em>
          </strong>
        );
      case 'bold':
        return (
          <strong key={`b-${idx}`} className="font-semibold">
            {renderInlineNodes(node.children, depth + 1, baseOffset + node.offset + 2, proseCtx, inLink)}
          </strong>
        );
      case 'strike':
        return (
          <del key={`s-${idx}`} className="line-through text-on-surface-variant">
            {renderInlineNodes(node.children, depth + 1, baseOffset + node.offset + 2, proseCtx, inLink)}
          </del>
        );
      case 'italic':
        return (
          <em key={`i-${idx}`} className="italic">
            {renderInlineNodes(node.children, depth + 1, baseOffset + node.offset + 1, proseCtx, inLink)}
          </em>
        );
      case 'footnote_ref':
        return (
          <sup
            key={`fn-${idx}`}
            className="ml-rel-tight rounded bg-surface-container px-inset-micro py-0 font-code text-[0.72em] text-on-surface-variant"
          >
            {node.id}
          </sup>
        );
      case 'glossary': {
        const inner = renderInlineNodes(
          node.children,
          depth + 1,
          baseOffset + node.offset + 1,
          proseCtx,
          inLink,
        );
        return (
          <GlossaryTerm
            key={`gl-${idx}`}
            term={node.term}
            explanation={node.explanation}
          >
            {inner}
          </GlossaryTerm>
        );
      }
      case 'link': {
        const inner = renderInlineNodes(
          node.children,
          depth + 1,
          baseOffset + node.offset + 1,
          proseCtx,
          true,
        );
        if (/^https?:\/\//i.test(node.url)) {
          return (
            <ExternalLink
              key={`l-${idx}`}
              href={node.url}
              title={node.title || node.url}
              className={LINK_CLS}
            >
              {inner}
            </ExternalLink>
          );
        }
        return (
          <LocalOrStaticLink key={`l-${idx}`} url={node.url} title={node.title}>
            {inner}
          </LocalOrStaticLink>
        );
      }
      case 'autolink':
        return (
          <ExternalLink key={`al-${idx}`} href={node.url} title={node.url} className={LINK_CLS}>
            {settledFast
              ? node.url
              : renderStreamSlice(node.url, baseOffset + node.offset + 1, proseCtx)}
          </ExternalLink>
        );
      case 'email':
        return (
          <ExternalLink
            key={`em-${idx}`}
            href={`mailto:${node.email}`}
            title={node.email}
            className={LINK_CLS}
          >
            {settledFast
              ? node.email
              : renderStreamSlice(node.email, baseOffset + node.offset + 1, proseCtx)}
          </ExternalLink>
        );
      case 'kbd':
        return (
          <kbd
            key={`kbd-${idx}`}
            className="rounded border border-hairline bg-surface-container px-inset-xs py-0 leading-5 font-code text-[0.82em] text-on-surface shadow-xs"
          >
            {settledFast
              ? node.value
              : renderStreamSlice(node.value, baseOffset + node.offset + 5, proseCtx)}
          </kbd>
        );
      case 'bare_url':
        return (
          <Fragment key={`bu-${idx}`}>
            <ExternalLink href={node.url} title={node.url} className={LINK_CLS}>
              {settledFast
                ? node.url
                : renderStreamSlice(node.url, baseOffset + node.offset, proseCtx)}
            </ExternalLink>
            {node.trailing
              ? settledFast
                ? node.trailing
                : renderStreamSlice(node.trailing, baseOffset + node.offset + node.url.length, proseCtx)
              : null}
          </Fragment>
        );
      default:
        return null;
    }
  });
}

function renderInline(
  text: string,
  depth = 0,
  baseOffset = 0,
  proseCtx?: StreamRenderContext,
  inLink = false,
): ReactNode[] {
  return renderInlineNodes(parseInline(text, depth), depth, baseOffset, proseCtx, inLink);
}

// ---------------------------------------------------------------------------
// Details & Markdown Root
// ---------------------------------------------------------------------------

const MarkdownDetails = memo(function MarkdownDetails({
  summary,
  body,
  defaultOpen = false,
  baseOffset = 0,
  proseCtx,
  codeCtx,
  blockDepth = 0,
}: {
  summary: string;
  body: string;
  defaultOpen?: boolean;
  baseOffset?: number;
  proseCtx?: StreamRenderContext;
  codeCtx?: StreamRenderContext;
  blockDepth?: number;
}) {
  const { t } = useI18n();
  const [open, setOpen] = useState(defaultOpen);
  const [everOpened, setEverOpened] = useState(defaultOpen);
  const toggle = () => {
    setOpen((prev) => {
      const next = !prev;
      if (next) setEverOpened(true);
      return next;
    });
  };

  return (
    <div className="rounded-lg border border-hairline bg-surface-container-low/50 px-3 py-2">
      <button
        type="button"
        onClick={toggle}
        aria-expanded={open}
        className="flex w-full items-center gap-rel-related text-left font-label text-label-md text-on-surface transition-colors hover:text-primary"
      >
        <ExpandChevron open={open} size={15} className="shrink-0 text-on-surface-variant" />
        <span className="min-w-0 flex-1 selectable">
          {summary ? renderInline(summary, 0, baseOffset, proseCtx) : t('stream.details')}
        </span>
      </button>
      <Expandable open={open}>
        {(open || everOpened) && (
          <div className="mt-2 border-t border-hairline/70 pt-2">
            <Markdown
              text={body}
              baseOffset={baseOffset + summary.length}
              proseCtx={proseCtx}
              codeCtx={codeCtx}
              blockDepth={blockDepth + 1}
            />
          </div>
        )}
      </Expandable>
    </div>
  );
});

const renderDetailsBlock = (props: {
  summary: string;
  body: string;
  defaultOpen?: boolean;
  baseOffset?: number;
  proseCtx?: StreamRenderContext;
  codeCtx?: StreamRenderContext;
  blockDepth?: number;
}) => <MarkdownDetails {...props} />;

const renderNestedMarkdown = (props: {
  text: string;
  baseOffset?: number;
  proseCtx?: StreamRenderContext;
  codeCtx?: StreamRenderContext;
  blockDepth?: number;
}) => <Markdown {...props} />;

/**
 * Pure-TS Markdown renderer with incremental committed/tail block memoization.
 */
export const Markdown = memo(function Markdown({
  text,
  baseOffset = 0,
  proseCtx,
  codeCtx,
  blockDepth = 0,
}: {
  text: string;
  baseOffset?: number;
  proseCtx?: StreamRenderContext;
  codeCtx?: StreamRenderContext;
  blockDepth?: number;
}) {
  const isStreaming = Boolean(proseCtx && !proseCtx.settled);
  const split = useMemo(
    () => (isStreaming ? splitIncrementalMarkdown(text) : null),
    [isStreaming, text],
  );
  const settledBlocks = useMemo(
    () => (isStreaming ? null : parseBlocks(text)),
    [isStreaming, text],
  );

  const renderInlineStable = useCallback(renderInline, []);

  if (split) {
    return (
      <div className="flex w-full min-w-0 flex-col gap-gutter-sm">
        {split.committed.map((item, i) => (
          <MemoMarkdownBlock
            key={i}
            b={item.block}
            blockOffset={baseOffset + item.offset}
            proseCtx={proseCtx}
            codeCtx={codeCtx}
            blockDepth={blockDepth}
            renderInline={renderInlineStable}
            renderDetails={renderDetailsBlock}
            renderMarkdown={renderNestedMarkdown}
          />
        ))}
        {split.tail.map((item, j) => (
          <MemoMarkdownBlock
            key={split.committed.length + j}
            b={item.block}
            blockOffset={baseOffset + item.offset}
            proseCtx={proseCtx}
            codeCtx={codeCtx}
            blockDepth={blockDepth}
            renderInline={renderInlineStable}
            renderDetails={renderDetailsBlock}
            renderMarkdown={renderNestedMarkdown}
          />
        ))}
      </div>
    );
  }

  return (
    <div className="flex w-full flex-col gap-gutter-sm">
      {(settledBlocks ?? []).map((b, i) => (
        <MemoMarkdownBlock
          key={i}
          b={b}
          blockOffset={baseOffset}
          proseCtx={proseCtx}
          codeCtx={codeCtx}
          blockDepth={blockDepth}
          renderInline={renderInlineStable}
          renderDetails={renderDetailsBlock}
          renderMarkdown={renderNestedMarkdown}
        />
      ))}
    </div>
  );
});
