/**
 * declarativeUiMarkdown — safe, zero-HTML markdown renderer for `PluginUiTree`
 * `markdown` primitive nodes (headings, bullet lists, fenced code blocks,
 * inline code, bold, and external `https://` links).
 */
import { useMemo, type ReactNode } from 'react';
import { cx } from '../ui';
import { CodeBlockPrimitive } from './declarativeUiPrimitives';

// ---------------------------------------------------------------------------
// Pure Helpers
// ---------------------------------------------------------------------------

/** Render inline markdown spans (code, bold, and `https://` links) safely. */
export function renderInlineMd(text: string): ReactNode[] {
  const out: ReactNode[] = [];
  const re = /(`[^`\n]+`)|(\*\*[^*\n]+\*\*)|(\[[^\]]+\]\(https:\/\/[^)\s]+\))/g;
  let last = 0;
  let m: RegExpExecArray | null;
  let key = 0;
  while ((m = re.exec(text)) !== null) {
    if (m.index > last) out.push(text.slice(last, m.index));
    if (m[1]) {
      out.push(
        <code
          key={key++}
          className="rounded-sm border border-hairline/70 bg-surface-container-low px-1 font-code text-[0.9em]"
        >
          {m[1].slice(1, -1)}
        </code>,
      );
    } else if (m[2]) {
      out.push(
        <strong key={key++} className="font-semibold">
          {m[2].slice(2, -2)}
        </strong>,
      );
    } else if (m[3]) {
      const lm = /^\[([^\]]+)\]\((https:\/\/[^)\s]+)\)$/.exec(m[3]);
      if (lm) {
        const [, label, url] = lm;
        out.push(
          <a
            key={key++}
            href={url}
            onClick={(e) => {
              e.preventDefault();
              void window.tobi?.openExternal?.(url);
            }}
            className="underline decoration-outline-variant underline-offset-2 hover:text-primary"
          >
            {label}
          </a>,
        );
      }
    }
    last = m.index + m[0].length;
  }
  if (last < text.length) out.push(text.slice(last));
  return out;
}

// ---------------------------------------------------------------------------
// Primary Export
// ---------------------------------------------------------------------------

/** Safe subset markdown renderer without raw HTML injection. */
export function SafeMarkdown({ text }: { text: string }) {
  const lines = useMemo(() => text.replace(/\r\n/g, '\n').split('\n'), [text]);
  const elements: ReactNode[] = [];
  let codeLines: string[] | null = null;
  let codeLang: string | undefined;

  for (let i = 0; i < lines.length; i++) {
    const line = lines[i];
    const trimmed = line.trimStart();
    if (codeLines !== null) {
      if (/^```/.test(trimmed)) {
        elements.push(
          <CodeBlockPrimitive key={`cb-${i}`} code={codeLines.join('\n')} lang={codeLang} />,
        );
        codeLines = null;
        codeLang = undefined;
      } else {
        codeLines.push(line);
      }
      continue;
    }
    const open = /^```(.*)$/.exec(trimmed);
    if (open) {
      codeLines = [];
      codeLang = open[1].trim() || undefined;
      continue;
    }
    const heading = /^(#{1,3})\s+(.*)$/.exec(trimmed);
    if (heading) {
      const lvl = heading[1].length;
      elements.push(
        <div
          key={i}
          className={cx(
            'selectable',
            lvl === 1
              ? 'font-headline text-headline-md text-on-surface'
              : lvl === 2
                ? 'font-title text-title-md text-on-surface'
                : 'font-title text-title-sm text-on-surface',
          )}
        >
          {renderInlineMd(heading[2])}
        </div>,
      );
      continue;
    }
    if (/^[-*]\s+/.test(trimmed)) {
      elements.push(
        <div
          key={i}
          className="selectable flex items-start gap-2 pl-2 font-body text-body-sm text-on-surface"
        >
          <span className="text-on-surface-variant">•</span>
          <span>{renderInlineMd(trimmed.replace(/^[-*]\s+/, ''))}</span>
        </div>,
      );
      continue;
    }
    if (!trimmed) {
      elements.push(<div key={i} className="h-1" />);
      continue;
    }
    elements.push(
      <p
        key={i}
        className="selectable whitespace-pre-wrap font-body text-body-sm text-on-surface"
      >
        {renderInlineMd(line)}
      </p>,
    );
  }
  if (codeLines !== null) {
    elements.push(
      <CodeBlockPrimitive key="cb-tail" code={codeLines.join('\n')} lang={codeLang} />,
    );
  }
  return <div className="flex flex-col gap-1">{elements}</div>;
}
