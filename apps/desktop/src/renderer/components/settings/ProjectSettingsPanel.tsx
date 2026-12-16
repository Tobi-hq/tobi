/**
 * ProjectSettingsPanel — Antigravity-style multi-root project management
 * (editable name, primary folder switching, add/remove folders, readonly
 * toggles, and real-time static-prefix token budget breakdown).
 */
import { memo, useCallback, useEffect, useState } from 'react';
import type { TobiRpcClient } from '../../../rpc/client';
import type {
  ProjectContextBudgetResult,
  ProjectFolder,
  ProjectSummary,
} from '../../../rpc/protocol';
import { useI18n } from '../../i18n';
import {
  Button,
  ConfirmDialog,
  IconTipButton,
  OptimisticStatus,
  cx,
  useOptimisticAction,
} from '../ui';
import { ProjectContextBudgetCard, type BudgetSectionId } from './ProjectContextBudgetCard';
import { ProjectFoldersCard } from './ProjectFoldersCard';
import { normFolderKey, type ProjectSettingsItem } from './projectSettingsHelpers';

// ---------------------------------------------------------------------------
// Re-exports & Types
// ---------------------------------------------------------------------------

export { type ProjectSettingsItem } from './projectSettingsHelpers';

export interface ProjectSettingsPanelProps {
  client: TobiRpcClient;
  project: ProjectSettingsItem;
  onProjectMutated: (nextProjectId: string | null) => Promise<void> | void;
  onDeleted: () => Promise<void> | void;
}

// ---------------------------------------------------------------------------
// Primary Export
// ---------------------------------------------------------------------------

