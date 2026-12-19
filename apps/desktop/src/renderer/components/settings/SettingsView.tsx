/**
 * SettingsView — settings shell with category rail, search, scope switcher,
 * real provider management (provider.*), Doctor check, and export/reset.
 */
import { memo, useCallback, useEffect, useRef, useState } from 'react';
import type { TobiRpcClient, TransportStatus } from '../../../rpc/client';
import type {
  InstalledPluginInfo,
  PluginUiViewDescriptor,
  ProjectSummary,
  SlotConflict,
  ThreadSummary,
} from '../../../rpc/protocol';
import {
  ScrollArea,
  WindowControls,
  buildHeadingLandmarks,
  resolveActiveLandmarkId,
  type ScrollLandmark,
} from '../ui';
import { ProjectSettingsPanel } from './ProjectSettingsPanel';
import { SettingsCategoryContent } from './SettingsCategoryContent';
import {
  SettingsCategoryHeader,
  SettingsNoticeBanner,
} from './SettingsHeaderControls';
import { SettingsRail } from './SettingsRail';
import { SearchResults } from './SettingsSections';
import type { SettingValue, SettingsCategory, SettingsScope } from './model';
import { useSettingsState } from './useSettingsState';

// ---------------------------------------------------------------------------
// Types
// ---------------------------------------------------------------------------

export interface SettingsViewProps {
  client: TobiRpcClient;
  onBack: () => void;
  projects: string[];
  activeProject: string;
  onProjectChange: (p: string) => void;
  managedProjects?: ProjectSummary[];
  workspaceFolders?: string[];
  initialProjectKey?: string | null;
  onProjectsChanged?: () => Promise<void> | void;
  initialScope?: SettingsScope;
  initialCategory?: SettingsCategory | null;
  initialProviderName?: string | null;
  onThemeChange: (next: 'system' | 'light' | 'dark') => void;
  onSettingsChange?: (values: Record<string, SettingValue>) => void;
  onProvidersChanged?: () => void;
  onOpenProviderPlugins?: () => void;
  onOpenPluginDetail?: (pluginId: string) => void;
  transportStatus?: TransportStatus;
  restartingServer?: boolean;
  onRestartServer?: () => void;
  slotEntries?: PluginUiViewDescriptor[];
  slotConflicts?: SlotConflict[];
  onThemeApplied?: () => void;
  archivedThreads?: ThreadSummary[];
  onOpenArchivedThread?: (threadId: string) => void;
  onUnarchiveThread?: (threadId: string) => void;
  onDeleteThread?: (threadId: string) => void;
  onRestoreAllArchived?: () => void;
  onDeleteAllArchived?: (threadIds: string[]) => void;
}

// ---------------------------------------------------------------------------
// Primary Export
// ---------------------------------------------------------------------------

