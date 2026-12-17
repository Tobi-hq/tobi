/**
 * AutomationSupportModals — shared diff box (`UnifiedDiffBox`), row overflow
 * menu (`AutomationRowMenu`), workspace filter (`ProjectFilter`), and repo
 * SHA-256 trust pinning modal (`TrustReviewModal`).
 */
import { useEffect, useMemo, useState, type CSSProperties } from 'react';
import type { TobiRpcClient } from '../../../rpc/client';
import type { AutomationRecord } from '../../../rpc/protocol';
import { useI18n } from '../../i18n';
import { Button, Checkbox, Icon, IconButton, Modal, ScrollArea, cx, useDismiss } from '../ui';
import { formatTrustDiff, recordDef, sandboxPolicyLabel, workspaceDisplayName } from './automationsHelpers';

// ---------------------------------------------------------------------------
// Subcomponents & Modals
// ---------------------------------------------------------------------------

/** Renders unified diff lines with semantic add/del/hunk coloring. */
export function UnifiedDiffBox({ diff }: { diff: string }) {
  const lines = useMemo(() => diff.replace(/\r\n/g, '\n').split('\n'), [diff]);
  return (
    <ScrollArea
      axis="both"
      variant="compact"
      noEndClearance
      className="rounded-lg border border-hairline bg-surface-container-lowest"
      viewportClassName="max-h-96 font-code text-code-sm"
    >
      {lines.map((line, i) => {
        const cls = line.startsWith('@@')
          ? 'bg-surface-container-low text-on-surface-variant border-y border-hairline/60'
          : line.startsWith('+') && !line.startsWith('+++')
            ? 'bg-diff-add-bg text-diff-add'
            : line.startsWith('-') && !line.startsWith('---')
              ? 'bg-diff-del-bg text-diff-del'
              : 'text-on-surface';
        return (
          <div key={i} className={cx('px-inset-sm py-0 leading-5 whitespace-pre-wrap break-all selectable', cls)}>
            {line || ' '}
          </div>
        );
      })}
    </ScrollArea>
  );
}

// ---------------------------------------------------------------------------
export function AutomationRowMenu({
  open,
  label,
  canEdit,
  onToggle,
  onClose,
  onRun,
  onEdit,
  onDelete,
}: {
  open: boolean;
  label: string;
  canEdit: boolean;
  onToggle: () => void;
  onClose: () => void;
  onRun: () => void;
  onEdit: () => void;
  onDelete: () => void;
}) {
  const { t } = useI18n();
  const ref = useDismiss(open, onClose);
  return (
    <div ref={ref} className="relative">
      <IconButton icon="more_vert" label={label} size={16} onClick={onToggle} />
      {open && (
        <div
          role="menu"
          style={{ '--tobi-origin': 'top right', '--tobi-enter-y': '-6px' } as CSSProperties}
          className="tobi-popover-in absolute right-0 top-8 z-20 w-44 rounded-lg border border-hairline bg-surface-container-lowest p-gutter-2xs shadow-popover"
        >
          <button
            type="button"
            role="menuitem"
            onClick={onRun}
            className="flex w-full items-center gap-gutter-xs rounded-md px-gutter-xs py-1 text-left hover:bg-surface-container"
          >
            <Icon name="play_arrow" size={15} className="text-on-surface-variant" />
            <span className="font-label text-label-md text-on-surface">{t('automations.runNow')}</span>
          </button>
          {canEdit && (
            <>
              <button
                type="button"
                role="menuitem"
                onClick={onEdit}
                className="flex w-full items-center gap-gutter-xs rounded-md px-gutter-xs py-1 text-left hover:bg-surface-container"
              >
                <Icon name="edit" size={15} className="text-on-surface-variant" />
                <span className="font-label text-label-md text-on-surface">{t('automations.edit')}</span>
              </button>
              <button
                type="button"
                role="menuitem"
                onClick={onDelete}
                className="flex w-full items-center gap-gutter-xs rounded-md px-gutter-xs py-1 text-left text-error hover:bg-surface-container"
              >
                <Icon name="delete" size={15} />
                <span className="font-label text-label-md">{t('automations.delete')}</span>
              </button>
            </>
          )}
        </div>
      )}
    </div>
  );
}

