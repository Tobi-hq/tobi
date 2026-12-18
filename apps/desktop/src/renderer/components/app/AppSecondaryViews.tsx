/**
 * Secondary full-screen views (`BridgeMissingView`, `AppOnboardingScreen`,
 * `AppSettingsScreen`) with `React.lazy` code-splitting for onboarding and
 * settings bundles so initial boot loads only the core chat shell.
 */
import { Suspense, lazy, type Dispatch, type SetStateAction } from 'react';
import type { TobiRpcClient, TransportStatus } from '../../../rpc/client';
import type {
  PluginUiViewDescriptor,
  ProjectSummary,
  SlotConflict,
  ThreadSummary,
  TurnAttachment,
} from '../../../rpc/protocol';
import { folderName, type NavView } from '../LeftRail';
import type { WorkspaceOption } from '../NewConversationView';
import type { SettingValue, SettingsCategory, SettingsScope } from '../settings/model';
import { Icon, TobiLogoMark, useDelayedFlag } from '../ui';
import { ONBOARDED_KEY, type Theme } from './storage';

const LazyOnboardingFlow = lazy(() =>
  import('../onboarding/OnboardingFlow').then((m) => ({ default: m.OnboardingFlow })),
);
const LazySettingsView = lazy(() =>
  import('../settings/SettingsView').then((m) => ({ default: m.SettingsView })),
);

function SecondaryViewFallback() {
  const visible = useDelayedFlag(true, 160, 0);
  return (
    <div className="flex h-full min-h-0 flex-1 items-center justify-center bg-surface-container-lowest">
      {visible && (
        <div
          aria-label="Loading"
          className="tobi-view-in flex h-11 w-11 items-center justify-center rounded-2xl bg-surface-container-low text-on-surface-variant shadow-xs"
        >
          <span className="animate-pulse">
            <TobiLogoMark size={24} />
          </span>
        </div>
      )}
    </div>
  );
}

/** Fallback rendered if the Electron preload bridge (`window.tobi`) failed to initialize. */
export function BridgeMissingView() {
  return (
    <div className="flex h-full flex-col items-center justify-center gap-gutter-sm bg-surface-container-lowest px-gutter-xl text-center">
      <Icon name="error" size={28} className="text-error" />
      <span className="font-title text-title-md text-on-surface">
        Preload bridge missing (window.tobi)
      </span>
      <span className="max-w-md font-body text-body-sm text-on-surface-variant">
        The renderer cannot reach tobi-app-server and window controls will not work. Check the
        terminal running <code className="font-code">npm run dev</code> for a{' '}
        <code className="font-code">[tobi-main] preload failed</code> line.
      </span>
    </div>
  );
}

export interface OnboardingScreenProps {
  client: TobiRpcClient;
  theme: Theme;
  setTheme: Dispatch<SetStateAction<Theme>>;
  recentWorkspaces: string[];
  pickFolder: () => Promise<string | null>;
  setOnboarded: Dispatch<SetStateAction<boolean | null>>;
  refreshProviders: () => Promise<void>;
  openWorkspace: (
    workspaceRoot: string,
    initialPrompt?: string,
    projectIdOverride?: string | null,
    initialAttachments?: TurnAttachment[],
  ) => Promise<void>;
}

/** Lazy-loaded first-run onboarding wizard screen. */
export function AppOnboardingScreen({
  client,
  theme,
  setTheme,
  recentWorkspaces,
  pickFolder,
  setOnboarded,
  refreshProviders,
  openWorkspace,
}: OnboardingScreenProps) {
  return (
    <Suspense fallback={<SecondaryViewFallback />}>
      <LazyOnboardingFlow
        client={client}
        theme={theme}
        onThemeChange={setTheme}
        recentWorkspaces={recentWorkspaces}
        onPickFolder={pickFolder}
        onFinish={(ws) => {
          try {
            window.localStorage.setItem(ONBOARDED_KEY, '1');
          } catch {
            /* ignore */
          }
          setOnboarded(true);
          void refreshProviders();
          void openWorkspace(ws);
        }}
        onSkip={() => {
          try {
            window.localStorage.setItem(ONBOARDED_KEY, '1');
          } catch {
            /* ignore */
          }
          setOnboarded(true);
        }}
      />
    </Suspense>
  );
}

