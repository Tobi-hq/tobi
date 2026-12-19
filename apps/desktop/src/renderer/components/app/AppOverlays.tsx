/**
 * Global modals, drawers, and plugin overlay slots for `App.tsx`.
 *
 * Uses `React.lazy` + `Suspense` for `CommandPalette`, `ApprovalModal`,
 * `CommandResultCard`, and `SidePanelDrawer`, gating heavy overlay mounts
 * until first open so initial boot only loads the core chat shell.
 */
import { Suspense, lazy, memo, useCallback, useEffect, useState, type Dispatch, type SetStateAction } from 'react';
import type { ConnectOptions, TobiRpcClient, TransportStatus } from '../../../rpc/client';
import type {
  ActivityEvent,
  CommandExecuteResult,
  PendingApproval,
  PluginUiViewDescriptor,
  SlotConflict,
  Thread,
  ThreadSummary,
} from '../../../rpc/protocol';
import { useI18n } from '../../i18n';
import type { DesktopCommand, PaletteScope } from '../CommandPalette';
import type { ExecEnv } from '../Composer';
import type { InspectorTabRequest } from '../Inspector';
import type { NavView } from '../LeftRail';
import type { WorkspaceOption } from '../NewConversationView';
import { PluginSlotHost, normalizeSlotPath } from '../plugins/PluginSlotHost';
import type { SettingsCategory, SettingsScope } from '../settings/model';
import { Button, Modal, useFeedback } from '../ui';
import { CLIENT_ID } from './storage';

const LazySidePanelDrawer = lazy(() =>
  import('../plugins/SidePanelDrawer').then((m) => ({ default: m.SidePanelDrawer })),
);
const LazyApprovalModal = lazy(() =>
  import('../ApprovalModal').then((m) => ({ default: m.ApprovalModal })),
);
const LazyCommandPalette = lazy(() =>
  import('../CommandPalette').then((m) => ({ default: m.CommandPalette })),
);
const LazyCommandResultCard = lazy(() =>
  import('../CommandResultCard').then((m) => ({ default: m.CommandResultCard })),
);

export interface AppOverlaysProps {
  client: TobiRpcClient;
  slotEntries: PluginUiViewDescriptor[];
  slotConflicts: SlotConflict[];
  thread: Thread | null;
  activity: ActivityEvent;
  pending: PendingApproval[];
  paletteOpen: boolean;
  paletteScope: PaletteScope;
  setPaletteOpen: (open: boolean) => void;
  desktopCommands: DesktopCommand[];
  visibleThreads: ThreadSummary[];
  archivedThreads: ThreadSummary[];
  resolvedWorkspaceRoot: string;
  workspaceOptions: WorkspaceOption[];
  resumeThread: (threadId: string, recordHistory?: boolean) => Promise<void>;
  openInspectorTab: (kind: InspectorTabRequest['kind'], prefill?: string, filePath?: string, autoSubmit?: boolean) => void;
  setView: Dispatch<SetStateAction<NavView>>;
  setPrompt: Dispatch<SetStateAction<string>>;
  setNewConvFocusSeq: Dispatch<SetStateAction<number>>;
  goNewConversation: (recordHistory?: boolean, targetWorkspaceRoot?: string, projectId?: string) => void;
  setSettingsScope: Dispatch<SetStateAction<SettingsScope>>;
  setSettingsProjectKey: Dispatch<SetStateAction<string | null>>;
  setSettingsInitialCategory: Dispatch<SetStateAction<SettingsCategory | null>>;
  commandOutputModal: { command: string; text: string; data?: CommandExecuteResult } | null;
  setCommandOutputModal: (v: { command: string; text: string; data?: CommandExecuteResult } | null) => void;
  onPin: (segmentId: string, pinned: boolean) => Promise<void>;
  runSlashCommand: (rawInput: string) => Promise<void>;
  remoteModalOpen: boolean;
  setRemoteModalOpen: (open: boolean) => void;
  remoteEndpoint: string;
  setRemoteEndpoint: (ep: string) => void;
  remoteToken: string;
  setRemoteToken: (tok: string) => void;
  remoteError: string | null;
  remoteBusy: boolean;
  transportStatus: TransportStatus;
  setEnv: (env: ExecEnv) => void;
  ensureConnected: (options?: ConnectOptions) => Promise<boolean>;
  connectRemoteServer: () => Promise<void>;
  setBanner: (msg: string | null) => void;
}

