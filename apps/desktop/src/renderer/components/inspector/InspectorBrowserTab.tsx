/**
 * InspectorBrowserTab — localhost dev-server iframe preview with external
 * browser handoff for remote URLs.
 */
import { memo } from 'react';
import { useI18n } from '../../i18n';
import { Button, Icon, IconButton, cx } from '../ui';

function isLocalhostHttp(url: string): boolean {
  return /^https?:\/\/(localhost|127\.0\.0\.1)(:\d+)?(\/|$)/i.test(url.trim());
}

/**
 * Returns the iframe `sandbox` attribute for a localhost preview URL.
 * Never grants `allow-same-origin` when the target URL shares the renderer's
 * origin (e.g. Vite dev server on `http://localhost:5173`), preventing a
 * same-origin `allow-scripts allow-same-origin` sandbox escape to `window.parent.tobi`.
 */
export function resolvePreviewSandbox(
  url: string,
  hostOrigin: string = typeof window !== 'undefined' ? window.location.origin : '',
): string {
  try {
    const targetOrigin = new URL(url.trim()).origin;
    if (hostOrigin && hostOrigin !== 'null' && targetOrigin === hostOrigin) {
      return 'allow-scripts allow-forms';
    }
    return 'allow-scripts allow-forms allow-same-origin';
  } catch {
    return 'allow-scripts allow-forms';
  }
}

export interface InspectorBrowserTabProps {
  browserDraft: string;
  browserUrl: string;
  browserNonce: number;
  resizing: boolean;
  onChangeDraft: (next: string) => void;
  onNavigate: () => void;
}

/** Render the localhost preview iframe or external browser handoff view. */
export const InspectorBrowserTab = memo(function InspectorBrowserTab({
  browserDraft,
  browserUrl,
  browserNonce,
  resizing,
  onChangeDraft,
  onNavigate,
}: InspectorBrowserTabProps) {
  const { t } = useI18n();

  return (
    <div
      role="tabpanel"
      aria-label="Browser"
      className="flex min-h-0 flex-1 flex-col bg-surface-container-lowest"
    >
      <form
        onSubmit={(e) => {
          e.preventDefault();
          onNavigate();
        }}
        className="flex items-center gap-1 border-b border-hairline bg-surface-container-low px-2 py-2"
      >
        <input
          type="url"
          value={browserDraft}
          onChange={(e) => onChangeDraft(e.target.value)}
          placeholder="http://localhost:5173"
          aria-label="Preview URL"
          className="min-w-0 flex-1 rounded-md border border-hairline bg-surface-container-lowest px-2 py-1 font-code text-code-sm text-on-surface focus:border-primary focus:outline-none"
        />
        <IconButton icon="arrow_forward" label="Navigate" type="submit" />
        <IconButton
          icon="open_in_new"
          label={t('workbench.openInBrowser')}
          onClick={() => void window.tobi?.openExternal?.(browserUrl)}
        />
      </form>

      {isLocalhostHttp(browserUrl) ? (
        <iframe
          key={`${browserUrl}-${browserNonce}`}
          src={browserUrl}
          title="Localhost preview"
          sandbox={resolvePreviewSandbox(browserUrl)}
          className={cx('min-h-0 flex-1 w-full border-0 bg-white', resizing && 'pointer-events-none')}
        />
      ) : (
        <div className="flex flex-1 flex-col items-center justify-center gap-gutter-sm p-gutter-xl text-center">
          <Icon name="open_in_new" size={24} className="text-on-surface-variant" />
          <div className="flex max-w-xs flex-col gap-1">
            <span className="font-title text-title-sm text-on-surface">
              {t('workbench.remotePreviewTitle')}
            </span>
            <span className="font-body text-body-sm text-on-surface-variant">
              {t('workbench.remotePreviewDesc')}
            </span>
          </div>
          <Button
            variant="primary"
            size="sm"
            icon="open_in_new"
            onClick={() => void window.tobi?.openExternal?.(browserUrl)}
          >
            {t('workbench.openInBrowser')}
          </Button>
        </div>
      )}
    </div>
  );
});
