/**
 * ModelCapabilitiesCard — Types, Capabilities, and Input Modalities editor
 * section inside `ModelEditModal`.
 */
import type { Dispatch, SetStateAction } from 'react';
import type { CapabilitiesSource, ModelCapabilitiesSpec } from '../../../rpc/protocol';
import { useI18n } from '../../i18n';
import { ToggleChip } from '../ModelEditFields';
import type { ModelProfileOverride } from '../modelProfileStore';
import { ActionSpinIcon, Button, cx } from '../ui';
import { formatCapsSource } from './modelEditUtils';

/** Editor card for model types (`text`/`embedding`/`rerank`), capabilities, and modalities. */
export function ModelCapabilitiesCard({
  draft,
  setDraft,
  usingCustomCaps,
  effectiveSyncedCaps,
  effectiveSyncedCapsSource,
  syncingPrice,
  onMarkCustom,
  onUseSyncedCaps,
  onSync,
}: {
  draft: ModelProfileOverride;
  setDraft: Dispatch<SetStateAction<ModelProfileOverride>>;
  usingCustomCaps: boolean;
  effectiveSyncedCaps: ModelCapabilitiesSpec | null;
  effectiveSyncedCapsSource: CapabilitiesSource | null;
  syncingPrice: boolean;
  onMarkCustom: () => void;
  onUseSyncedCaps: () => void;
  onSync: () => void;
}) {
  const { t } = useI18n();

  const toggleType = (key: keyof ModelProfileOverride['types']) => {
    onMarkCustom();
    setDraft((p) => ({ ...p, customCapabilities: true, types: { ...p.types, [key]: !p.types[key] } }));
  };

  const toggleCap = (key: keyof ModelProfileOverride['capabilities']) => {
    onMarkCustom();
    setDraft((p) => ({
      ...p,
      customCapabilities: true,
      capabilities: { ...p.capabilities, [key]: !p.capabilities[key] },
    }));
  };

  const toggleModality = (key: keyof ModelProfileOverride['modalities']) => {
    onMarkCustom();
    setDraft((p) => ({
      ...p,
      customCapabilities: true,
      modalities: { ...p.modalities, [key]: !p.modalities[key] },
    }));
  };

  return (
    <section className="flex flex-col gap-3 rounded-xl border border-hairline bg-surface-container-low/50 p-2">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <span className="font-label text-label-md text-on-surface">
            {t('modelEdit.capabilitiesSection')}
          </span>
          <span
            className={cx(
              'rounded-full px-2 py-0 font-label text-label-sm',
              usingCustomCaps
                ? 'bg-primary/15 text-primary'
                : effectiveSyncedCaps
                  ? 'bg-diff-add-bg text-diff-add'
                  : 'bg-surface-container text-on-surface-variant',
            )}
          >
            {usingCustomCaps
              ? t('modelEdit.capsSourceCustom')
              : effectiveSyncedCaps
                ? t('modelEdit.sourceSynced', {
                    source: formatCapsSource(effectiveSyncedCapsSource, t),
                  })
                : t('modelEdit.capsSourceAuto')}
          </span>
        </div>
        <div className="flex items-center gap-1">
          {usingCustomCaps && effectiveSyncedCaps && (
            <Button variant="secondary" size="sm" onClick={onUseSyncedCaps}>
              {t('modelEdit.useSyncedCaps')}
            </Button>
          )}
          <button
            type="button"
            disabled={syncingPrice}
            onClick={onSync}
            className="inline-flex h-7 shrink-0 items-center gap-1 whitespace-nowrap rounded-md border border-hairline bg-surface-container-lowest px-2 font-label text-label-sm text-on-surface transition-colors hover:bg-surface-container disabled:opacity-50"
          >
            <ActionSpinIcon name="sync" size={14} spinning={syncingPrice} />
            <span>{t('modelEdit.syncCaps')}</span>
          </button>
        </div>
      </div>

      <div className="flex flex-col gap-1">
        <span className="font-label text-label-sm text-on-surface-variant">
          {t('modelEdit.modelType')}
        </span>
        <div className="flex flex-wrap gap-1">
          <ToggleChip
            icon="text_fields"
            label={t('modelEdit.typeText')}
            active={draft.types.text}
            onClick={() => toggleType('text')}
          />
          <ToggleChip
            icon="view_in_ar"
            label={t('modelEdit.typeEmbedding')}
            active={draft.types.embedding}
            onClick={() => toggleType('embedding')}
          />
          <ToggleChip
            icon="swap_vert"
            label={t('modelEdit.typeRerank')}
            active={draft.types.rerank}
            onClick={() => toggleType('rerank')}
          />
        </div>
      </div>

      <div className="flex flex-col gap-1">
        <span className="font-label text-label-sm text-on-surface-variant">
          {t('modelEdit.capabilities')}
        </span>
        <div className="flex flex-wrap gap-1">
          <ToggleChip
            icon="lightbulb"
            label={t('modelEdit.capReasoning')}
            active={draft.capabilities.reasoning}
            onClick={() => toggleCap('reasoning')}
          />
          <ToggleChip
            icon="build"
            label={t('modelEdit.capTools')}
            active={draft.capabilities.tools}
            onClick={() => toggleCap('tools')}
          />
        </div>
      </div>

      <div className="flex flex-col gap-1">
        <span className="font-label text-label-sm text-on-surface-variant">
          {t('modelEdit.inputModalities')}
        </span>
        <div className="flex flex-wrap gap-1">
          <ToggleChip
            icon="visibility"
            label={t('modelEdit.modVision')}
            active={draft.modalities.vision}
            onClick={() => toggleModality('vision')}
          />
          <ToggleChip
            icon="hearing"
            label={t('modelEdit.modAudio')}
            active={draft.modalities.audio}
            onClick={() => toggleModality('audio')}
          />
          <ToggleChip
            icon="videocam"
            label={t('modelEdit.modVideo')}
            active={draft.modalities.video}
            onClick={() => toggleModality('video')}
          />
        </div>
      </div>

      <p className="font-body text-body-sm leading-relaxed text-on-surface-variant">
        {t('modelEdit.capabilityHint')}
      </p>
    </section>
  );
}
