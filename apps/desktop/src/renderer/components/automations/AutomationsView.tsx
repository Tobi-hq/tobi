/**
 * AutomationsView — Pure JSON-RPC Automations, Triggers, Delivery Sinks,
 * Repo Trust Review, Isolated Worktree Review Inbox, and OS Daemon Controls.
 *
 * Pure RPC Frontend (AGENTS.md #3, docs/AUTOMATIONS.md):
 *   - ZERO mock catalog, ZERO localStorage automation/run persistence.
 *   - All state flows through `automation.*`, `automation.run.*`, `daemon.*`,
 *     `sandbox.backend.list`, and `git.diff`.
 *   - Clicking "Open in conversation" attaches directly to `run.thread_id`.
 */
import { memo, type ReactNode } from 'react';
import type { TobiRpcClient } from '../../../rpc/client';
import { useI18n } from '../../i18n';
import { formatDaemonStateText } from '../settings/AutomationsSettingsSection';
import {
  Button,
  ConfirmDialog,
  Icon,
  IconButton,
  Segmented,
  WindowControls,
  useFeedback,
} from '../ui';
import { AutomationEditorModal } from './AutomationEditorModal';
import { AutomationRunsTab } from './AutomationRunsTab';
import { AutomationScheduleTab } from './AutomationScheduleTab';
import { TrustReviewModal } from './AutomationSupportModals';
import { recordDef, type MainTab } from './automationsHelpers';
import { useAutomationsState } from './useAutomationsState';

// ---------------------------------------------------------------------------
// Types
// ---------------------------------------------------------------------------

export interface AutomationsViewProps {
  client: TobiRpcClient;
  workspaces: string[];
  activeWorkspaceRoot?: string | null;
  onOpenThread?: (threadId: string) => void | Promise<void>;
  onOpenAutomationSettings?: () => void;
  railControls?: ReactNode;
}

// ---------------------------------------------------------------------------
// Primary Export
// ---------------------------------------------------------------------------

