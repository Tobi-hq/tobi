/**
 * New-conversation landing pane rendered when no thread is active.
 *
 * Extracted from `AppMainContent.tsx` to keep main-content routing concise.
 */
import { Suspense, lazy, type Dispatch, type ReactNode, type SetStateAction } from 'react';
import { isLocalRestartableTransport, type ConnectOptions, type TobiRpcClient, type TransportStatus } from '../../../rpc/client';
import type {
  ActivityEvent,
  CommandDescriptor,
  Effort,
  PluginUiViewDescriptor,
  ProjectSummary,
  ProviderSummary,
  SandboxBackendInfo,
  SlotConflict,
  SubagentRunRecord,
  Telemetry,
  TurnAttachment,
} from '../../../rpc/protocol';
import { useI18n } from '../../i18n';
import type { PaletteScope } from '../CommandPalette';
import type { AgentMode, ExecEnv, SecurityTier } from '../Composer';
import type { NavView } from '../LeftRail';
import type { WorkspaceOption } from '../NewConversationView';
import { PluginSlotHost } from '../plugins/PluginSlotHost';
import type { RunningAgentThread } from '../RunningAgentsPopover';
import { Icon, IconButton, WindowControls, cancelPendingFlight, cx } from '../ui';

const LazyNewConversationView = lazy(() =>
  import('../NewConversationView').then((m) => ({ default: m.NewConversationView })),
);
const LazyRunningAgentsPopover = lazy(() =>
  import('../RunningAgentsPopover').then((m) => ({ default: m.RunningAgentsPopover })),
);

export interface AppNewConversationPaneProps {
  client: TobiRpcClient;
  railControls: ReactNode;
  slotEntries: PluginUiViewDescriptor[];
  slotConflicts: SlotConflict[];
  runningAgentThreads: RunningAgentThread[];
  runningSubagents: SubagentRunRecord[];
  threadTitlesById: Record<string, string>;
  resumeThread: (threadId: string, recordHistory?: boolean) => Promise<void>;
  stopAgentThread: (threadId: string, turnId?: string | null) => Promise<void>;
  stopSubagentRun: (runId: string) => Promise<void>;
  openSubagentThread: (threadId: string) => Promise<void>;
  refreshRunningAgents: () => void;
  transportStatus: TransportStatus;
  statusText: string;
  connecting: boolean;
  opening: boolean;
  restartingServer: boolean;
  ensureConnected: (options?: ConnectOptions) => Promise<boolean>;
  restartBackend: () => Promise<void>;
  banner: string | null;
  setBanner: Dispatch<SetStateAction<string | null>>;
  resolvedWorkspaceRoot: string;
  activeManagedProject: ProjectSummary | null;
  workspaceOptions: WorkspaceOption[];
  setActiveWorkspaceRoot: Dispatch<SetStateAction<string>>;
  setActiveProjectId: Dispatch<SetStateAction<string | null>>;
  setNewConvFocusSeq: Dispatch<SetStateAction<number>>;
  addProjectFolder: () => Promise<void>;
  env: ExecEnv;
  setEnv: Dispatch<SetStateAction<ExecEnv>>;
  setRemoteError: Dispatch<SetStateAction<string | null>>;
  setRemoteModalOpen: Dispatch<SetStateAction<boolean>>;
  remoteEndpoint: string;
  tier: SecurityTier;
  changeTier: (next: SecurityTier) => Promise<void>;
  llmAutoApprove: boolean;
  toggleLlmAutoApprove: (next: boolean) => Promise<void>;
  approverModelLabel?: string;
  selectedModel: string | undefined;
  selectedProvider: string | undefined;
  providers: ProviderSummary[];
  selectModel: (provName: string | undefined, modelName: string) => Promise<void>;
  reasoningEffort: Effort | 'default';
  selectReasoningEffort: (next: Effort | 'default') => Promise<void>;
  telemetry: Telemetry | null;
  newConvFocusSeq: number;
  runSlashCommand: (rawInput: string) => Promise<void>;
  openWorkspace: (
    workspaceRoot: string,
    initialPrompt?: string,
    projectIdOverride?: string | null,
    initialAttachments?: TurnAttachment[],
    opts?: {
      displayPrompt?: string;
      planMode?: boolean;
      goalMode?: boolean;
      sandboxConfig?: Record<string, unknown>;
    },
  ) => Promise<void>;
  pickFolder: () => Promise<string | null>;
  setView: Dispatch<SetStateAction<NavView>>;
  openPalette: (scope?: PaletteScope) => void;
  telemetryOpen: boolean;
  setTelemetryOpen: Dispatch<SetStateAction<boolean>>;
  vimMode: boolean;
  sendShortcut: 'enter' | 'ctrl-enter';
  allCommands: CommandDescriptor[];
  sandboxBackends: SandboxBackendInfo[];
  selectedSandboxBackend: string | undefined;
  setSelectedSandboxBackend: Dispatch<SetStateAction<string | undefined>>;
  agentMode: AgentMode;
  selectAgentMode: (next: AgentMode) => Promise<void>;
  activity: ActivityEvent;
  onPluginNotify: (msg: string, level?: 'info' | 'success' | 'warn' | 'error') => void;
  onOpenTiboPlugin?: () => void;
  isSplitPane?: boolean;
  isFocusedPane?: boolean;
  onClosePane?: () => void;
  showWindowControls?: boolean;
}