/** Memoized overlay root rendering palette, approval prompts, command cards, and remote dialog. */
export const AppOverlays = memo(function AppOverlays({
  client,
  slotEntries,
  slotConflicts,
  thread,
  activity,
  pending,
  paletteOpen,
  paletteScope,
  setPaletteOpen,
  desktopCommands,
  visibleThreads,
  archivedThreads,
  resolvedWorkspaceRoot,
  workspaceOptions,
  resumeThread,
  openInspectorTab,
  setView,
  setPrompt,
  setNewConvFocusSeq,
  goNewConversation,
  setSettingsScope,
  setSettingsProjectKey,
  setSettingsInitialCategory,
  commandOutputModal,
  setCommandOutputModal,
  onPin,
  runSlashCommand,
  remoteModalOpen,
  setRemoteModalOpen,
  remoteEndpoint,
  setRemoteEndpoint,
  remoteToken,
  setRemoteToken,
  remoteError,
  remoteBusy,
  transportStatus,
  setEnv,
  ensureConnected,
  connectRemoteServer,
}: AppOverlaysProps) {
  const { t } = useI18n();
  const { toast, notify } = useFeedback();
  const [paletteEverOpened, setPaletteEverOpened] = useState(paletteOpen);

  useEffect(() => {
    if (paletteOpen) setPaletteEverOpened(true);
  }, [paletteOpen]);

  const handlePluginNotify = useCallback(
    (msg: string, level: 'info' | 'success' | 'warn' | 'error' = 'info') => {
      if (level === 'warn' || level === 'error') {
        notify({
          title: msg,
          tone: level === 'error' ? 'error' : 'warning',
          status: level === 'error' ? 'error' : undefined,
        });
      } else {
        toast(msg, { tone: level === 'success' ? 'success' : 'info' });
      }
    },
    [notify, toast],
  );

  const hasSidePanelSlots = slotEntries.some((e) => {
    const canon = normalizeSlotPath(e.canonical_slot ?? e.slot ?? '');
    return canon === 'workbench.side_panel' || canon === 'workbench.right_rail';
  });
  const hasOverlaySlots = slotEntries.some(
    (e) => normalizeSlotPath(e.canonical_slot ?? e.slot ?? '') === 'workbench.overlay',
  );
  const hideOverlayForApproval = Boolean(thread && pending.length > 0);

  return (
    <>
      {hasSidePanelSlots && (
        <Suspense fallback={null}>
          <LazySidePanelDrawer
            client={client}
            entries={slotEntries}
            threadId={thread?.thread_id}
            activity={activity}
            onNotify={(msg, lvl) => handlePluginNotify(msg, lvl)}
          />
        </Suspense>
      )}

      {hasOverlaySlots && !hideOverlayForApproval && (
        <div className="pointer-events-none fixed bottom-2 right-2 z-20 flex flex-col items-end gap-2">
          <PluginSlotHost
            client={client}
            entries={slotEntries}
            conflicts={slotConflicts}
            slot="workbench.overlay"
            mode="list"
            threadId={thread?.thread_id}
            activity={activity}
            webviewMinHeight={0}
            onNotify={(msg, lvl) => handlePluginNotify(msg, lvl)}
            itemClassName="pointer-events-auto"
          />
        </div>
      )}

      {thread && pending.length > 0 && (
        <Suspense fallback={null}>
          <LazyApprovalModal
            approvals={pending}
            client={client}
            threadId={thread.thread_id}
            clientId={CLIENT_ID}
          />
        </Suspense>
      )}

      {paletteEverOpened && (
        <Suspense fallback={null}>
          <LazyCommandPalette
            client={client}
            open={paletteOpen}
            initialScope={paletteScope}
            onClose={() => setPaletteOpen(false)}
            desktopCommands={desktopCommands}
            threads={visibleThreads}
            archivedThreads={archivedThreads}
            activeThreadId={thread?.thread_id ?? null}
            workspaceRoot={thread?.workspace_root ?? resolvedWorkspaceRoot}
            projects={workspaceOptions}
            onSelectThread={(id) => void resumeThread(id)}
            onOpenFile={(relPath) => {
              if (thread) {
                openInspectorTab('file', undefined, relPath);
              } else {
                setView('conversation');
                setPrompt((prev) => {
                  const needsSpace = prev.length > 0 && !/\s$/.test(prev);
                  return `${prev}${needsSpace ? ' ' : ''}@${relPath} `;
                });
                setNewConvFocusSeq((n) => n + 1);
              }
            }}
            onSelectProject={(root, pid) => goNewConversation(true, root, pid)}
            onOpenSettings={(cat) => {
              setSettingsScope('user');
              setSettingsProjectKey(null);
              setSettingsInitialCategory(cat);
              setView('settings');
            }}
          />
        </Suspense>
      )}

      {commandOutputModal && (
        <Modal
          open
          onClose={() => setCommandOutputModal(null)}
          title={`/${commandOutputModal.command}`}
          subtitle={t('commandOutput.title')}
          icon="terminal"
          width="max-w-2xl"
        >
          <div className="flex flex-col gap-gutter-sm">
            <Suspense fallback={null}>
              <LazyCommandResultCard
                command={commandOutputModal.command}
                text={commandOutputModal.text}
                data={commandOutputModal.data}
                onPin={(segId, pinned) => void onPin(segId, pinned)}
                onRunCommand={(cmd) => void runSlashCommand(cmd)}
                embedded
              />
            </Suspense>
            <div className="flex items-center justify-end gap-gutter-xs pt-1">
              <Button variant="primary" size="sm" onClick={() => setCommandOutputModal(null)}>
                {t('commandOutput.dismiss')}
              </Button>
            </div>
          </div>
        </Modal>
      )}

      {remoteModalOpen && (
        <Modal
          open
          onClose={() => setRemoteModalOpen(false)}
          title={t('remote.title')}
          subtitle={t('remote.subtitle')}
          icon="dns"
          width="max-w-md"
        >
          <div className="flex flex-col gap-gutter-sm">
            <label className="flex flex-col gap-1">
              <span className="font-label text-label-sm text-on-surface-variant">{t('remote.serverUrl')}</span>
              <input
                type="url"
                value={remoteEndpoint}
                onChange={(e) => setRemoteEndpoint(e.target.value)}
                placeholder="http://127.0.0.1:8765"
                className="rounded border border-hairline bg-surface-container-low px-gutter-sm py-1 font-code text-code-md text-on-surface focus:border-primary focus:outline-none"
              />
            </label>
            <label className="flex flex-col gap-1">
              <span className="font-label text-label-sm text-on-surface-variant">
                {t('remote.pairingToken')}
              </span>
              <input
                type="password"
                value={remoteToken}
                onChange={(e) => setRemoteToken(e.target.value)}
                placeholder="Bearer token"
                className="rounded border border-hairline bg-surface-container-low px-gutter-sm py-1 font-code text-code-md text-on-surface focus:border-primary focus:outline-none"
              />
            </label>
            {remoteError && <p className="font-body text-body-sm text-status-error">{remoteError}</p>}
            <div className="mt-gutter-xs flex items-center justify-between gap-gutter-xs">
              {transportStatus.mode === 'attach' ? (
                <Button
                  variant="secondary"
                  size="sm"
                  onClick={() => {
                    setRemoteModalOpen(false);
                    setEnv('local');
                    void ensureConnected({});
                  }}
                >
                  {t('remote.useLocal')}
                </Button>
              ) : (
                <span />
              )}
              <div className="flex items-center gap-gutter-xs">
                <Button variant="secondary" size="sm" onClick={() => setRemoteModalOpen(false)}>
                  {t('remote.cancel')}
                </Button>
                <Button
                  variant="primary"
                  size="sm"
                  disabled={remoteBusy}
                  onClick={() => void connectRemoteServer()}
                >
                  {remoteBusy ? t('remote.connecting') : t('remote.connect')}
                </Button>
              </div>
            </div>
          </div>
        </Modal>
      )}
    </>
  );
});