// ---------------------------------------------------------------------------
export function ProjectFilter({
  value,
  workspaces,
  onChange,
  allLabel,
}: {
  value: string;
  workspaces: string[];
  onChange: (v: string) => void;
  allLabel: string;
}) {
  const [open, setOpen] = useState(false);
  const ref = useDismiss(open, () => setOpen(false));
  const options = [
    { value: 'all', label: allLabel },
    ...workspaces.map((w) => ({ value: w, label: workspaceDisplayName(w) })),
  ];
  const currentLabel = options.find((o) => o.value === value)?.label ?? allLabel;
  return (
    <div ref={ref} className="relative">
      <button
        type="button"
        aria-expanded={open}
        aria-haspopup="listbox"
        onClick={() => setOpen((v) => !v)}
        className="inline-flex items-center gap-gutter-xs rounded border border-hairline bg-surface-container-lowest px-gutter-sm py-gutter-xs font-label text-label-md text-on-surface transition-colors duration-state-change ease-state-change hover:bg-surface-container"
      >
        <span>{currentLabel}</span>
        <Icon name="keyboard_arrow_down" size={14} className="text-on-surface-variant" />
      </button>
      {open && (
        <div
          role="listbox"
          style={{ '--tobi-origin': 'top right', '--tobi-enter-y': '-6px' } as CSSProperties}
          className="tobi-popover-in absolute right-0 top-9 z-20 w-56 rounded-lg border border-hairline bg-surface-container-lowest p-gutter-2xs shadow-popover"
        >
          {options.map((o) => (
            <button
              key={o.value}
              type="button"
              role="option"
              aria-selected={o.value === value}
              onClick={() => {
                onChange(o.value);
                setOpen(false);
              }}
              className="flex w-full items-center justify-between gap-gutter-xs rounded-md px-gutter-xs py-gutter-xs text-left transition-colors duration-state-change ease-state-change hover:bg-surface-container"
            >
              <span className="truncate font-label text-label-md text-on-surface">{o.label}</span>
              {o.value === value && <Icon name="check" size={15} className="shrink-0 text-on-surface" />}
            </button>
          ))}
        </div>
      )}
    </div>
  );
}

