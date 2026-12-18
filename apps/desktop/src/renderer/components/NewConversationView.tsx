/**
 * NewConversationView — centred empty state with project selector (+ Open folder…),
 * environment/sandbox selectors, and floating Composer with model/tier controls.
 */
import { memo, useEffect, useMemo, useState } from 'react';
import type {
  ActivityEvent,
  CommandDescriptor,
  Effort,
  PluginUiViewDescriptor,
  ProviderSummary,
  SandboxBackendInfo,
  SandboxTargetInfo,
  SlotConflict,
  Telemetry,
  TurnAttachment,
} from '../../rpc/protocol';
import type { TobiRpcClient } from '../../rpc/client';
import { useI18n } from '../i18n';
import { Composer, type AgentMode, type ExecEnv, type SecurityTier } from './Composer';
import { pickNewConvGreetingKey } from './newConvGreeting';
import {
  EnvSelectorMenu,
  SandboxBackendMenu,
  SandboxTargetMenu,
} from './panes/EnvironmentSelectorMenus';
import {
  WORKSPACE_SANDBOX_TARGET_KEY,
  loadStringRecord,
  normalizeWorkspaceKey,
  persistStringRecord,
} from './app/storage';
import { WorkspaceSelectorMenu } from './panes/WorkspaceSelectorMenu';
import { TobiLogoEasterEgg } from './TobiLogoEasterEgg';
import { ScrollArea } from './ui';

/** Project/workspace item displayed in the `NewConversationView` picker and `CommandPalette`. */
export interface WorkspaceOption {
  root: string;
  name: string;
  subtitle?: string;
  projectId?: string;
  folderCount?: number;
}

interface Props {
  activeWorkspaceRoot: string;
  workspaces: WorkspaceOption[];
  onWorkspaceChange: (root: string, projectId?: string) => void;
  onOpenFolder?: () => void;
  env: ExecEnv;
  onEnvChange: (next: ExecEnv) => void;
  onOpenRemoteDialog?: () => void;
  remoteEndpoint?: string;
  tier: SecurityTier;
  onTierChange: (next: SecurityTier) => void;
  llmAutoApprove?: boolean;
  onToggleLlmAutoApprove?: (next: boolean) => void;
  approverModelLabel?: string;
  model?: string;
  provider?: string | null;
  providers?: ProviderSummary[];
  onSelectModel?: (provider: string | undefined, model: string) => void;
  reasoningEffort?: Effort | 'default';
  onSelectReasoningEffort?: (effort: Effort | 'default') => void;
  telemetry?: Telemetry | null;
  onSend: (
    prompt: string,
    attachments?: TurnAttachment[],
    sandboxConfig?: Record<string, unknown>,
  ) => void;
  onAttach?: () => void;
  onOpenPlugins?: () => void;
  onOpenTiboPlugin?: () => void;
  onOpenCommands?: () => void;
  onOpenTelemetry?: () => void;
  telemetryOpen?: boolean;
  onCloseTelemetry?: () => void;
  focusTrigger?: number;
  busy?: boolean;
  error?: string | null;
  vimMode?: boolean;
  sendShortcut?: 'enter' | 'ctrl-enter';
  commands?: CommandDescriptor[];
  onRunSlashCommand?: (rawInput: string) => void;
  sandboxBackends?: SandboxBackendInfo[];
  sandboxBackend?: string;
  onSandboxBackendChange?: (backendId: string | undefined) => void;
  agentMode?: AgentMode;
  onAgentModeChange?: (next: AgentMode) => void;
  client?: TobiRpcClient;
  slotEntries?: PluginUiViewDescriptor[];
  slotConflicts?: SlotConflict[];
  activity?: ActivityEvent | null;
  onPluginNotify?: (message: string, level?: 'info' | 'success' | 'warn' | 'error') => void;
}

