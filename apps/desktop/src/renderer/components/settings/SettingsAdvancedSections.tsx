/**
 * SettingsAdvancedSections — interactive keyboard shortcut editor table
 * (`KeybindingsSection`) and Doctor/Maintenance utilities (`AdvancedSection`).
 */
import { useCallback, useEffect, useMemo, useState } from 'react';
import type { TobiRpcClient } from '../../../rpc/client';
import { useI18n } from '../../i18n';
import { APP_VERSION } from '../../appVersion';
import {
  DEFAULT_KEYBINDINGS,
  buildDefaultKeybindingMap,
  eventToChord,
  extractKeybindingOverrides,
  loadKeybindings,
  mergeKeybindings,
  parseChordParts,
  persistKeybindings,
  type CommandId,
  type KeybindingMap,
} from '../../state/keybindings';
import { Button, Icon, IconButton, ScrollArea, SearchField, cx } from '../ui';

// ---------------------------------------------------------------------------
// Constants
// ---------------------------------------------------------------------------

const MODIFIER_KEYS = new Set(['Control', 'Shift', 'Alt', 'Meta', 'OS', 'AltGraph']);

// ---------------------------------------------------------------------------
// Primary Exports
// ---------------------------------------------------------------------------

/** Interactive shortcut customization table persisted to user config. */
export function KeybindingsSection({ client }: { client: TobiRpcClient }) {
  const { t } = useI18n();
  const [filter, setFilter] = useState('');
  const [bindings, setBindings] = useState<KeybindingMap>(() => loadKeybindings());
  const [recordingId, setRecordingId] = useState<CommandId | null>(null);
  const [kbError, setKbError] = useState<string | null>(null);

  useEffect(() => {
    let alive = true;
    void client
      .call('config.get', { key: 'keybindings', scope: 'user' })
      .then((res) => {
        if (!alive) return;
        const val = res?.value;
        if (val && typeof val === 'object' && !Array.isArray(val)) {
          const merged = mergeKeybindings(val);
          setBindings(merged);
          persistKeybindings(merged);
        }
      })
      .catch(() => {});
    return () => {
      alive = false;
    };
  }, [client]);

  const commitMap = useCallback(
    (next: KeybindingMap) => {
      setBindings(next);
      persistKeybindings(next);
      void client
        .call('config.set', {
          key: 'keybindings',
          value: extractKeybindingOverrides(next),
          scope: 'user',
        })
        .catch(() => {});
    },
    [client],
  );

  useEffect(() => {
    if (!recordingId) {
      delete document.body.dataset.recordingKeybinding;
      return;
    }
    document.body.dataset.recordingKeybinding = '1';

    const onKeyDown = (e: KeyboardEvent) => {
      e.preventDefault();
      e.stopPropagation();

      if (e.key === 'Escape' && !e.ctrlKey && !e.altKey && !e.metaKey) {
        setRecordingId(null);
        setKbError(null);
        return;
      }

      if (
        (e.key === 'Backspace' || e.key === 'Delete') &&
        !e.ctrlKey &&
        !e.altKey &&
        !e.metaKey &&
        !e.shiftKey
      ) {
        commitMap({ ...bindings, [recordingId]: '' });
        setRecordingId(null);
        setKbError(null);
        return;
      }

      const chord = eventToChord(e);
      if (!chord) {
        if (!MODIFIER_KEYS.has(e.key)) {
          setKbError(t('kb.requireModifier'));
        }
        return;
      }

      const conflict = DEFAULT_KEYBINDINGS.find(
        (d) =>
          d.id !== recordingId &&
          (bindings[d.id] ?? '').toLowerCase() === chord.toLowerCase(),
      );
      if (conflict) {
        setKbError(t('kb.conflict', { action: t(conflict.labelKey) }));
        return;
      }

      commitMap({ ...bindings, [recordingId]: chord });
      setRecordingId(null);
      setKbError(null);
    };

    const onBlur = () => {
      setRecordingId(null);
      setKbError(null);
    };

    window.addEventListener('keydown', onKeyDown, true);
    window.addEventListener('blur', onBlur);
    return () => {
      delete document.body.dataset.recordingKeybinding;
      window.removeEventListener('keydown', onKeyDown, true);
      window.removeEventListener('blur', onBlur);
    };
  }, [bindings, commitMap, recordingId, t]);

  const hasCustomized = DEFAULT_KEYBINDINGS.some(
    (d) => (bindings[d.id] ?? '') !== d.defaultChord,
  );

  const visible = DEFAULT_KEYBINDINGS.filter((d) => {
    const q = filter.trim().toLowerCase();
    if (!q) return true;
    const label = t(d.labelKey).toLowerCase();
    const chord = (bindings[d.id] ?? '').toLowerCase();
    return label.includes(q) || d.id.toLowerCase().includes(q) || chord.includes(q);
  });

  return (
    <section className="flex flex-col gap-gutter-xs">
      <div className="flex items-center justify-between gap-gutter-sm">
        <h2 className="font-label text-label-md text-on-surface-variant">{t('kb.title')}</h2>
        {hasCustomized && (
          <Button
            variant="ghost"
            icon="restart_alt"
            onClick={() => {
              commitMap(buildDefaultKeybindingMap());
              setRecordingId(null);
              setKbError(null);
            }}
          >
            {t('kb.resetAll')}
          </Button>
        )}
      </div>

      <div className="flex items-center gap-gutter-sm">
        <div className="flex-1">
          <SearchField
            size="sm"
            label={t('kb.filterPlaceholder')}
            placeholder={t('kb.filterPlaceholder')}
            value={filter}
            onChange={(e) => setFilter(e.target.value)}
          />
        </div>
      </div>

      {kbError && <span className="font-body text-body-sm text-error">{kbError}</span>}

      <ScrollArea
        axis="x"
        stickyHorizontal
        noEndClearance
        className="rounded-xl border border-hairline"
        viewportClassName="rounded-xl"
      >
        <table className="w-full border-collapse">
          <thead>
            <tr className="border-b border-hairline bg-surface-container-low">
              <th className="px-gutter-sm py-gutter-xs text-left font-label text-label-sm text-on-surface-variant">
                {t('kb.colAction')}
              </th>
              <th className="px-gutter-sm py-gutter-xs text-left font-label text-label-sm text-on-surface-variant">
                {t('kb.colCommand')}
              </th>
              <th className="px-gutter-sm py-gutter-xs text-left font-label text-label-sm text-on-surface-variant">
                {t('kb.colShortcut')}
              </th>
            </tr>
          </thead>
          <tbody className="divide-y divide-hairline">
            {visible.map((def) => {
              const chord = bindings[def.id] ?? '';
              const parts = parseChordParts(chord);
              const isRecording = recordingId === def.id;
              const isCustom = chord !== def.defaultChord;
              return (
                <tr key={def.id} className="hover:bg-surface-container/50">
                  <td className="px-gutter-sm py-gutter-xs font-body text-body-sm text-on-surface">
                    {t(def.labelKey)}
                  </td>
                  <td className="px-gutter-sm py-gutter-xs font-code text-code-sm text-on-surface-variant">
                    {def.id}
                  </td>
                  <td className="px-gutter-sm py-gutter-xs">
                    <div className="flex items-center gap-1">
                      <button
                        type="button"
                        title={t('kb.clickToEdit')}
                        onClick={() => {
                          setKbError(null);
                          setRecordingId((cur) => (cur === def.id ? null : def.id));
                        }}
                        className={cx(
                          'inline-flex min-h-[28px] items-center gap-gutter-2xs rounded-md border px-2 py-0 transition-colors',
                          isRecording
                            ? 'border-primary bg-primary/10 text-primary'
                            : 'border-transparent hover:border-hairline hover:bg-surface-container',
                        )}
                      >
                        {isRecording ? (
                          <span className="font-label text-label-sm">{t('kb.pressKeys')}</span>
                        ) : parts.length === 0 ? (
                          <span className="font-body text-body-sm text-on-surface-variant">
                            {t('kb.unbound')}
                          </span>
                        ) : (
                          parts.map((k, i) => (
                            <span
                              key={`${def.id}-${i}`}
                              className="inline-flex items-center gap-gutter-2xs"
                            >
                              {i > 0 && <span className="text-on-surface-variant">+</span>}
                              <kbd className="rounded-sm border border-hairline bg-surface-container-low px-gutter-2xs font-code text-code-sm text-on-surface">
                                {k}
                              </kbd>
                            </span>
                          ))
                        )}
                      </button>

                      {isCustom && !isRecording && (
                        <IconButton
                          icon="restart_alt"
                          label={t('kb.resetOne')}
                          size={15}
                          onClick={() => {
                            setKbError(null);
                            commitMap({ ...bindings, [def.id]: def.defaultChord });
                          }}
                          className="h-7 w-7"
                        />
                      )}
                    </div>
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </ScrollArea>
      <span className="font-body text-body-sm text-on-surface-variant">{t('kb.hint')}</span>
    </section>
  );
}

/** Doctor environment check, diagnostics export, and local settings reset. */
export function AdvancedSection({
  doctor,
  busy,
  onRunDoctor,
  onExportDiagnostics,
  onResetSettings,
}: {
  doctor: Record<string, unknown> | null;
  busy: boolean;
  onRunDoctor: () => void;
  onExportDiagnostics: () => void;
  onResetSettings: () => void;
}) {
  const checks = useMemo(() => {
    if (!doctor) return [];
    const raw = (doctor.checks ?? doctor.results) as unknown;
    if (Array.isArray(raw)) return raw as { name?: string; ok?: boolean; detail?: string }[];
    return Object.entries(doctor).map(([name, v]) => ({
      name,
      ok: name !== 'error',
      detail: typeof v === 'string' ? v : JSON.stringify(v),
    }));
  }, [doctor]);

  return (
    <>
      <section className="flex flex-col gap-gutter-xs">
        <h2 className="font-label text-label-md text-on-surface-variant">Doctor Check</h2>
        <div className="flex flex-col gap-gutter-sm rounded-xl border border-hairline bg-surface-container-lowest p-gutter-md">
          <div className="flex items-center justify-between gap-gutter-md">
            <span className="font-body text-body-md text-on-surface">
              System Health &amp; Environment Check
            </span>
            <Button variant="secondary" onClick={onRunDoctor} loading={busy}>
              Run Doctor Check
            </Button>
          </div>
          {doctor && checks.length === 0 && (
            <ScrollArea
              axis="x"
              variant="compact"
              noEndClearance
              className="rounded bg-surface-container-low"
              viewportClassName="p-gutter-sm"
            >
              <pre className="font-code text-code-sm text-on-surface">
                {JSON.stringify(doctor, null, 2)}
              </pre>
            </ScrollArea>
          )}
          {checks.length > 0 && (
            <ul className="flex flex-col gap-gutter-xs">
              {checks.map((c, i) => (
                <li key={i} className="flex items-start gap-rel-related">
                  <span className="inline-flex h-5 shrink-0 items-center">
                    <Icon
                      name={c.ok === false ? 'error' : 'check'}
                      size={15}
                      className={c.ok === false ? 'text-diff-del' : 'text-diff-add'}
                    />
                  </span>
                  <span className="font-body text-body-sm text-on-surface">
                    {c.name}
                    {c.detail ? ` — ${c.detail}` : ''}
                  </span>
                </li>
              ))}
            </ul>
          )}
        </div>
      </section>

      <section className="flex flex-col gap-gutter-xs">
        <h2 className="font-label text-label-md text-on-surface-variant">
          Maintenance &amp; About
        </h2>
        <div className="divide-y divide-hairline border-t border-hairline">
          <div className="flex items-center justify-between gap-gutter-md py-gutter-sm">
            <div className="flex flex-col gap-gutter-2xs">
              <span className="font-body text-body-md text-on-surface">Diagnostics bundle</span>
              <span className="font-body text-body-sm text-on-surface-variant">
                Exports sanitized settings and doctor report as JSON
              </span>
            </div>
            <Button variant="secondary" onClick={onExportDiagnostics}>
              Export diagnostics (.json)
            </Button>
          </div>
          <div className="flex items-center justify-between gap-gutter-md py-gutter-sm">
            <div className="flex flex-col gap-gutter-2xs">
              <span className="font-body text-body-md text-on-surface">Reset configuration</span>
              <span className="font-body text-body-sm text-on-surface-variant">
                Restore local desktop settings to factory defaults
              </span>
            </div>
            <Button variant="danger" onClick={onResetSettings}>
              Reset settings
            </Button>
          </div>
        </div>
        <span className="font-code text-code-sm text-on-surface-variant">
          Tobi Desktop v{APP_VERSION} · Protocol v1
        </span>
      </section>
    </>
  );
}