/** Top-level Settings view composing the category rail, search, and panes. */
export const SettingsView = memo(function SettingsView({
  client,
  onBack,
  projects,
  activeProject,
  onProjectChange,
  managedProjects = [],
  workspaceFolders = [],
  initialProjectKey = null,
  onProjectsChanged,
  initialScope,
  initialCategory = null,
  initialProviderName = null,
  onThemeChange,
  onSettingsChange,
  onProvidersChanged,
  onOpenProviderPlugins,
  onOpenPluginDetail,
  transportStatus,
  restartingServer = false,
  onRestartServer,
  slotEntries: propSlotEntries,
  slotConflicts = [],
  onThemeApplied,
  archivedThreads = [],
  onOpenArchivedThread,
  onUnarchiveThread,
  onDeleteThread,
  onRestoreAllArchived,
  onDeleteAllArchived,
}: SettingsViewProps) {
  const state = useSettingsState({
    client,
    activeProject,
    managedProjects,
    workspaceFolders,
    initialProjectKey,
    initialScope,
    initialCategory,
    propSlotEntries,
    onProjectsChanged,
    onThemeChange,
    onSettingsChange,
    onProvidersChanged,
    onThemeApplied,
  });

  const handleOpenCategory = useCallback(
    (cat: SettingsCategory) => {
      state.setQuery('');
      state.setSelectedProjectKey(null);
      state.setCategory(cat);
    },
    [state],
  );

  const handleOpenProject = useCallback(
    (projKey: string) => {
      state.setQuery('');
      state.setSelectedProjectKey(projKey);
    },
    [state],
  );

  const handleProvidersChanged = useCallback(() => {
    void state.loadModelOptions();
    state.setModelPickerRefreshToken((n) => n + 1);
    onProvidersChanged?.();
  }, [onProvidersChanged, state]);

  const handleReloadPlugins = useCallback(async () => {
    const pRes = await client
      .call('plugin.list', {})
      .catch(() => ({ plugins: [] as InstalledPluginInfo[] }));
    state.setInstalledPlugins(Array.isArray(pRes) ? pRes : (pRes.plugins ?? []));
  }, [client, state]);

  const settingsScrollRef = useRef<HTMLDivElement>(null);
  const [landmarks, setLandmarks] = useState<ScrollLandmark[]>([]);
  const [activeLandmarkId, setActiveLandmarkId] = useState<string | null>(null);

  useEffect(() => {
    const raf = window.requestAnimationFrame(() => {
      const next = buildHeadingLandmarks(settingsScrollRef.current);
      setLandmarks(next);
      setActiveLandmarkId(resolveActiveLandmarkId(next, settingsScrollRef.current));
    });
    return () => window.cancelAnimationFrame(raf);
  }, [state.category, state.query, state.selectedProject, state.scope]);

  return (
    <div className="flex h-full min-h-0">
      <SettingsRail
        onBack={onBack}
        query={state.query}
        onQueryChange={state.setQuery}
        category={state.category}
        selectedProjectKey={state.selectedProjectKey}
        sidebarProjects={state.sidebarProjects}
        archivedCount={archivedThreads.length}
        onSelectCategory={handleOpenCategory}
        onSelectProject={handleOpenProject}
        onCreateProject={() => void state.createSidebarProject()}
        onRunDoctor={() => void state.runDoctor()}
      />

      <main className="flex min-w-0 flex-1 flex-col bg-surface-container-lowest">
        <header className="app-drag flex h-12 shrink-0 items-center justify-end border-b border-hairline pl-inset-xl pr-2">
          <WindowControls />
        </header>

        <ScrollArea
          axis="y"
          noEndClearance
          viewportRef={settingsScrollRef}
          landmarks={landmarks}
          activeLandmarkId={activeLandmarkId}
          onScroll={() => {
            const next = resolveActiveLandmarkId(landmarks, settingsScrollRef.current);
            setActiveLandmarkId((prev) => (prev === next ? prev : next));
          }}
          className="flex min-h-0 flex-1 flex-col"
          viewportClassName="min-h-0 flex-1"
        >
          <div
            className={`mx-auto flex w-full flex-col gap-rel-section px-inset-2xl pb-inset-2xl pt-inset-xs ${
              state.category === 'appearance' ? 'max-w-5xl' : 'max-w-4xl'
            }`}
          >
            {state.query ? (
              <SearchResults
                query={state.query}
                results={state.results}
                sectionHits={state.sectionSearchHits}
                projectHits={state.projectSearchHits}
                pluginHits={state.pluginSearchHits}
                client={client}
                modelPickerRefreshToken={state.modelPickerRefreshToken}
                values={state.values}
                onChange={state.setValue}
                onClear={() => state.setQuery('')}
                scope={state.scope}
                onScope={state.setScope}
                onNotice={state.setNotice}
                resolveOptions={state.resolveSettingOptions}
                onOpenCategory={handleOpenCategory}
                onOpenProject={handleOpenProject}
                restartingServer={restartingServer}
                onRestartServer={onRestartServer}
              />
            ) : state.selectedProject ? (
              <ProjectSettingsPanel
                client={client}
                project={state.selectedProject}
                onProjectMutated={async (nextProjectId) => {
                  await onProjectsChanged?.();
                  if (nextProjectId) state.setSelectedProjectKey(`proj:${nextProjectId}`);
                }}
                onDeleted={async () => {
                  await onProjectsChanged?.();
                  state.setSelectedProjectKey(null);
                }}
              />
            ) : (
              <div
                key={`cat:${state.category}`}
                className="tobi-view-in flex flex-col gap-gutter-lg"
              >
                <SettingsCategoryHeader
                  category={state.category}
                  scope={state.scope}
                  onScopeChange={state.setScope}
                  projects={projects}
                  activeProject={activeProject}
                  onProjectChange={onProjectChange}
                />

                <SettingsNoticeBanner
                  notice={state.notice}
                  needsRestart={state.noticeNeedsRestart}
                  restartingServer={restartingServer}
                  transportStatus={transportStatus}
                  onRestartServer={onRestartServer}
                  onDismiss={() => {
                    state.setNotice(null);
                    state.setNoticeNeedsRestart(false);
                  }}
                />

                <SettingsCategoryContent
                  client={client}
                  category={state.category}
                  scope={state.scope}
                  values={state.values}
                  grouped={state.grouped}
                  modelPickerRefreshToken={state.modelPickerRefreshToken}
                  providerRefreshToken={state.providerRefreshToken}
                  pluginThemes={state.pluginThemes}
                  onRefreshThemes={state.refreshPluginThemes}
                  selectedThemeId={state.selectedThemeId}
                  installedPlugins={state.installedPlugins}
                  slotEntries={state.slotEntries}
                  settingsSectionEntries={state.settingsSectionEntries}
                  slotConflicts={slotConflicts}
                  transportStatus={transportStatus}
                  restartingServer={restartingServer}
                  doctor={state.doctor}
                  doctorBusy={state.doctorBusy}
                  archivedThreads={archivedThreads}
                  workspaceFolders={workspaceFolders}
                  resolveSettingOptions={state.resolveSettingOptions}
                  onSetValue={state.setValue}
                  onSelectThemeId={state.setSelectedThemeId}
                  onThemeChange={onThemeChange}
                  onThemeApplied={onThemeApplied}
                  onNotice={state.setNotice}
                  onProvidersChanged={handleProvidersChanged}
                  initialProviderName={initialProviderName}
                  onOpenProviderPlugins={onOpenProviderPlugins}
                  onOpenPluginDetail={onOpenPluginDetail}
                  onReloadPlugins={handleReloadPlugins}
                  onRestartServer={onRestartServer}
                  onRunDoctor={() => void state.runDoctor()}
                  onExportDiagnostics={state.exportDiagnostics}
                  onResetSettings={state.resetSettings}
                  onOpenArchivedThread={onOpenArchivedThread}
                  onUnarchiveThread={onUnarchiveThread}
                  onDeleteThread={onDeleteThread}
                  onRestoreAllArchived={onRestoreAllArchived}
                  onDeleteAllArchived={onDeleteAllArchived}
                />
              </div>
            )}
          </div>
        </ScrollArea>
      </main>
    </div>
  );
});
