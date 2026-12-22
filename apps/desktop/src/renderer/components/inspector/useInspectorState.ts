/**
 * useInspectorState — manages Inspector workbench tab lifecycle, tab
 * requests, diff parsing, and active-tab refresh coordination.
 */
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import type { PluginUiViewDescriptor } from '../../../rpc/protocol';
import type { TobiRpcClient } from '../../../rpc/client';
import { useI18n } from '../../i18n';
import type { SideQuestionRequest } from '../SideQuestionPane';
import { useFeedback } from '../ui';
import { PLAN_DOC_PATH } from './FilesPanes';
import { parseUnifiedDiff } from './diffParser';
import {
  TOOL_CATALOG,
  type InspectorTabRequest,
  type TabKind,
  type WorkbenchTab,
} from './inspectorTypes';
import { useInspectorLoaders } from './useInspectorLoaders';

export interface UseInspectorStateParams {
  open: boolean;
  client: TobiRpcClient;
  threadId: string;
  refreshToken?: number;
  tabRequest?: InspectorTabRequest | null;
  onClose?: () => void;
}

/** Manage Inspector workbench tabs, RPC data caches, and tab navigation requests. */
export function useInspectorState({
  open,
  client,
  threadId,
  refreshToken,
  tabRequest,
  onClose,
}: UseInspectorStateParams) {
  const { t } = useI18n();
  const { toast } = useFeedback();

  const [tabs, setTabs] = useState<WorkbenchTab[]>(() => [
    { id: 'launcher-0', kind: 'launcher', title: t('workbench.newTab') },
  ]);
  const [activeTabId, setActiveTabId] = useState<string | null>('launcher-0');
  const seqRef = useRef(1);
  const [copiedFile, setCopiedFile] = useState<string | null>(null);
  const [browserDraft, setBrowserDraft] = useState('http://localhost:5173');
  const [browserUrl, setBrowserUrl] = useState('http://localhost:5173');
  const [browserNonce, setBrowserNonce] = useState(0);
  const [btwRequest, setBtwRequest] = useState<SideQuestionRequest | null>(null);
  const [pluginRefreshSeq, setPluginRefreshSeq] = useState(0);
  const [tasksRefreshSeq, setTasksRefreshSeq] = useState(0);

  const activeTab = useMemo(
    () => tabs.find((tab) => tab.id === activeTabId) ?? null,
    [activeTabId, tabs],
  );

  const loaders = useInspectorLoaders({
    open,
    client,
    threadId,
    activeTab,
    refreshToken,
  });

  useEffect(() => {
    if (open && tabs.length === 0) {
      const id = `launcher-${seqRef.current++}`;
      setTabs([{ id, kind: 'launcher', title: t('workbench.newTab') }]);
      setActiveTabId(id);
    }
  }, [open, t, tabs.length]);

  const openLauncherTab = useCallback(() => {
    const existing = tabs.find((tab) => tab.kind === 'launcher');
    if (existing) {
      setActiveTabId(existing.id);
      return;
    }
    const id = `launcher-${seqRef.current++}`;
    setTabs((prev) => [...prev, { id, kind: 'launcher', title: t('workbench.newTab') }]);
    setActiveTabId(id);
  }, [t, tabs]);

  const openOrFocusTool = useCallback(
    (
      kind: Exclude<TabKind, 'launcher' | 'file' | 'plugin_view'>,
      options?: { allowMultiple?: boolean },
    ) => {
      const launcherId = activeTab?.kind === 'launcher' ? activeTab.id : null;
      const allowMultiple = options?.allowMultiple ?? (kind === 'browser' || kind === 'terminal');
      if (!allowMultiple) {
        const existing = tabs.find((tab) => tab.kind === kind);
        if (existing) {
          if (launcherId) setTabs((prev) => prev.filter((tab) => tab.id !== launcherId));
          setActiveTabId(existing.id);
          return;
        }
      }
      const meta = TOOL_CATALOG.find((item) => item.kind === kind)!;
      const id = `${kind}-${seqRef.current++}`;
      const newTab: WorkbenchTab = { id, kind, title: t(meta.titleKey) };
      setTabs((prev) =>
        launcherId ? prev.map((tab) => (tab.id === launcherId ? newTab : tab)) : [...prev, newTab],
      );
      setActiveTabId(id);
    },
    [activeTab?.id, activeTab?.kind, t, tabs],
  );

  const openPluginViewTab = useCallback(
    (view: PluginUiViewDescriptor) => {
      const launcherId = activeTab?.kind === 'launcher' ? activeTab.id : null;
      const existing = tabs.find(
        (tab) =>
          tab.kind === 'plugin_view' &&
          tab.pluginView?.plugin_id === view.plugin_id &&
          tab.pluginView?.view_id === view.view_id,
      );
      if (existing) {
        if (launcherId) setTabs((prev) => prev.filter((tab) => tab.id !== launcherId));
        setActiveTabId(existing.id);
        return;
      }
      const id = `plugin-view-${seqRef.current++}`;
      const newTab: WorkbenchTab = {
        id,
        kind: 'plugin_view',
        title: view.title || view.view_id,
        pluginView: view,
      };
      setTabs((prev) =>
        launcherId ? prev.map((tab) => (tab.id === launcherId ? newTab : tab)) : [...prev, newTab],
      );
      setActiveTabId(id);
    },
    [activeTab?.id, activeTab?.kind, tabs],
  );

  const selectExplorerFile = useCallback(
    (targetPath: string) => {
      loaders.setSelectedExplorerFile(targetPath);
      if (targetPath !== PLAN_DOC_PATH && !loaders.fileCache[targetPath]) {
        void loaders.loadFileContent(targetPath);
      }
    },
    [loaders],
  );

  const openFileInExplorer = useCallback(
    (targetPath: string) => {
      openOrFocusTool('files', { allowMultiple: false });
      loaders.setSelectedExplorerFile(targetPath);
      if (targetPath !== PLAN_DOC_PATH) void loaders.loadFileContent(targetPath);
      if (loaders.entries.length === 0) void loaders.loadFiles();
    },
    [loaders, openOrFocusTool],
  );

  const openUrlInBrowser = useCallback(
    (url: string) => {
      const trimmed = url.trim();
      if (!trimmed) return;
      setBrowserDraft(trimmed);
      setBrowserUrl(trimmed);
      setBrowserNonce((n) => n + 1);
      openOrFocusTool('browser', { allowMultiple: false });
    },
    [openOrFocusTool],
  );

  const lastHandledNonceRef = useRef(0);

  useEffect(() => {
    if (!tabRequest || !tabRequest.nonce) return;
    if (tabRequest.nonce <= lastHandledNonceRef.current) return;
    lastHandledNonceRef.current = tabRequest.nonce;
    if (tabRequest.kind === 'launcher') {
      openLauncherTab();
      return;
    }
    if (tabRequest.kind === 'plan') {
      openFileInExplorer(PLAN_DOC_PATH);
      return;
    }
    if (tabRequest.kind === 'widget') {
      openOrFocusTool('widget', { allowMultiple: false });
      return;
    }
    if (tabRequest.kind === 'files' || tabRequest.kind === 'file') {
      if (tabRequest.filePath) openFileInExplorer(tabRequest.filePath);
      else openOrFocusTool('files', { allowMultiple: false });
      return;
    }
    if (tabRequest.kind === 'next_tab' || tabRequest.kind === 'prev_tab') {
      if (tabs.length > 1) {
        const curIdx = tabs.findIndex((tab) => tab.id === activeTabId);
        const delta = tabRequest.kind === 'next_tab' ? 1 : -1;
        const baseIdx = curIdx >= 0 ? curIdx : 0;
        setActiveTabId(tabs[(baseIdx + delta + tabs.length) % tabs.length].id);
      } else if (tabs.length === 1) {
        setActiveTabId(tabs[0].id);
      } else {
        openLauncherTab();
      }
      return;
    }
    if (tabRequest.kind === 'terminal') {
      openOrFocusTool('terminal', { allowMultiple: false });
      return;
    }
    openOrFocusTool(tabRequest.kind, { allowMultiple: false });
    if (tabRequest.kind === 'review') {
      if (tabRequest.reviewTurn) {
        const rt = tabRequest.reviewTurn;
        loaders.setReviewScope('turn');
        loaders.setReviewTurnFilter(rt);
        if (rt.focusFile) {
          loaders.setSelectedDiffFile(rt.focusFile);
          loaders.setFocusDiffFile({ path: rt.focusFile, nonce: tabRequest.nonce });
        }
        void loaders.loadDiff({ scope: 'turn', turnFilter: rt });
      } else {
        void loaders.loadDiff();
      }
    }
    if (tabRequest.kind === 'btw') {
      setBtwRequest({
        prefill: tabRequest.prefill,
        autoSubmit: tabRequest.autoSubmit,
        nonce: tabRequest.nonce,
      });
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [tabRequest?.nonce]);

  const closeTab = useCallback(
    (id: string) => {
      const idx = tabs.findIndex((tab) => tab.id === id);
      if (idx < 0) return;
      const next = tabs.filter((tab) => tab.id !== id);
      if (next.length === 0) {
        setTabs([]);
        setActiveTabId(null);
        onClose?.();
        return;
      }
      setTabs(next);
      if (activeTabId === id) {
        const neighbor = next[idx] ?? next[idx - 1] ?? null;
        setActiveTabId(neighbor?.id ?? null);
      }
    },
    [activeTabId, onClose, tabs],
  );

  const refreshActiveTab = useCallback(async () => {
    if (!activeTab) return;
    if (activeTab.kind === 'review') await loaders.loadDiff();
    else if (activeTab.kind === 'files') {
      await loaders.loadFiles();
      if (loaders.selectedExplorerFile && loaders.selectedExplorerFile !== PLAN_DOC_PATH) {
        await loaders.loadFileContent(loaders.selectedExplorerFile);
      }
    } else if (activeTab.kind === 'file' && activeTab.filePath) {
      await loaders.loadFileContent(activeTab.filePath);
    } else if (activeTab.kind === 'plugins' || activeTab.kind === 'sandbox') {
      await loaders.loadPlugins();
    } else if (
      activeTab.kind === 'tasks' ||
      activeTab.kind === 'swarm' ||
      activeTab.kind === 'context'
    ) {
      setTasksRefreshSeq((n) => n + 1);
    } else if (activeTab.kind === 'browser') setBrowserNonce((n) => n + 1);
    else if (activeTab.kind === 'plugin_view') setPluginRefreshSeq((n) => n + 1);
    toast(t('common.refreshed'));
  }, [activeTab, loaders, t, toast]);

  const files = useMemo(
    () => (open || activeTab?.kind === 'review' ? parseUnifiedDiff(loaders.diff?.diff ?? '') : []),
    [activeTab?.kind, loaders.diff, open],
  );
  const current = useMemo(
    () => files.find((f) => f.path === loaders.selectedDiffFile) ?? files[0] ?? null,
    [files, loaders.selectedDiffFile],
  );

  return {
    ...loaders,
    tabs,
    setTabs,
    activeTab,
    setActiveTabId,
    copiedFile,
    setCopiedFile,
    browserDraft,
    setBrowserDraft,
    browserUrl,
    setBrowserUrl,
    browserNonce,
    setBrowserNonce,
    btwRequest,
    pluginRefreshSeq,
    tasksRefreshSeq,
    files,
    current,
    openLauncherTab,
    openOrFocusTool,
    openPluginViewTab,
    selectExplorerFile,
    openFileInExplorer,
    openUrlInBrowser,
    closeTab,
    refreshActiveTab,
  };
}
