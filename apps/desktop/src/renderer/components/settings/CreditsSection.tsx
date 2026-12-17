/**
 * CreditsSection — dedicated Settings page rendering the repository's
 * canonical `CREDITS.md` along with quick tabs for `NOTICE` and `LICENSE`.
 */
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { CREDITS_MD, LICENSE_TXT, NOTICE_TXT } from 'virtual:tobi-credits';
import { useI18n } from '../../i18n';
import { Markdown } from '../stream/MarkdownView';
import { LocalLinkContext } from '../stream/markdownPrimitives';
import { Button, Icon, ScrollArea, Segmented } from '../ui';

// ---------------------------------------------------------------------------
// Types
// ---------------------------------------------------------------------------

type LegalDocTab = 'credits' | 'notice' | 'license';

// ---------------------------------------------------------------------------
// Primary Export
// ---------------------------------------------------------------------------

/** Settings view section displaying CREDITS.md, NOTICE, and LICENSE. */
export function CreditsSection() {
  const { t } = useI18n();
  const [docTab, setDocTab] = useState<LegalDocTab>('credits');
  const [copied, setCopied] = useState(false);
  const copyTimerRef = useRef<number | null>(null);

  useEffect(() => {
    return () => {
      if (copyTimerRef.current !== null) {
        window.clearTimeout(copyTimerRef.current);
      }
    };
  }, []);

  const creditsBody = useMemo(
    () => CREDITS_MD.replace(/^\uFEFF?#\s+[^\r\n]+\r?\n+/, ''),
    [],
  );

  const rawText = useMemo(() => {
    if (docTab === 'notice') return NOTICE_TXT;
    if (docTab === 'license') return LICENSE_TXT;
    return CREDITS_MD;
  }, [docTab]);

  const handleLocalLink = useCallback((href: string) => {
    const clean = href.trim().replace(/^\.?\//, '').toUpperCase();
    if (clean === 'NOTICE') setDocTab('notice');
    else if (clean === 'LICENSE') setDocTab('license');
    else if (clean === 'CREDITS.MD') setDocTab('credits');
  }, []);

  const handleCopy = useCallback(() => {
    if (!rawText) return;
    void navigator.clipboard?.writeText(rawText);
    setCopied(true);
    if (copyTimerRef.current !== null) {
      window.clearTimeout(copyTimerRef.current);
    }
    copyTimerRef.current = window.setTimeout(() => {
      setCopied(false);
      copyTimerRef.current = null;
    }, 1500);
  }, [rawText]);

  return (
    <div className="flex flex-col gap-gutter-md">
      <div className="flex flex-wrap items-center justify-between gap-gutter-xs">
        <Segmented<LegalDocTab>
          label={t('settings.cat.credits')}
          value={docTab}
          onChange={setDocTab}
          options={[
            { value: 'credits', label: t('settings.credits.tabCredits') },
            { value: 'notice', label: t('settings.credits.tabNotice') },
            { value: 'license', label: t('settings.credits.tabLicense') },
          ]}
        />

        <Button
          variant="ghost"
          size="sm"
          onClick={handleCopy}
          aria-label={copied ? t('settings.credits.copied') : t('settings.credits.copy')}
        >
          <Icon name={copied ? 'check' : 'content_copy'} size={14} />
          <span>{copied ? t('settings.credits.copied') : t('settings.credits.copy')}</span>
        </Button>
      </div>

      <div className="rounded-lg border border-hairline bg-surface-container-lowest p-inset-lg selectable">
        {docTab === 'credits' ? (
          <LocalLinkContext.Provider value={handleLocalLink}>
            <Markdown text={creditsBody} />
          </LocalLinkContext.Provider>
        ) : (
          <ScrollArea axis="x" variant="compact" noEndClearance>
            <pre className="whitespace-pre-wrap font-code text-code-sm leading-relaxed text-on-surface selectable">
              {docTab === 'notice' ? NOTICE_TXT : LICENSE_TXT}
            </pre>
          </ScrollArea>
        )}
      </div>
    </div>
  );
}