/** Multi-root project configuration panel backed by `project.*` JSON-RPC calls. */
export const ProjectSettingsPanel = memo(function ProjectSettingsPanel({
  client,
  project,
  onProjectMutated,
  onDeleted,
}: ProjectSettingsPanelProps) {
  const { t } = useI18n();
  const [editingName, setEditingName] = useState(false);
  const [nameDraft, setNameDraft] = useState(project.name);
  const [displayName, setDisplayName] = useState(project.name);
  const renameAction = useOptimisticAction();
  const [busy, setBusy] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [deleteConfirmOpen, setDeleteConfirmOpen] = useState(false);
  const [manualAddOpen, setManualAddOpen] = useState(false);
  const [manualFolderPath, setManualFolderPath] = useState('');
  const [budget, setBudget] = useState<ProjectContextBudgetResult | null>(null);
  const [budgetBusy, setBudgetBusy] = useState(false);
  const [openSection, setOpenSection] = useState<BudgetSectionId | null>(null);

  useEffect(() => {
    setEditingName(false);
    setNameDraft(project.name);
    setDisplayName(project.name);
    setErrorMsg(null);
    setManualAddOpen(false);
    setManualFolderPath('');
    setOpenSection(null);
  }, [project.key, project.name]);

  const folderSignature = project.folders.map((f) => f.path).join('|');

  const refreshBudget = useCallback(async () => {
    setBudgetBusy(true);
    try {
      const res = await client.call('project.context_budget', {
        project_id: project.projectId ?? undefined,
        folders: project.folders,
        workspace_root: project.legacyRoot ?? project.folders[0]?.path,
      });
      setBudget(res);
    } catch {
      /* ignore if backend unavailable */
    } finally {
      setBudgetBusy(false);
    }
  }, [client, folderSignature, project.folders, project.legacyRoot, project.projectId]);

  useEffect(() => {
    void refreshBudget();
  }, [refreshBudget]);

  const ensurePersisted = async (patch: {
    name?: string;
    folders?: ProjectFolder[];
    primary_path?: string;
  }): Promise<ProjectSummary> => {
    if (!project.projectId) {
      const initialFolders =
        patch.folders ??
        (project.folders.length > 0
          ? project.folders
          : project.legacyRoot
            ? [{ path: project.legacyRoot, is_primary: true, readonly: false }]
            : []);
      const res = await client.call('project.create', {
        name: patch.name ?? project.name,
        folders: initialFolders,
        adopt_workspace_roots: project.legacyRoot ? [project.legacyRoot] : undefined,
      });
      return res.project;
    }
    const res = await client.call('project.update', {
      project_id: project.projectId,
      name: patch.name,
      folders: patch.folders,
      primary_path: patch.primary_path,
    });
    return res.project;
  };

  const commitRename = async () => {
    const clean = nameDraft.trim();
    const prevName = displayName;
    setEditingName(false);
    if (!clean || clean === prevName) {
      setNameDraft(prevName);
      return;
    }
    setErrorMsg(null);
    await renameAction.run({
      apply: () => setDisplayName(clean),
      commit: async () => {
        const updated = await ensurePersisted({ name: clean });
        await onProjectMutated(updated.project_id);
      },
      rollback: () => {
        setDisplayName(prevName);
        setNameDraft(clean);
      },
    });
  };

  const applyFolders = async (nextFolders: ProjectFolder[], primaryPath?: string) => {
    if (nextFolders.length === 0) return;
    setBusy(true);
    setErrorMsg(null);
    try {
      const updated = await ensurePersisted({ folders: nextFolders, primary_path: primaryPath });
      await onProjectMutated(updated.project_id);
    } catch (e) {
      setErrorMsg(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };

  const appendFolderIfNew = async (rawPath: string) => {
    const clean = rawPath.trim();
    if (!clean) return;
    const key = normFolderKey(clean);
    if (project.folders.some((f) => normFolderKey(f.path) === key)) return;
    const next: ProjectFolder[] = [
      ...project.folders,
      { path: clean, is_primary: project.folders.length === 0, readonly: false },
    ];
    await applyFolders(next);
  };

  const handleAddFolder = async () => {
    if (typeof window.tobi?.pickWorkspaceDir === 'function') {
      try {
        const picked = await window.tobi.pickWorkspaceDir();
        if (!picked || !picked.trim()) return;
        await appendFolderIfNew(picked);
        return;
      } catch {
        /* fall back to manual input */
      }
    }
    setManualAddOpen(true);
  };

  const handleManualAdd = async () => {
    const clean = manualFolderPath.trim();
    setManualAddOpen(false);
    setManualFolderPath('');
    if (clean) await appendFolderIfNew(clean);
  };

  const handleSetPrimary = async (folderPath: string) => {
    const targetKey = normFolderKey(folderPath);
    const next = project.folders.map((f) => ({
      ...f,
      is_primary: normFolderKey(f.path) === targetKey,
      readonly: normFolderKey(f.path) === targetKey ? false : Boolean(f.readonly),
    }));
    await applyFolders(next, folderPath);
  };

  const handleToggleReadonly = async (folderPath: string) => {
    const targetKey = normFolderKey(folderPath);
    const next = project.folders.map((f) =>
      normFolderKey(f.path) === targetKey && !f.is_primary ? { ...f, readonly: !f.readonly } : f,
    );
    await applyFolders(next);
  };

  const handleRemoveFolder = async (folderPath: string) => {
    if (project.folders.length <= 1) return;
    const targetKey = normFolderKey(folderPath);
    const filtered = project.folders.filter((f) => normFolderKey(f.path) !== targetKey);
    if (filtered.length > 0 && !filtered.some((f) => f.is_primary)) {
      filtered[0] = { ...filtered[0], is_primary: true, readonly: false };
    }
    await applyFolders(filtered);
  };

  const confirmDeleteProject = async () => {
    setBusy(true);
    setErrorMsg(null);
    try {
      if (project.projectId) {
        await client.call('project.delete', { project_id: project.projectId });
      }
      setDeleteConfirmOpen(false);
      await onDeleted();
    } catch (e) {
      setDeleteConfirmOpen(false);
      setErrorMsg(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="flex flex-col gap-gutter-lg">
      <div className="flex flex-wrap items-start justify-between gap-gutter-md">
        <div className="flex min-w-0 flex-col gap-gutter-2xs">
          {editingName ? (
            <form
              onSubmit={(e) => {
                e.preventDefault();
                void commitRename();
              }}
              className="flex items-center gap-gutter-xs"
            >
              <input
                type="text"
                autoFocus
                value={nameDraft}
                onChange={(e) => setNameDraft(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === 'Escape') {
                    setNameDraft(project.name);
                    setEditingName(false);
                  }
                }}
                onBlur={() => void commitRename()}
                className="rounded border border-primary bg-surface-container-low px-gutter-sm py-1 font-headline text-headline-md text-on-surface focus:outline-none"
              />
              <Button type="submit" size="sm" variant="secondary">
                {t('projectSettings.renameSave')}
              </Button>
            </form>
          ) : (
            <div
              className={cx('flex items-center gap-gutter-xs', renameAction.shaking && 'tobi-shake-error')}
            >
              <h1 className="truncate font-headline text-headline-md text-on-surface">
                {displayName}
              </h1>
              <IconTipButton
                icon="edit"
                label={t('projectSettings.rename')}
                size={15}
                onClick={() => {
                  setNameDraft(displayName);
                  setEditingName(true);
                }}
              />
              <OptimisticStatus
                status={renameAction.status}
                error={renameAction.error}
                onRetry={() => void renameAction.retry()}
              />
            </div>
          )}
          <p className="font-body text-body-sm text-on-surface-variant">
            {t('projectSettings.subtitle')}
          </p>
        </div>

        {project.projectId && (
          <Button
            variant="ghost"
            size="sm"
            icon="delete_outline"
            loading={busy}
            onClick={() => setDeleteConfirmOpen(true)}
            className="text-error hover:bg-error-container/30 hover:text-error"
          >
            {t('projectSettings.deleteProject')}
          </Button>
        )}
      </div>

      {errorMsg && (
        <div className="rounded-md border border-error/40 bg-error-container/20 px-gutter-sm py-gutter-xs font-body text-body-sm text-error">
          {errorMsg}
        </div>
      )}

      <ProjectFoldersCard
        folders={project.folders}
        busy={busy}
        manualAddOpen={manualAddOpen}
        manualFolderPath={manualFolderPath}
        onManualFolderPathChange={setManualFolderPath}
        onManualAddSubmit={() => void handleManualAdd()}
        onManualAddCancel={() => {
          setManualAddOpen(false);
          setManualFolderPath('');
        }}
        onAddFolder={() => void handleAddFolder()}
        onToggleReadonly={(p) => void handleToggleReadonly(p)}
        onSetPrimary={(p) => void handleSetPrimary(p)}
        onRemoveFolder={(p) => void handleRemoveFolder(p)}
      />

      <ProjectContextBudgetCard
        budget={budget}
        budgetBusy={budgetBusy}
        openSection={openSection}
        onToggleSection={(id) => setOpenSection((cur) => (cur === id ? null : id))}
        onRefresh={() => void refreshBudget()}
      />

      <ConfirmDialog
        open={deleteConfirmOpen}
        title={t('projectSettings.deleteTitle')}
        description={t('projectSettings.deleteConfirm', { name: project.name })}
        confirmLabel={t('projectSettings.deleteProject')}
        cancelLabel={t('common.cancel')}
        tone="danger"
        busy={busy}
        onCancel={() => {
          if (!busy) setDeleteConfirmOpen(false);
        }}
        onConfirm={() => void confirmDeleteProject()}
      />
    </div>
  );
});
