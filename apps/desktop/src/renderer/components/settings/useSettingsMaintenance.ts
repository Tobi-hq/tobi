/**
 * useSettingsMaintenance — Doctor Check runner, diagnostics JSON export,
 * factory reset, and sidebar project creation callbacks for `useSettingsState`.
 */
import { useCallback, useState, type Dispatch, type SetStateAction } from 'react';
import type { TobiRpcClient } from '../../../rpc/client';
import { useI18n } from '../../i18n';
import { APP_VERSION } from '../../appVersion';
import { useFeedback } from '../ui';
import {
  DEFAULT_VALUES,
  persistLocalSettings,
  type SettingValue,
  type SettingsCategory,
  type SettingsScope,
} from './model';

// ---------------------------------------------------------------------------
// Types
// ---------------------------------------------------------------------------

export interface UseSettingsMaintenanceOptions {
  client: TobiRpcClient;
  scope: SettingsScope;
  activeProject: string;
  values: Record<string, SettingValue>;
  setValues: Dispatch<SetStateAction<Record<string, SettingValue>>>;
  setQuery: Dispatch<SetStateAction<string>>;
  setSelectedProjectKey: Dispatch<SetStateAction<string | null>>;
  setCategory: Dispatch<SetStateAction<SettingsCategory>>;
  onProjectsChanged?: () => Promise<void> | void;
  onSettingsChange?: (values: Record<string, SettingValue>) => void;
  onThemeChange: (next: 'system' | 'light' | 'dark') => void;
}

// ---------------------------------------------------------------------------
// Hook
// ---------------------------------------------------------------------------

/** Manages Doctor Check, diagnostics export, local reset, and project creation. */
export function useSettingsMaintenance({
  client,
  scope,
  activeProject,
  values,
  setValues,
  setQuery,
  setSelectedProjectKey,
  setCategory,
  onProjectsChanged,
  onSettingsChange,
  onThemeChange,
}: UseSettingsMaintenanceOptions) {
  const { t } = useI18n();
  const { toast, startToastProgress, completeToastProgress, failToastProgress } = useFeedback();
  const [doctor, setDoctor] = useState<Record<string, unknown> | null>(null);
  const [doctorBusy, setDoctorBusy] = useState(false);

  const createSidebarProject = useCallback(async () => {
    if (typeof window.tobi?.pickWorkspaceDir !== 'function') return;
    try {
      const chosen = await window.tobi.pickWorkspaceDir();
      if (!chosen || !chosen.trim()) return;
      const clean = chosen.trim();
      const created = await client.call('project.create', {
        folders: [{ path: clean, is_primary: true, readonly: false }],
        adopt_workspace_roots: [clean],
      });
      await onProjectsChanged?.();
      setQuery('');
      setSelectedProjectKey(`proj:${created.project.project_id}`);
    } catch {
      /* ignore picker/create errors */
    }
  }, [client, onProjectsChanged, setQuery, setSelectedProjectKey]);

  const runDoctor = useCallback(async () => {
    setQuery('');
    setSelectedProjectKey(null);
    setCategory('advanced');
    setDoctorBusy(true);
    const progId = startToastProgress({
      id: 'doctor-check',
      title: 'Doctor Check',
      icon: 'medical_services',
      escalateOnLeave: true,
      onLeaveEscalate: {
        detail: 'View report in Advanced settings',
        onOpen: () => setCategory('advanced'),
      },
    });
    try {
      const res = await client.call('doctor.check', {});
      setDoctor(res);
      completeToastProgress(progId, {
        title: 'Doctor check complete',
        action: { label: t('common.view'), onClick: () => setCategory('advanced') },
      });
    } catch (e) {
      const msg = e instanceof Error ? e.message : String(e);
      setDoctor({ error: msg });
      failToastProgress(progId, {
        title: 'Doctor check failed',
        detail: msg,
        onRetry: () => void runDoctor(),
      });
    } finally {
      setDoctorBusy(false);
    }
  }, [
    client,
    completeToastProgress,
    failToastProgress,
    setCategory,
    setQuery,
    setSelectedProjectKey,
    startToastProgress,
    t,
  ]);

  const resetSettings = useCallback(() => {
    if (!window.confirm('Reset all local desktop settings to factory defaults?')) return;
    const defaults = { ...DEFAULT_VALUES };
    persistLocalSettings(defaults);
    setValues(defaults);
    onSettingsChange?.(defaults);
    onThemeChange('system');
    toast('Settings reset to defaults.', { tone: 'success' });
  }, [onSettingsChange, onThemeChange, setValues, toast]);

  const exportDiagnostics = useCallback(() => {
    const payload = {
      exported_at: new Date().toISOString(),
      app_version: APP_VERSION,
      scope,
      active_project: activeProject,
      settings: values,
      doctor,
    };
    const blob = new Blob([JSON.stringify(payload, null, 2)], { type: 'application/json' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = `tobi-diagnostics-${Date.now()}.json`;
    a.click();
    URL.revokeObjectURL(url);
    toast(t('palette.diagnosticsExported'), { tone: 'success' });
  }, [activeProject, doctor, scope, t, toast, values]);

  return {
    doctor,
    doctorBusy,
    createSidebarProject,
    runDoctor,
    resetSettings,
    exportDiagnostics,
  };
}