/** Render the header, optional status banner, and `NewConversationView`. */
export function AppNewConversationPane({
  client,
  railControls,
  slotEntries,
  slotConflicts,
  runningAgentThreads,
  runningSubagents,
  threadTitlesById,
  resumeThread,
  stopAgentThread,
  stopSubagentRun,
  openSubagentThread,
  refreshRunningAgents,
  transportStatus,
  statusText,
  connecting,
  opening,
  restartingServer,
  ensureConnected,
  restartBackend,
  banner,
  setBanner,
  resolvedWorkspaceRoot,
  activeManagedProject,
  workspaceOptions,
  setActiveWorkspaceRoot,
  setActiveProjectId,
  setNewConvFocusSeq,
  addProjectFolder,
  env,
  setEnv,
  setRemoteError,
  setRemoteModalOpen,
  remoteEndpoint,
  tier,
  changeTier,
  llmAutoApprove,
  toggleLlmAutoApprove,
  approverModelLabel,
  selectedModel,
  selectedProvider,
  providers,
  selectModel,
  reasoningEffort,
  selectReasoningEffort,
  telemetry,
  newConvFocusSeq,
  runSlashCommand,
  openWorkspace,
  pickFolder,
  setView,
  openPalette,
  telemetryOpen,
  setTelemetryOpen,
  vimMode,
  sendShortcut,
  allCommands,
  sandboxBackends,
  selectedSandboxBackend,
  setSelectedSandboxBackend,
  agentMode,
  selectAgentMode,
  activity,
  onPluginNotify,
  onOpenTiboPlugin,
  isSplitPane = false,
  isFocusedPane = true,
  onClosePane,
  showWindowControls = true,
}: AppNewConversationPaneProps) {
  const { t } = useI18n();
  return (
    <main className="flex min-h-0 min-w-0 flex-1 flex-col bg-surface-container-lowest">
      <header className="app-drag flex h-12 shrink-0 items-center justify-between gap-gutter-md border-b border-hairline px-gutter-md">
        <div className="flex items-center gap-gutter-xs">
          {railControls}
          <h1
            className={cx(
              'font-title text-title-sm',
              isSplitPane && !isFocusedPane ? 'text-on-surface-variant' : 'text-on-surface',
            )}
          >
            {t('newConv.headerTitle')}
          </h1>
        </div>
        <div className="flex items-center gap-gutter-sm self-stretch">
          <PluginSlotHost
            client={client}
            entries={slotEntries}
            conflicts={slotConflicts}
            slot="workbench.header.actions"
            mode="list"
            compact
            onNotify={(msg, lvl) => onPluginNotify(msg, lvl)}
            className="flex-row items-center gap-1"
          />
          {(runningAgentThreads.length > 0 || runningSubagents.length > 0) && (
            <Suspense fallback={null}>
              <LazyRunningAgentsPopover
                runningThreads={runningAgentThreads}
                runningSubagents={runningSubagents}
                threadTitles={threadTitlesById}
                onSelectThread={(tid) => void resumeThread(tid)}
                onStopThread={stopAgentThread}
                onOpenSubagent={(tid) => void openSubagentThread(tid)}
                onStopSubagent={stopSubagentRun}
                onRefresh={refreshRunningAgents}
              />
            </Suspense>
          )}
          <span className="flex items-center gap-gutter-2xs font-label text-label-md text-on-surface-variant">
            <Icon
              name={transportStatus.connected ? 'check_circle' : 'error'}
              size={14}
              className={transportStatus.connected ? 'text-diff-add' : 'text-diff-del'}
            />
            {statusText}
          </span>
          {!transportStatus.connected && !connecting && (
            <IconButton icon="refresh" label="Retry connection" onClick={() => void ensureConnected({})} />
          )}
          {transportStatus.connected && isLocalRestartableTransport(transportStatus) && !connecting && (
            <IconButton
              icon="restart_alt"
              label={restartingServer ? t('server.restarting') : t('server.restartBackend')}
              onClick={() => void restartBackend()}
            />
          )}
          {onClosePane && (
            <div className="app-no-drag">
              <IconButton icon="close" label={t('thread.closePane')} onClick={onClosePane} />
            </div>
          )}
          {showWindowControls && <WindowControls />}
        </div>
      </header>

      {banner && (
        <div className="flex items-center gap-gutter-xs border-b border-hairline bg-surface-container-low px-gutter-lg py-gutter-2xs">
          <Icon name="info" size={14} className="text-on-surface-variant" />
          <span className="flex-1 font-body text-body-sm text-on-surface">{banner}</span>
          <IconButton icon="close" label={t('common.dismiss')} onClick={() => setBanner(null)} size={14} />
        </div>
      )}

      <Suspense fallback={null}>
        <LazyNewConversationView
          activeWorkspaceRoot={resolvedWorkspaceRoot}
          workspaces={workspaceOptions}
          onWorkspaceChange={(root, projId) => {
            setActiveWorkspaceRoot(root);
            setActiveProjectId(projId ?? null);
            setNewConvFocusSeq((n) => n + 1);
          }}
          onOpenFolder={() => void addProjectFolder()}
          env={env}
          onEnvChange={setEnv}
          onOpenRemoteDialog={() => {
            setRemoteError(null);
            setRemoteModalOpen(true);
          }}
          remoteEndpoint={transportStatus.mode === 'attach' ? remoteEndpoint : undefined}
          tier={tier}
          onTierChange={(nextTier) => void changeTier(nextTier)}
          llmAutoApprove={llmAutoApprove}
          onToggleLlmAutoApprove={(next) => void toggleLlmAutoApprove(next)}
          approverModelLabel={approverModelLabel}
          model={selectedModel}
          provider={selectedProvider}
          providers={providers}
          onSelectModel={(prov, mod) => void selectModel(prov, mod)}
          reasoningEffort={reasoningEffort}
          onSelectReasoningEffort={(eff) => void selectReasoningEffort(eff)}
          telemetry={telemetry}
          focusTrigger={newConvFocusSeq}
          onSend={(text, atts, sandboxConfig) => {
            if (text.trim().startsWith('/')) {
              void runSlashCommand(text.trim());
              return;
            }
            if (resolvedWorkspaceRoot) {
              void openWorkspace(
                resolvedWorkspaceRoot,
                text,
                activeManagedProject?.project_id,
                atts,
                sandboxConfig ? { sandboxConfig } : undefined,
              );
            } else {
              void (async () => {
                const chosen = await pickFolder();
                if (chosen) {
                  await openWorkspace(
                    chosen,
                    text,
                    undefined,
                    atts,
                    sandboxConfig ? { sandboxConfig } : undefined,
                  );
                } else {
                  cancelPendingFlight();
                }
              })();
            }
          }}
          onAttach={() => void addProjectFolder()}
          onOpenPlugins={() => setView('plugins')}
          onOpenTiboPlugin={onOpenTiboPlugin}
          onOpenCommands={() => openPalette('commands')}
          onOpenTelemetry={() => setTelemetryOpen((v) => !v)}
          telemetryOpen={telemetryOpen}
          onCloseTelemetry={() => setTelemetryOpen(false)}
          busy={opening || connecting}
          error={null}
          vimMode={vimMode}
          sendShortcut={sendShortcut}
          commands={allCommands}
          onRunSlashCommand={(raw) => void runSlashCommand(raw)}
          sandboxBackends={sandboxBackends}
          sandboxBackend={selectedSandboxBackend}
          onSandboxBackendChange={setSelectedSandboxBackend}
          agentMode={agentMode}
          onAgentModeChange={(next) => void selectAgentMode(next)}
          client={client}
          slotEntries={slotEntries}
          slotConflicts={slotConflicts}
          activity={activity}
          onPluginNotify={onPluginNotify}
        />
      </Suspense>
    </main>
  );
}
