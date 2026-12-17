/**
 * ProviderDocsModal — preview modal showing a provider's documentation URL and
 * discovered model IDs with their wire format.
 */
import { useI18n } from '../../i18n';
import { Button, Icon, Modal, ScrollArea } from '../ui';
import type { ModelGroup, ProviderEntry } from './providerHelpers';

/** Modal displaying provider documentation link and model catalog summary. */
export function ProviderDocsModal({
  active,
  open,
  onClose,
  families,
}: {
  active: ProviderEntry;
  open: boolean;
  onClose: () => void;
  families: ModelGroup[];
}) {
  const { t } = useI18n();

  return (
    <Modal
      open={open}
      onClose={onClose}
      title={t('onboarding.docs.title')}
      subtitle={active.label}
      icon="description"
      width="max-w-md"
      variant="preview"
    >
      <div className="flex flex-col gap-gutter-2xs">
        <span className="font-label text-label-sm text-on-surface-variant">
          {t('onboarding.docs.url')}
        </span>
        {active.docsUrl ? (
          <div className="flex items-center gap-gutter-xs">
            <span className="min-w-0 flex-1 truncate rounded border border-hairline bg-surface-container-low px-gutter-sm py-gutter-2xs font-code text-code-sm text-on-surface">
              {active.docsUrl}
            </span>
            <Button
              variant="secondary"
              icon="open_in_new"
              onClick={() => {
                void window.tobi?.openExternal?.(active.docsUrl);
              }}
            >
              {t('onboarding.docs.open')}
            </Button>
          </div>
        ) : (
          <span className="font-body text-body-sm text-on-surface-variant">
            {t('onboarding.docs.missing')}
          </span>
        )}
        <span className="font-body text-body-sm text-on-surface-variant">
          {t('onboarding.docs.source')}
        </span>
      </div>

      {families.length > 0 && (
        <ScrollArea axis="y" variant="menu" viewportClassName="max-h-60">
          <ul className="flex flex-col gap-gutter-2xs">
            {families
              .flatMap((g) => g.models)
              .map((m) => (
                <li key={m.name} className="flex items-center gap-gutter-xs">
                  <Icon name={m.icon} size={16} className="shrink-0 text-on-surface-variant" />
                  <span className="truncate font-body text-body-sm text-on-surface">{m.name}</span>
                  <span className="ml-auto shrink-0 font-code text-code-sm text-on-surface-variant">
                    {active.wire}
                  </span>
                </li>
              ))}
          </ul>
        </ScrollArea>
      )}
    </Modal>
  );
}