export interface AppSettingsScreenProps {
  client: TobiRpcClient;
  resolvedWorkspaceRoot: string;
  projects: string[];
  workspaceOptions: WorkspaceOption[];
  managedProjects: ProjectSummary[];
  visibleWorkspaces: string[];
  settingsProjectKey: string | null;
  settingsScope: SettingsScope;
  settingsInitialCategory: SettingsCategory | null;
  settingsInitialProviderName?: string | null;
  transportStatus: TransportStatus;
  restartingServer: boolean;
  slotEntries: PluginUiViewDescriptor[];
  slotConflicts: SlotConflict[];
  archivedThreads: ThreadSummary[];
  onOpenArchivedThread: (threadId: string) => void;
  onUnarchiveThread: (threadId: string) => void;
  onDeleteThread: (threadId: string) => void;
  onRestoreAllArchived: () => void;
  onDeleteAllArchived: (threadIds: string[]) => void;
  setSettingsInitialCategory: Dispatch<SetStateAction<SettingsCategory | null>>;
  setSettingsInitialProviderName?: Dispatch<SetStateAction<string | null>>;
  onOpenProviderPlugins?: () => void;
  onOpenPluginDetail?: (pluginId: string) => void;
  setView: Dispatch<SetStateAction<NavView>>;
  setActiveWorkspaceRoot: Dispatch<SetStateAction<string>>;
  setActiveProjectId: Dispatch<SetStateAction<string | null>>;
  setTheme: Dispatch<SetStateAction<Theme>>;
  applySettingsValues: (vals: Record<string, SettingValue>) => void;
  refreshProjects: () => Promise<void>;
  refreshRecentThreads: () => Promise<void>;
  refreshProviders: () => Promise<void>;
  refreshExtensions: () => Promise<void>;
  restartBackend: () => Promise<void>;
}

/** Lazy-loaded desktop settings view screen. */
export function AppSettingsScreen({
  client,
  resolvedWorkspaceRoot,
  projects,
  workspaceOptions,
  managedProjects,
  visibleWorkspaces,
  settingsProjectKey,
  settingsScope,
  settingsInitialCategory,
  settingsInitialProviderName = null,
  transportStatus,
  restartingServer,
  slotEntries,
  slotConflicts,
  archivedThreads,
  onOpenArchivedThread,
  onUnarchiveThread,
  onDeleteThread,
  onRestoreAllArchived,
  onDeleteAllArchived,
  setSettingsInitialCategory,
  setSettingsInitialProviderName,
  onOpenProviderPlugins,
  onOpenPluginDetail,
  setView,
  setActiveWorkspaceRoot,
  setActiveProjectId,
  setTheme,
  applySettingsValues,
  refreshProjects,
  refreshRecentThreads,
  refreshProviders,
  refreshExtensions,
  restartBackend,
}: AppSettingsScreenProps) {
  const activeProjectLabel = resolvedWorkspaceRoot ? folderName(resolvedWorkspaceRoot) : projects[0] || 'workspace';
  return (
    <Suspense fallback={<SecondaryViewFallback />}>
      <LazySettingsView
        client={client}
        onBack={() => {
          setSettingsInitialCategory(null);
          setSettingsInitialProviderName?.(null);
          setView('conversation');
        }}
        projects={projects.length > 0 ? projects : ['workspace']}
        activeProject={activeProjectLabel}
        onProjectChange={(name) => {
          const match = workspaceOptions.find((w) => w.name === name);
          if (match) {
            setActiveWorkspaceRoot(match.root);
            setActiveProjectId(match.projectId ?? null);
          }
        }}
        managedProjects={managedProjects}
        workspaceFolders={visibleWorkspaces}
        initialProjectKey={settingsProjectKey}
        onProjectsChanged={async () => {
          await Promise.all([refreshProjects(), refreshRecentThreads()]);
        }}
        initialScope={settingsScope}
        initialCategory={settingsInitialCategory}
        initialProviderName={settingsInitialProviderName}
        onOpenProviderPlugins={onOpenProviderPlugins}
        onOpenPluginDetail={onOpenPluginDetail}
        onThemeChange={setTheme}
        onSettingsChange={applySettingsValues}
        onProvidersChanged={() => void refreshProviders()}
        transportStatus={transportStatus}
        restartingServer={restartingServer}
        onRestartServer={() => void restartBackend()}
        slotEntries={slotEntries}
        slotConflicts={slotConflicts}
        onThemeApplied={() => void refreshExtensions()}
        archivedThreads={archivedThreads}
        onOpenArchivedThread={onOpenArchivedThread}
        onUnarchiveThread={onUnarchiveThread}
        onDeleteThread={onDeleteThread}
        onRestoreAllArchived={onRestoreAllArchived}
        onDeleteAllArchived={onDeleteAllArchived}
      />
    </Suspense>
  );
}