/** Top-level Automations & Review Inbox view wrapped in `React.memo`. */
export const AutomationsView = memo(function AutomationsView({
  client,
  workspaces,
  activeWorkspaceRoot,
  onOpenThread,
  onOpenAutomationSettings,
  railControls,
}: AutomationsViewProps) {
  const { t } = useI18n();
  const { toast } = useFeedback();

  const state = useAutomationsState({ client, workspaces, activeWorkspaceRoot });

  const settingsButtonLabel = state.daemonStatus
    ? t('automations.openSettingsWithState', {
        state: formatDaemonStateText(state.daemonStatus, t),
      })
    : t('automations.openSettings');

  const openNewEditor = () => {
    state.setEditingAutomation(null);
    state.setTemplatePrefill(null);
    state.setEditorOpen(true);
  };

  return (
    <main className="flex min-w-0 flex-1 flex-col bg-surface-container-lowest">
      {/* Header kept strictly non-wrapping (`min-w-0 flex-1` + `shrink-0`) so tabs never jump */}
      <header className="app-drag flex h-12 shrink-0 items-center justify-between gap-gutter-md border-b border-hairline px-gutter-md">
        <div className="flex min-w-0 flex-1 items-center gap-gutter-xs">
          {railControls}
          <h1 className="truncate font-headline text-headline-md text-on-surface">
            {t('automations.title')}
          </h1>
        </div>
        <div className="app-no-drag flex shrink-0 items-center gap-gutter-sm">
          <Segmented<MainTab>
            mode="tabs"
            label={t('automations.title')}
            value={state.view}
            onChange={state.setView}
            options={[
              {
                value: 'schedule',
                label: t('automations.tabSchedule'),
                badge: state.automations.length,
              },
              {
                value: 'runs',
                label: t('automations.tabRuns'),
                badge: state.reviewCount > 0 ? state.reviewCount : undefined,
              },
            ]}
          />
          <Button variant="primary" icon="add" onClick={openNewEditor}>
            {t('automations.newAutomation')}
          </Button>
          <IconButton
            icon="refresh"
            label={t('automations.refresh')}
            size={15}
            onClick={() => void state.refreshAll()}
          />
          {onOpenAutomationSettings && (
            <IconButton
              icon="settings"
              label={settingsButtonLabel}
              size={15}
              onClick={onOpenAutomationSettings}
            />
          )}
          <WindowControls />
        </div>
      </header>

      {state.errorBanner && (
        <div className="flex flex-col gap-gutter-xs border-b border-hairline bg-surface-container-low/50 px-gutter-md py-gutter-xs">
          <div className="flex items-center gap-gutter-xs rounded border border-hairline bg-diff-del-bg px-gutter-sm py-1">
            <Icon name="error" size={14} className="text-diff-del" />
            <span className="flex-1 font-body text-body-sm text-diff-del">
              {state.errorBanner}
            </span>
            <IconButton
              icon="close"
              label={t('pluginUi.dismissError')}
              size={14}
              onClick={() => state.setErrorBanner(null)}
            />
          </div>
        </div>
      )}

      {state.view === 'schedule' ? (
        <AutomationScheduleTab
          query={state.query}
          onQueryChange={state.setQuery}
          sourceFilter={state.sourceFilter}
          onSourceFilterChange={state.setSourceFilter}
          workspaceFilter={state.workspaceFilter}
          onWorkspaceFilterChange={state.setWorkspaceFilter}
          workspaceChoices={state.workspaceChoices}
          loading={state.loading}
          totalCount={state.automations.length}
          visibleAutomations={state.visibleAutomations}
          templates={state.templates}
          openMenuId={state.openMenuId}
          onToggleMenu={(id) => state.setOpenMenuId((cur) => (cur === id ? null : id))}
          onCloseMenu={() => state.setOpenMenuId(null)}
          onCreateNew={openNewEditor}
          onUseTemplate={(tpl) => {
            state.setEditingAutomation(null);
            state.setTemplatePrefill(tpl);
            state.setEditorOpen(true);
          }}
          onReviewTrust={state.setTrustTarget}
          onTriggerRun={(a) => void state.handleTriggerRun(a)}
          onToggleEnabled={(a) => void state.handleToggleEnabled(a)}
          onEdit={(a) => {
            state.setOpenMenuId(null);
            state.setEditingAutomation(a);
            state.setTemplatePrefill(null);
            state.setEditorOpen(true);
          }}
          onDelete={(a) => {
            state.setOpenMenuId(null);
            state.setPendingDelete(a);
          }}
        />
      ) : (
        <AutomationRunsTab
          runFilter={state.runFilter}
          setRunFilter={state.setRunFilter}
          visibleRuns={state.visibleRuns}
          selectedRunId={state.selectedRunId}
          setSelectedRunId={state.setSelectedRunId}
          activeDetail={state.activeDetail}
          selectedRunDetail={state.selectedRunDetail}
          runActionBusy={state.runActionBusy}
          handleRunAction={state.handleRunAction}
          onOpenThread={onOpenThread}
        />
      )}

      <AutomationEditorModal
        open={state.editorOpen}
        client={client}
        workspaces={state.workspaceChoices}
        activeWorkspaceRoot={activeWorkspaceRoot}
        editing={state.editingAutomation}
        prefill={state.templatePrefill}
        triggerContribs={state.triggerContribs}
        sinkContribs={state.sinkContribs}
        sandboxBackends={state.sandboxBackends}
        onClose={() => state.setEditorOpen(false)}
        onSaved={async (saved, triggerImmediately) => {
          const savedName = recordDef(saved).name;
          state.setEditorOpen(false);
          toast(
            state.editingAutomation
              ? t('automations.notice.updated', { name: savedName })
              : t('automations.notice.created', { name: savedName }),
            { tone: 'success' },
          );
          await state.refreshAll();
          if (triggerImmediately) await state.handleTriggerRun(saved);
        }}
      />

      <TrustReviewModal
        client={client}
        target={state.trustTarget}
        onClose={() => state.setTrustTarget(null)}
        onTrusted={async (trustedRecord) => {
          state.setTrustTarget(null);
          toast(t('automations.notice.trusted', { name: recordDef(trustedRecord).name }), {
            tone: 'success',
          });
          await state.refreshAll();
        }}
      />

      <ConfirmDialog
        open={state.pendingDelete !== null}
        title={t('automations.deleteTitle')}
        description={
          state.pendingDelete
            ? t('automations.deleteConfirm', { name: recordDef(state.pendingDelete).name })
            : ''
        }
        confirmLabel={t('automations.delete')}
        cancelLabel={t('common.cancel')}
        tone="danger"
        busy={state.deleteBusy}
        onCancel={() => state.setPendingDelete(null)}
        onConfirm={() => void state.handleDelete()}
      />
    </main>
  );
});