/** Empty-thread landing screen with context selectors and primary `Composer`. */
export const NewConversationView = memo(function NewConversationView({
  activeWorkspaceRoot,
  workspaces,
  onWorkspaceChange,
  onOpenFolder,
  env,
  onEnvChange,
  onOpenRemoteDialog,
  remoteEndpoint,
  tier,
  onTierChange,
  llmAutoApprove = false,
  onToggleLlmAutoApprove,
  approverModelLabel,
  model,
  provider,
  providers,
  onSelectModel,
  reasoningEffort,
  onSelectReasoningEffort,
  telemetry,
  onSend,
  onAttach,
  onOpenPlugins,
  onOpenTiboPlugin,
  onOpenCommands,
  onOpenTelemetry,
  telemetryOpen,
  onCloseTelemetry,
  focusTrigger = 0,
  busy,
  error,
  vimMode,
  sendShortcut,
  commands,
  onRunSlashCommand,
  sandboxBackends = [],
  sandboxBackend,
  onSandboxBackendChange,
  agentMode = 'normal',
  onAgentModeChange,
  client,
  slotEntries = [],
  slotConflicts = [],
  activity,
  onPluginNotify,
}: Props) {
  const { t } = useI18n();
  const greetingKey = useMemo(() => pickNewConvGreetingKey(), []);
  const [prompt, setPrompt] = useState('');
  const [projectMenuOpen, setProjectMenuOpen] = useState(false);
  const [envMenuOpen, setEnvMenuOpen] = useState(false);
  const [backendMenuOpen, setBackendMenuOpen] = useState(false);
  const [targetMenuOpen, setTargetMenuOpen] = useState(false);
  const [targets, setTargets] = useState<SandboxTargetInfo[]>([]);
  const [targetsLoading, setTargetsLoading] = useState(false);
  const [selectedTargetId, setSelectedTargetId] = useState<string | undefined>(undefined);

  const activeBackendObj = useMemo(
    () => (sandboxBackend ? sandboxBackends.find((b) => b.backend_id === sandboxBackend) : undefined),
    [sandboxBackend, sandboxBackends],
  );
  const supportsTargets = Boolean(activeBackendObj?.supports_targets && activeBackendObj.configured);
  const targetStorageKey = useMemo(() => {
    if (!sandboxBackend) return '';
    const wsKey = activeWorkspaceRoot ? normalizeWorkspaceKey(activeWorkspaceRoot) : '__default__';
    return `${wsKey}::${sandboxBackend}`;
  }, [activeWorkspaceRoot, sandboxBackend]);

  useEffect(() => {
    if (!supportsTargets || !client || !sandboxBackend) {
      setTargets([]);
      setTargetsLoading(false);
      setSelectedTargetId(undefined);
      return;
    }
    let cancelled = false;
    setTargetsLoading(true);
    const savedMap = loadStringRecord(WORKSPACE_SANDBOX_TARGET_KEY);
    const savedId = targetStorageKey ? savedMap[targetStorageKey] : undefined;
    void client
      .call('sandbox.backend.targets', {
        backend_id: sandboxBackend,
        ...(activeWorkspaceRoot ? { workspace_root: activeWorkspaceRoot } : {}),
      })
      .then((res) => {
        if (cancelled) return;
        const list = Array.isArray(res.targets) ? res.targets : [];
        setTargets(list);
        if (savedId && list.some((x) => x.target_id === savedId)) {
          setSelectedTargetId(savedId);
        } else {
          const def = list.find((x) => x.is_default);
          setSelectedTargetId(def?.target_id);
        }
      })
      .catch(() => {
        if (!cancelled) {
          setTargets([]);
          setSelectedTargetId(undefined);
        }
      })
      .finally(() => {
        if (!cancelled) setTargetsLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [activeWorkspaceRoot, client, sandboxBackend, supportsTargets, targetStorageKey]);

  const handleSelectTarget = (nextId: string | undefined) => {
    setSelectedTargetId(nextId);
    if (!targetStorageKey) return;
    const map = { ...loadStringRecord(WORKSPACE_SANDBOX_TARGET_KEY) };
    if (nextId) {
      map[targetStorageKey] = nextId;
    } else {
      delete map[targetStorageKey];
    }
    persistStringRecord(WORKSPACE_SANDBOX_TARGET_KEY, map);
  };

  return (
    <ScrollArea
      axis="y"
      noEndClearance
      className="flex min-h-0 flex-1 flex-col"
      viewportClassName="flex flex-1 flex-col items-center justify-center px-8 py-10"
    >
      <div className="flex w-full max-w-[960px] flex-col items-center gap-7">
        <div className="flex flex-col items-center gap-2 text-center">
          <TobiLogoEasterEgg onOpenTiboPlugin={onOpenTiboPlugin} />
          <h2 className="font-headline text-headline-lg text-on-surface">
            {t(greetingKey)}
          </h2>
          <p className="font-body text-body-md text-on-surface-variant">
            {t('newConv.subtitle')}
          </p>
        </div>

        <div className="flex w-full flex-col gap-2">
          <div className="flex flex-wrap items-center justify-start gap-2 px-1">
            <WorkspaceSelectorMenu
              activeWorkspaceRoot={activeWorkspaceRoot}
              workspaces={workspaces}
              open={projectMenuOpen}
              onToggle={() => {
                setEnvMenuOpen(false);
                setBackendMenuOpen(false);
                setProjectMenuOpen((v) => !v);
              }}
              onClose={() => setProjectMenuOpen(false)}
              onWorkspaceChange={onWorkspaceChange}
              onOpenFolder={onOpenFolder}
            />

            <EnvSelectorMenu
              env={env}
              remoteEndpoint={remoteEndpoint}
              sandboxBackends={sandboxBackends}
              open={envMenuOpen}
              onToggle={() => {
                setProjectMenuOpen(false);
                setBackendMenuOpen(false);
                setEnvMenuOpen((v) => !v);
              }}
              onClose={() => setEnvMenuOpen(false)}
              onEnvChange={onEnvChange}
              onSandboxBackendChange={onSandboxBackendChange}
              onOpenRemoteDialog={onOpenRemoteDialog}
            />

            {sandboxBackends.length > 0 && onSandboxBackendChange && (
              <SandboxBackendMenu
                sandboxBackends={sandboxBackends}
                sandboxBackend={sandboxBackend}
                tier={tier}
                open={backendMenuOpen}
                onToggle={() => {
                  setProjectMenuOpen(false);
                  setEnvMenuOpen(false);
                  setTargetMenuOpen(false);
                  setBackendMenuOpen((v) => !v);
                }}
                onClose={() => setBackendMenuOpen(false)}
                onSandboxBackendChange={onSandboxBackendChange}
              />
            )}

            {supportsTargets && (
              <SandboxTargetMenu
                targets={targets}
                selectedTargetId={selectedTargetId}
                loading={targetsLoading}
                open={targetMenuOpen}
                onToggle={() => {
                  setProjectMenuOpen(false);
                  setEnvMenuOpen(false);
                  setBackendMenuOpen(false);
                  setTargetMenuOpen((v) => !v);
                }}
                onClose={() => setTargetMenuOpen(false)}
                onSelectTarget={handleSelectTarget}
              />
            )}
          </div>

          <div className="w-full">
            <Composer
              value={prompt}
              onChange={setPrompt}
              onSend={(atts, promptText) => {
                const text = promptText ?? prompt;
                if (!text.trim() && (!atts || atts.length === 0)) return;
                setPrompt('');
                const activeTarget = selectedTargetId
                  ? targets.find((x) => x.target_id === selectedTargetId)
                  : undefined;
                onSend(text, atts, activeTarget?.config);
              }}
              rows={3}
              focusTrigger={focusTrigger}
              tier={tier}
              onTierChange={onTierChange}
              llmAutoApprove={llmAutoApprove}
              onToggleLlmAutoApprove={onToggleLlmAutoApprove}
              approverModelLabel={approverModelLabel}
              env={env}
              onEnvChange={onEnvChange}
              onConfigureRemote={onOpenRemoteDialog}
              model={model}
              provider={provider}
              providers={providers}
              onSelectModel={onSelectModel}
              reasoningEffort={reasoningEffort}
              onSelectReasoningEffort={onSelectReasoningEffort}
              telemetry={telemetry}
              onAttach={onAttach}
              onOpenPlugins={onOpenPlugins}
              onOpenCommands={onOpenCommands}
              onOpenTelemetry={onOpenTelemetry}
              telemetryOpen={telemetryOpen}
              onCloseTelemetry={onCloseTelemetry}
              disabled={busy}
              error={error}
              vimMode={vimMode}
              sendShortcut={sendShortcut}
              commands={commands}
              hasActiveThread={false}
              onRunSlashCommand={onRunSlashCommand}
              sandboxBackends={sandboxBackends}
              agentMode={agentMode}
              onAgentModeChange={onAgentModeChange}
              client={client}
              workspaceRoot={activeWorkspaceRoot}
              slotEntries={slotEntries}
              slotConflicts={slotConflicts}
              activity={activity}
              onPluginNotify={onPluginNotify}
            />
          </div>
        </div>
      </div>
    </ScrollArea>
  );
});
