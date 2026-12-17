/**
 * ErrorBoundary — prevents a single uncaught render exception from blanking
 * the entire Electron viewport into a white screen, and offers sanitized
 * crash report export / copy alongside window reload or soft recovery.
 */
import { Component, useState, type ErrorInfo, type ReactNode } from 'react';
import { APP_CHANNEL, APP_VERSION } from '../appVersion';
import { useI18n } from '../i18n';
import { Button, Icon, ScrollArea, WindowControls, getHostPlatform } from './ui';

const ISSUE_URL = 'https://github.com/Tobi-hq/tobi/issues/new';

interface Props {
  children: ReactNode;
}

interface State {
  error: Error | null;
  componentStack: string;
  timestamp: string;
}

export interface CrashReportPayload {
  app: string;
  version: string;
  channel: string;
  platform: string;
  userAgent: string;
  timestamp: string;
  viewport: { width: number; height: number } | null;
  error: {
    name: string;
    message: string;
    stack: string;
  };
  componentStack: string;
}

/** Redact common API tokens, bearer headers, and query credentials from crash output. */
export function sanitizeCrashText(raw: string): string {
  if (!raw) return '';
  return raw
    .replace(/(Bearer\s+)[A-Za-z0-9._~+/=-]+/gi, '$1[REDACTED]')
    .replace(/\b(sk-[A-Za-z0-9_-]{8,}|oc_[A-Za-z0-9_-]{8,}|gh[pousr]_[A-Za-z0-9]{12,}|AIza[A-Za-z0-9_-]{12,}|xox[baprs]-[A-Za-z0-9-]{8,})\b/g, '[REDACTED]')
    .replace(/([?&](?:key|token|api_key|secret)=)[^&\s]+/gi, '$1[REDACTED]');
}

/** Build a sanitized JSON payload and Markdown summary for an uncaught UI crash. */
export function buildCrashReport(
  error: Error,
  componentStack: string,
  timestamp: string,
): { payload: CrashReportPayload; markdown: string } {
  const platform = getHostPlatform();
  const userAgent =
    typeof navigator !== 'undefined' && navigator.userAgent ? navigator.userAgent : 'unknown';
  const viewport =
    typeof window !== 'undefined'
      ? { width: window.innerWidth, height: window.innerHeight }
      : null;

  const errName = sanitizeCrashText(error.name || 'Error');
  const errMessage = sanitizeCrashText(error.message || String(error));
  const errStack = sanitizeCrashText(error.stack || '');
  const cleanComponentStack = sanitizeCrashText(componentStack.trim());

  const payload: CrashReportPayload = {
    app: 'Tobi Desktop',
    version: APP_VERSION,
    channel: APP_CHANNEL,
    platform,
    userAgent,
    timestamp,
    viewport,
    error: {
      name: errName,
      message: errMessage,
      stack: errStack,
    },
    componentStack: cleanComponentStack,
  };

  const markdownLines = [
    '### Tobi Desktop Crash Report',
    '',
    `- **Version**: \`v${APP_VERSION}\` (${APP_CHANNEL})`,
    `- **Platform**: \`${platform}\``,
    `- **Timestamp**: \`${timestamp}\``,
    viewport ? `- **Viewport**: \`${viewport.width}x${viewport.height}\`` : '',
    `- **Error**: \`${errName}: ${errMessage}\``,
    '',
    '#### Stack Trace',
    '```text',
    errStack || `${errName}: ${errMessage}`,
    '```',
    cleanComponentStack
      ? `\n#### React Component Stack\n\`\`\`text\n${cleanComponentStack}\n\`\`\``
      : '',
  ].filter(Boolean);

  return { payload, markdown: markdownLines.join('\n') };
}

