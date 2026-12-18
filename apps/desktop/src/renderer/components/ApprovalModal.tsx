/**
 * ApprovalModal — PendingApproval UI (PROTOCOL.md §4).
 *
 * Broadcast-safe: rendered for every pending approval in thread state (first-
 * writer-wins is resolved server-side). Buttons map to approval.resolve
 * decisions: allow_once / allow_thread / deny.
 */
import { memo, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import type { ApprovalDecision, PendingApproval } from '../../rpc/protocol';
import type { TobiRpcClient } from '../../rpc/client';
import { useI18n } from '../i18n';
import {
  Button,
  Icon,
  MiddleTruncate,
  ScrollArea,
  cx,
  useBackgroundRecede,
  useRegisterModalHost,
} from './ui';

interface Props {
  approvals: PendingApproval[];
  client: TobiRpcClient;
  threadId: string;
  clientId: string;
}

/** Broadcast-safe security approval modal wired to `approval.resolve`. */
export const ApprovalModal = memo(function ApprovalModal({ approvals, client, threadId, clientId }: Props) {
  const { t } = useI18n();
  const [busy, setBusy] = useState<string | null>(null);
  const [errors, setErrors] = useState<Record<string, string>>({});
  const portalHostRef = useRef<HTMLDivElement>(null);
  useBackgroundRecede(approvals.length > 0);
  useRegisterModalHost(approvals.length > 0, portalHostRef);

  if (approvals.length === 0 || typeof document === 'undefined') return null;

  async function resolve(
    approval: PendingApproval,
    decision: ApprovalDecision,
    prefix?: string,
  ) {
    setBusy(approval.approval_id);
    setErrors((e) => ({ ...e, [approval.approval_id]: '' }));
    try {
      const res = await client.call('approval.resolve', {
        thread_id: approval.thread_id || threadId,
        approval_id: approval.approval_id,
        decision,
        prefix: prefix || undefined,
        client_id: clientId,
      });
      // If another client already resolved it, the server returns
      // { accepted: false, already_resolved: true }. The broadcast
      // approval.resolved event dismisses this modal regardless.
      if (!res.accepted && res.already_resolved) {
        // no-op; dismissal arrives via broadcast
      }
    } catch (e) {
      setErrors((prev) => ({
        ...prev,
        [approval.approval_id]: e instanceof Error ? e.message : String(e),
      }));
    } finally {
      setBusy(null);
    }
  }

  return createPortal(
    <div
      ref={portalHostRef}
      className="tobi-backdrop-in fixed inset-0 z-50 flex items-center justify-center bg-inverse-surface/40 backdrop-blur-[2px] p-4 app-no-drag"
    >
      <div className="flex max-h-[calc(100vh-32px)] w-full max-w-lg flex-col gap-gutter-sm overflow-y-auto">
        {approvals.map((a) => {
          const hasAiReview = Boolean(a.llm_summary || a.llm_risk_reason);
          const isDangerVerdict = a.llm_verdict === 'deny';
          return (
            <div
              key={a.approval_id}
              className="tobi-dialog-in flex max-h-[calc(100vh-32px)] flex-col overflow-hidden rounded-2xl border border-hairline bg-surface-container-lowest shadow-popover"
              role="dialog"
              aria-modal="true"
              aria-label={t('approval.title')}
            >
              <div className="flex shrink-0 items-center gap-gutter-xs border-b border-hairline/70 px-gutter-md py-gutter-sm">
                <Icon name="shield" size={16} className="text-on-surface-variant" />
                <span className="font-title text-title-md text-on-surface">{t('approval.title')}</span>
                <code className="rounded-sm bg-surface-container-low px-gutter-2xs font-code text-code-sm text-on-surface">
                  {a.tool_name}
                </code>
              </div>

              <ScrollArea
                axis="y"
                className="flex min-h-0 flex-1 flex-col"
                viewportClassName="flex min-h-0 flex-1 flex-col gap-gutter-sm p-gutter-md"
              >
                <p className="font-body text-body-md text-on-surface">{a.reason}</p>

              {hasAiReview && (
                <div
                  className={cx(
                    'flex flex-col gap-2 rounded-xl p-3',
                    isDangerVerdict ? 'bg-diff-del-bg' : 'bg-surface-container-low',
                  )}
                >
                  <div className="flex items-center justify-between gap-gutter-xs">
                    <div className="flex items-center gap-1">
                      <Icon
                        name={isDangerVerdict ? 'warning' : 'auto_awesome'}
                        size={14}
                        className={isDangerVerdict ? 'text-diff-del' : 'text-primary'}
                      />
                      <span
                        className={cx(
                          'font-label text-label-sm font-medium',
                          isDangerVerdict ? 'text-diff-del' : 'text-on-surface',
                        )}
                      >
                        {isDangerVerdict ? t('approval.aiReviewDanger') : t('approval.aiReviewCaution')}
                      </span>
                    </div>
                    {a.llm_model && (
                      <code className="font-code text-code-sm text-on-surface-variant">
                        {a.llm_model}
                      </code>
                    )}
                  </div>

                  {a.llm_summary && (
                    <div className="flex flex-col gap-1">
                      <span className="font-label text-label-sm text-on-surface-variant">
                        {t('approval.aiWhatItDoes')}
                      </span>
                      <p className="font-body text-body-sm text-on-surface">{a.llm_summary}</p>
                    </div>
                  )}

                  {a.llm_risk_reason && (
                    <div className="flex flex-col gap-1">
                      <span className="font-label text-label-sm text-on-surface-variant">
                        {t('approval.aiWhyRisky')}
                      </span>
                      <p className="font-body text-body-sm text-on-surface">{a.llm_risk_reason}</p>
                    </div>
                  )}
                </div>
              )}

              {a.command_preview && (
                <ScrollArea
                  axis="x"
                  variant="compact"
                  noEndClearance
                  className="rounded-xl bg-surface-container-low"
                  viewportClassName="p-gutter-sm"
                >
                  <pre className="font-code text-code-sm text-on-surface">
                    {a.command_preview}
                  </pre>
                </ScrollArea>
              )}

              {a.affected_paths.length > 0 && (
                <div className="flex flex-col gap-gutter-2xs">
                  <span className="font-label text-label-sm text-on-surface-variant">
                    {t('approval.affectedPaths')}
                  </span>
                  <div className="flex flex-wrap gap-gutter-2xs">
                    {a.affected_paths.map((p) => (
                      <code
                        key={p}
                        className="inline-flex max-w-full rounded-sm bg-surface-container-low px-gutter-2xs font-code text-code-sm text-on-surface"
                      >
                        <MiddleTruncate text={p} mode="path" className="max-w-[320px]" />
                      </code>
                    ))}
                  </div>
                </div>
              )}

              <span className="font-code text-code-sm text-on-surface-variant tabular-nums">
                turn {a.turn_id} · step {a.step} · {a.approval_id}
              </span>

              {errors[a.approval_id] && (
                <span className="font-body text-body-sm text-error">{errors[a.approval_id]}</span>
              )}
              </ScrollArea>

              <div className="flex shrink-0 flex-wrap items-center justify-end gap-gutter-xs border-t border-hairline/70 px-gutter-md py-gutter-sm">
                <Button
                  variant="danger"
                  size="md"
                  loading={busy === a.approval_id}
                  disabled={busy !== null && busy !== a.approval_id}
                  onClick={() => void resolve(a, 'deny')}
                >
                  {t('approval.deny')}
                </Button>
                {a.suggested_prefix && (
                  <Button
                    variant="ghost"
                    size="md"
                    loading={busy === a.approval_id}
                    disabled={busy !== null && busy !== a.approval_id}
                    onClick={() => void resolve(a, 'allow_prefix', a.suggested_prefix ?? undefined)}
                  >
                    {t('approval.allowPrefix', { prefix: a.suggested_prefix })}
                  </Button>
                )}
                <Button
                  variant="secondary"
                  size="md"
                  loading={busy === a.approval_id}
                  disabled={busy !== null && busy !== a.approval_id}
                  onClick={() => void resolve(a, 'allow_thread')}
                >
                  {t('approval.allowThread')}
                </Button>
                <Button
                  variant={isDangerVerdict ? 'secondary' : 'primary'}
                  size="md"
                  loading={busy === a.approval_id}
                  disabled={busy !== null && busy !== a.approval_id}
                  onClick={() => void resolve(a, 'allow_once')}
                >
                  {t('approval.allowOnce')}
                </Button>
              </div>
            </div>
          );
        })}
      </div>
    </div>,
    document.body,
  );
});