// ---------------------------------------------------------------------------
export function TrustReviewModal({
  client,
  target,
  onClose,
  onTrusted,
}: {
  client: TobiRpcClient;
  target: AutomationRecord | null;
  onClose: () => void;
  onTrusted: (record: AutomationRecord) => Promise<void>;
}) {
  const { t } = useI18n();
  const [detail, setDetail] = useState<{
    automation: AutomationRecord;
    diff?: string | Record<string, unknown> | null;
  } | null>(null);
  const [enableAfter, setEnableAfter] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!target) {
      setDetail(null);
      setError(null);
      return;
    }
    setEnableAfter(true);
    setError(null);
    let cancelled = false;
    void client
      .call('automation.get', {
        automation_id: target.id,
        workspace_root: target.workspace_root,
      })
      .then((res) => {
        if (!cancelled) setDetail({ automation: res.automation, diff: res.diff ?? res.automation.trust_diff });
      })
      .catch(() => {
        if (!cancelled) setDetail({ automation: target, diff: target.trust_diff });
      });
    return () => {
      cancelled = true;
    };
  }, [client, target]);

  if (!target) return null;
  const current = detail?.automation ?? target;
  const currentDef = recordDef(current);
  const sha = current.sha256 ?? '';
  const diffText = formatTrustDiff(detail?.diff ?? current.trust_diff);
  const isStale = current.trust_state === 'stale';

  const submitTrust = async () => {
    if (!sha) return;
    setBusy(true);
    setError(null);
    try {
      const res = await client.call('automation.trust', {
        workspace_root: current.workspace_root,
        automation_id: current.id,
        sha256: sha,
        granted_sandbox_policy: currentDef.execution?.sandbox_policy ?? 'workspace-write',
        enable: enableAfter,
      });
      await onTrusted(res.automation);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Modal
      open
      onClose={onClose}
      title={t('automations.trustModal.title')}
      subtitle={t('automations.trustModal.subtitle')}
      icon="verified_user"
      width="max-w-2xl"
    >
      <div className="flex items-start gap-rel-related rounded border border-hairline bg-diff-del-bg px-inset-sm py-inset-xs font-body text-body-sm text-diff-del">
        <span className="inline-flex h-5 shrink-0 items-center">
          <Icon name="warning" size={16} />
        </span>
        <span>
          {isStale
            ? t('automations.trustModal.warningStale')
            : t('automations.trustModal.warningUntrusted')}
        </span>
      </div>

      <dl className="flex flex-col gap-1 rounded border border-hairline bg-surface-container-low p-3 font-body text-body-sm">
        <div className="flex items-center justify-between gap-3">
          <dt className="text-on-surface-variant">{t('automations.trustModal.relPathLabel')}</dt>
          <dd className="font-code text-code-sm text-on-surface truncate">
            {current.rel_path ?? `.tobi/automations/${current.id}.toml`}
          </dd>
        </div>
        <div className="flex items-center justify-between gap-3">
          <dt className="text-on-surface-variant">{t('automations.trustModal.shaLabel')}</dt>
          <dd className="font-code text-code-sm text-on-surface truncate">{sha || '—'}</dd>
        </div>
        <div className="flex items-center justify-between gap-3">
          <dt className="text-on-surface-variant">{t('automations.trustModal.policyLabel')}</dt>
          <dd className="font-code text-code-sm text-on-surface">
            {sandboxPolicyLabel(currentDef.execution?.sandbox_policy, t)}
          </dd>
        </div>
      </dl>

      <div className="flex flex-col gap-1">
        <span className="font-label text-label-sm text-on-surface-variant">
          {t('automations.trustModal.diffLabel')}
        </span>
        {diffText ? (
          <UnifiedDiffBox diff={diffText} />
        ) : (
          <p className="rounded border border-hairline bg-surface-container-low px-3 py-2 font-body text-body-sm text-on-surface-variant">
            {t('automations.trustModal.noDiff')}
          </p>
        )}
      </div>

      <div className="flex flex-col gap-1">
        <span className="font-label text-label-sm text-on-surface-variant">
          {t('automations.trustModal.promptLabel')}
        </span>
        <ScrollArea
          axis="both"
          variant="compact"
          noEndClearance
          className="rounded border border-hairline bg-surface-container-low"
          viewportClassName="max-h-40 p-3"
        >
          <pre className="font-body text-body-sm text-on-surface whitespace-pre-wrap selectable">
            {currentDef.prompt}
          </pre>
        </ScrollArea>
      </div>

      <Checkbox
        checked={enableAfter}
        onChange={setEnableAfter}
        label={t('automations.trustModal.enableAfter')}
      />

      {error && (
        <div className="rounded border border-hairline bg-diff-del-bg px-3 py-2 font-body text-body-sm text-diff-del">
          {error}
        </div>
      )}

      <div className="flex items-center justify-end gap-gutter-xs border-t border-hairline pt-gutter-xs">
        <Button variant="secondary" disabled={busy} onClick={onClose}>
          {t('common.cancel')}
        </Button>
        <Button variant="primary" loading={busy} disabled={!sha} onClick={() => void submitTrust()}>
          {t('automations.trustModal.confirm')}
        </Button>
      </div>
    </Modal>
  );
}

// ---------------------------------------------------------------------------
