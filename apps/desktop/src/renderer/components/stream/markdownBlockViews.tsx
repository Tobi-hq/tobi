/**
 * Block-level AST sub-renderers (`MarkdownList`, `MemoMarkdownBlock`) for `MarkdownView`.
 */
import { memo, type ReactNode } from 'react';
import { Icon, ScrollArea, cx } from '../ui';
import type { StreamRenderContext } from './StreamTextEffects';
import type { ListNode, MdBlock } from './markdownCore';
import { CodeBlock, findOffset } from './markdownPrimitives';

// ---------------------------------------------------------------------------
// Types
// ---------------------------------------------------------------------------

export type RenderInlineFn = (
  text: string,
  depth?: number,
  baseOffset?: number,
  proseCtx?: StreamRenderContext,
  inLink?: boolean,
) => ReactNode[];

export type RenderDetailsFn = (props: {
  summary: string;
  body: string;
  defaultOpen?: boolean;
  baseOffset?: number;
  proseCtx?: StreamRenderContext;
  codeCtx?: StreamRenderContext;
  blockDepth?: number;
}) => ReactNode;

export type RenderMarkdownFn = (props: {
  text: string;
  baseOffset?: number;
  proseCtx?: StreamRenderContext;
  codeCtx?: StreamRenderContext;
  blockDepth?: number;
}) => ReactNode;

// ---------------------------------------------------------------------------
// Subcomponents
// ---------------------------------------------------------------------------

function MarkdownList({
  node,
  sourceText,
  baseOffset,
  cursorRef,
  proseCtx,
  renderInline,
  listDepth = 0,
}: {
  node: ListNode;
  sourceText: string;
  baseOffset: number;
  cursorRef: { current: number };
  proseCtx?: StreamRenderContext;
  renderInline: RenderInlineFn;
  listDepth?: number;
}) {
  const Tag = node.ordered ? 'ol' : 'ul';
  const listCls = node.ordered
    ? listDepth === 0
      ? 'list-decimal pl-gutter-md flex flex-col gap-1'
      : 'list-decimal pl-gutter-md mt-1 flex flex-col gap-1'
    : listDepth === 0
      ? 'list-disc pl-gutter-md flex flex-col gap-1'
      : 'list-disc pl-gutter-md mt-1 flex flex-col gap-1';

  return (
    <Tag
      start={node.ordered && node.start && node.start !== 1 ? node.start : undefined}
      className={listCls}
    >
      {node.items.map((item, j) => {
        const loc = proseCtx && !proseCtx.settled
          ? findOffset(sourceText, item.text, cursorRef.current)
          : { offset: 0, next: cursorRef.current };
        cursorRef.current = loc.next;
        const isTask = item.checked !== undefined;
        return (
          <li
            key={j}
            className={cx(
              'font-body text-body-lg text-on-surface selectable [overflow-wrap:anywhere]',
              isTask && 'list-none -ml-4 flex flex-col gap-1',
            )}
          >
            <div className={cx(isTask && 'flex items-start gap-2')}>
              {isTask && (
                <Icon
                  name={item.checked ? 'check_box' : 'check_box_outline_blank'}
                  size={17}
                  className={cx(
                    'mt-1 shrink-0',
                    item.checked ? 'text-primary' : 'text-on-surface-variant',
                  )}
                />
              )}
              <span className={cx(item.checked && 'line-through text-on-surface-variant')}>
                {renderInline(item.text, 0, baseOffset + loc.offset, proseCtx)}
              </span>
            </div>
            {item.children.map((child, ci) => (
              <MarkdownList
                key={ci}
                node={child}
                sourceText={sourceText}
                baseOffset={baseOffset}
                cursorRef={cursorRef}
                proseCtx={proseCtx}
                renderInline={renderInline}
                listDepth={listDepth + 1}
              />
            ))}
          </li>
        );
      })}
    </Tag>
  );
}