function ErrorBoundaryFallback({
  error,
  componentStack,
  timestamp,
  onRecover,
}: {
  error: Error;
  componentStack: string;
  timestamp: string;
  onRecover: () => void;
}) {
  const { t } = useI18n();
  const [copied, setCopied] = useState(false);
  const [exported, setExported] = useState(false);

  const { payload, markdown } = buildCrashReport(error, componentStack, timestamp);

  const handleExport = () => {
    try {
      const jsonText = `${JSON.stringify(payload, null, 2)}\n`;
      const blob = new Blob([jsonText], { type: 'application/json' });
      const url = URL.createObjectURL(blob);
      const stamp = timestamp.replace(/[:.]/g, '-').replace('T', '_').slice(0, 19);
      const link = document.createElement('a');
      link.href = url;
      link.download = `tobi-crash-${stamp}.json`;
      document.body.appendChild(link);
      link.click();
      link.remove();
      URL.revokeObjectURL(url);
      setExported(true);
      window.setTimeout(() => setExported(false), 2500);
    } catch {
      /* ignore Blob download error in constrained contexts */
    }
  };

  const handleCopy = () => {
    void navigator.clipboard
      ?.writeText(markdown)
      .then(() => {
        setCopied(true);
        window.setTimeout(() => setCopied(false), 2000);
      })
      .catch(() => undefined);
  };

  const handleOpenIssue = () => {
    if (window.tobi?.openExternal) {
      void window.tobi.openExternal(ISSUE_URL);
      return;
    }
    window.open(ISSUE_URL, '_blank', 'noopener,noreferrer');
  };

  return (
    <div className="flex h-full flex-col bg-surface-container-lowest">
      <header className="app-drag flex h-12 shrink-0 items-center justify-end border-b border-hairline px-inset-sm">
        <WindowControls showNotifications={false} />
      </header>
      <ScrollArea
        axis="y"
        noEndClearance
        className="flex min-h-0 flex-1 flex-col"
        viewportClassName="flex flex-1 flex-col items-center justify-center gap-rel-group px-inset-xl py-inset-lg text-center"
      >
        <div className="flex h-12 w-12 shrink-0 items-center justify-center rounded-lg border border-hairline bg-error-container/40 text-error">
          <Icon name="error" size={22} />
        </div>

        <div className="flex max-w-lg flex-col gap-rel-tight">
          <h2 className="font-headline text-headline-md text-on-surface">
            {t('errorBoundary.title')}
          </h2>
          <p className="font-body text-body-sm text-on-surface-variant">
            {t('errorBoundary.subtitle')}
          </p>
          <p className="mt-rel-tight font-code text-code-sm text-error selectable">
            {payload.error.message}
          </p>
          <span className="font-label text-label-sm text-on-surface-variant">
            Tobi Desktop v{payload.version} ({payload.channel}) · {payload.platform}
          </span>
        </div>

        <div className="flex flex-wrap items-center justify-center gap-rel-related">
          <Button variant="secondary" size="md" onClick={handleExport}>
            <Icon name={exported ? 'check' : 'download'} size={15} />
            <span>{exported ? t('errorBoundary.exported') : t('errorBoundary.exportReport')}</span>
          </Button>
          <Button variant="secondary" size="md" onClick={handleCopy}>
            <Icon name={copied ? 'check' : 'content_copy'} size={15} />
            <span>{copied ? t('errorBoundary.copied') : t('errorBoundary.copyReport')}</span>
          </Button>
          <Button variant="primary" size="md" onClick={() => window.location.reload()}>
            <Icon name="refresh" size={15} />
            <span>{t('errorBoundary.reload')}</span>
          </Button>
        </div>

        <div className="flex flex-wrap items-center justify-center gap-rel-related">
          <Button variant="ghost" size="sm" onClick={onRecover}>
            {t('errorBoundary.tryRecover')}
          </Button>
          <Button variant="ghost" size="sm" onClick={handleOpenIssue}>
            <Icon name="open_in_new" size={14} />
            <span>{t('errorBoundary.reportIssue')}</span>
          </Button>
        </div>

        <details className="w-full max-w-2xl rounded-lg border border-hairline bg-surface-container-low text-left">
          <summary className="cursor-pointer select-none px-inset-sm py-inset-xs font-label text-label-sm text-on-surface-variant">
            {t('errorBoundary.detailsSummary')}
          </summary>
          <ScrollArea
            axis="both"
            variant="compact"
            noEndClearance
            className="border-t border-hairline"
            viewportClassName="max-h-56 p-inset-sm"
          >
            <pre className="font-code text-code-xs text-on-surface-variant whitespace-pre-wrap break-words selectable">
              {[payload.error.stack, payload.componentStack].filter(Boolean).join('\n\n') ||
                payload.error.message}
            </pre>
          </ScrollArea>
        </details>
      </ScrollArea>
    </div>
  );
}

/** Top-level React error boundary preventing uncaught render failures from blanking the viewport. */
export class ErrorBoundary extends Component<Props, State> {
  state: State = { error: null, componentStack: '', timestamp: '' };

  static getDerivedStateFromError(error: Error): Partial<State> {
    return { error, timestamp: new Date().toISOString() };
  }

  componentDidCatch(error: Error, info: ErrorInfo): void {
    console.error('[tobi-desktop] uncaught render error:', error, info.componentStack);
    this.setState({ componentStack: info.componentStack ?? '' });
  }

  render() {
    if (!this.state.error) return this.props.children;
    return (
      <ErrorBoundaryFallback
        error={this.state.error}
        componentStack={this.state.componentStack}
        timestamp={this.state.timestamp || new Date().toISOString()}
        onRecover={() => this.setState({ error: null, componentStack: '', timestamp: '' })}
      />
    );
  }
}