/** Memoized renderer for a single parsed `MdBlock` node. */
export const MemoMarkdownBlock = memo(function MemoMarkdownBlock({
  b,
  blockOffset,
  proseCtx,
  codeCtx,
  blockDepth,
  renderInline,
  renderDetails,
  renderMarkdown,
}: {
  b: MdBlock;
  blockOffset: number;
  proseCtx?: StreamRenderContext;
  codeCtx?: StreamRenderContext;
  blockDepth: number;
  renderInline: RenderInlineFn;
  renderDetails: RenderDetailsFn;
  renderMarkdown: RenderMarkdownFn;
}) {
  const settledFast = !proseCtx || proseCtx.settled;

  if (b.type === 'heading') {
    const cls =
      b.level === 1
        ? 'font-headline text-headline-lg text-on-surface mt-gutter-xs'
        : b.level === 2
          ? 'font-headline text-headline-md text-on-surface mt-gutter-xs'
          : b.level === 3
            ? 'font-title text-title-md text-on-surface mt-gutter-2xs'
            : 'font-label text-label-lg text-on-surface mt-gutter-2xs';
    return (
      <div className={cx(cls, 'selectable [overflow-wrap:anywhere]')}>
        {renderInline(b.text, 0, blockOffset, proseCtx)}
      </div>
    );
  }
  if (b.type === 'list') {
    const cursorRef = { current: 0 };
    return (
      <MarkdownList
        node={b.node}
        sourceText=""
        baseOffset={blockOffset}
        cursorRef={cursorRef}
        proseCtx={proseCtx}
        renderInline={renderInline}
      />
    );
  }
  if (b.type === 'quote') {
    if (blockDepth >= 6) {
      return (
        <blockquote className="border-l-2 border-outline-variant pl-gutter-sm font-body text-body-lg text-on-surface-variant selectable whitespace-pre-wrap [overflow-wrap:anywhere]">
          {renderInline(b.text, 0, blockOffset, proseCtx)}
        </blockquote>
      );
    }
    return (
      <blockquote className="border-l-2 border-outline-variant pl-gutter-sm text-on-surface-variant">
        {renderMarkdown({
          text: b.text,
          baseOffset: blockOffset,
          proseCtx,
          codeCtx,
          blockDepth: blockDepth + 1,
        })}
      </blockquote>
    );
  }
  if (b.type === 'details') {
    return renderDetails({
      summary: b.summary,
      body: b.body,
      defaultOpen: b.defaultOpen,
      baseOffset: blockOffset,
      proseCtx,
      codeCtx,
      blockDepth,
    });
  }
  if (b.type === 'dl') {
    let off = blockOffset;
    return (
      <dl className="flex flex-col gap-2">
        {b.items.map((item, di) => {
          const termOff = off;
          if (!settledFast) off += item.term.length + 1;
          return (
            <div key={di} className="flex flex-col gap-rel-tight">
              <dt className="font-label text-label-lg font-semibold text-on-surface selectable">
                {renderInline(item.term, 0, termOff, proseCtx)}
              </dt>
              {item.definitions.map((def, dj) => {
                const defOff = off;
                if (!settledFast) off += def.length + 3;
                return (
                  <dd
                    key={dj}
                    className="border-l-2 border-hairline pl-gutter-sm font-body text-body-md text-on-surface-variant selectable"
                  >
                    {renderInline(def, 0, defOff, proseCtx)}
                  </dd>
                );
              })}
            </div>
          );
        })}
      </dl>
    );
  }
  if (b.type === 'footnotes') {
    let off = blockOffset;
    return (
      <aside className="mt-rel-related flex flex-col gap-rel-related border-t border-hairline pt-inset-sm">
        {b.items.map((fn) => {
          const fnOff = off;
          if (!settledFast) off += fn.text.length + 1;
          return (
            <div
              key={fn.id}
              className="flex items-baseline gap-rel-related font-body text-body-sm text-on-surface-variant selectable"
            >
              <span className="shrink-0 rounded bg-surface-container px-inset-xs py-0 font-code text-[11px] text-on-surface">
                [^{fn.id}]
              </span>
              <span className="min-w-0 flex-1">
                {renderInline(fn.text, 0, fnOff, proseCtx)}
              </span>
            </div>
          );
        })}
      </aside>
    );
  }
  if (b.type === 'table') {
    let off = blockOffset;
    return (
      <ScrollArea
        axis="x"
        stickyHorizontal
        noEndClearance
        className="w-full rounded-lg border border-hairline bg-surface-container-lowest"
        viewportClassName="w-full rounded-lg"
      >
        <table className="w-full border-collapse text-left font-body text-body-md">
          <thead className="border-b border-hairline bg-surface-container-low/80">
            <tr>
              {b.headers.map((cell, ci) => {
                const cellOff = off;
                if (!settledFast) off += cell.length + 3;
                const align = b.alignments[ci] ?? 'left';
                const alignCls =
                  align === 'center' ? 'text-center' : align === 'right' ? 'text-right' : 'text-left';
                return (
                  <th
                    key={ci}
                    className={cx('px-3 py-2 font-label text-label-md text-on-surface selectable', alignCls)}
                  >
                    {renderInline(cell, 0, cellOff, proseCtx)}
                  </th>
                );
              })}
            </tr>
          </thead>
          <tbody className="divide-y divide-hairline/70">
            {b.rows.map((row, ri) => (
              <tr key={ri} className="hover:bg-surface-container-low/40">
                {b.headers.map((_, ci) => {
                  const cellText = row[ci] ?? '';
                  const cellOff = off;
                  if (!settledFast) off += cellText.length + 3;
                  const align = b.alignments[ci] ?? 'left';
                  const alignCls =
                    align === 'center' ? 'text-center' : align === 'right' ? 'text-right' : 'text-left';
                  return (
                    <td
                      key={ci}
                      className={cx('px-3 py-2 align-top text-on-surface selectable', alignCls)}
                    >
                      {renderInline(cellText, 0, cellOff, proseCtx)}
                    </td>
                  );
                })}
              </tr>
            ))}
          </tbody>
        </table>
      </ScrollArea>
    );
  }
  if (b.type === 'hr') {
    return <hr className="border-t border-hairline my-gutter-2xs" />;
  }
  if (b.type === 'code') {
    return (
      <CodeBlock
        lang={b.lang}
        code={b.text}
        startOffset={blockOffset}
        codeCtx={codeCtx}
      />
    );
  }
  return (
    <p className="font-body text-body-lg text-on-surface selectable whitespace-pre-wrap [overflow-wrap:anywhere]">
      {renderInline(b.text, 0, blockOffset, proseCtx)}
    </p>
  );
});
