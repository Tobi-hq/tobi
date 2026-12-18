/**
 * Bootstrapping, RPC catalog refreshers, settings/theme sync, and approval
 * notification lifecycle hook for `App.tsx`.
 */
import { useCallback, useEffect, useRef, type Dispatch, type MutableRefObject, type SetStateAction } from 'react';
import type { ConnectOptions, TobiRpcClient, TransportStatus } from '../../../rpc/client';
import type {
  PendingApproval,
  PluginUiViewDescriptor,
  ProjectSummary,
  ProviderSummary,
  SandboxBackendInfo,
  SlotConflict,
  ThreadSummary,
} from '../../../rpc/protocol';
import { resolveLocaleFromSetting, useI18n } from '../../i18n';
import { APP_CHANNEL, APP_VERSION } from '../../appVersion';
import { resolveCodeFontStack, resolveUiFontStack } from '../../state/fonts';
import { loadKeybindings, mergeKeybindings, persistKeybindings, type KeybindingMap } from '../../state/keybindings';
import { applyPluginThemeById, loadThemeSnapshot, saveThemeSnapshot } from '../../state/theme';
import type { SecurityTier } from '../Composer';
import type { NavView } from '../LeftRail';
import { loadLocalDisabledProviders } from '../providers/providerHelpers';
import { loadLocalSettings, persistLocalSettings, pullSettings, type SettingValue } from '../settings/model';
import { maybeSendSystemNotification, useFeedback } from '../ui';
import { ONBOARDED_KEY, mergeRecentWorkspaces, themeFromSetting, tierFromSetting, type Theme } from './storage';

export interface UseAppBootstrapParams {
  client: TobiRpcClient;
  initialSettings: Record<string, SettingValue>;
  activeThreadIdRef: MutableRefObject<string | null>;
  selectedProviderRef: MutableRefObject<string | undefined>;
  transportStatus: TransportStatus;
  theme: Theme;
  view: NavView;
  onboarded: boolean | null;
  pending: PendingApproval[];
  setLocale: (loc: 'en' | 'zh') => void;
  setTheme: Dispatch<SetStateAction<Theme>>;
  setVimMode: Dispatch<SetStateAction<boolean>>;
  setSendShortcut: Dispatch<SetStateAction<'enter' | 'ctrl-enter'>>;
  setInspectorKeepAliveLimit: Dispatch<SetStateAction<number>>;
  setTier: Dispatch<SetStateAction<SecurityTier>>;
  setLlmAutoApprove: Dispatch<SetStateAction<boolean>>;
  setApproverModelLabel: Dispatch<SetStateAction<string>>;
  setConnecting: Dispatch<SetStateAction<boolean>>;
  setTransportStatus: Dispatch<SetStateAction<TransportStatus>>;
  setBanner: Dispatch<SetStateAction<string | null>>;
  setConnectionError: Dispatch<SetStateAction<string | null>>;
  setRecentThreads: Dispatch<SetStateAction<ThreadSummary[]>>;
  setRecentWorkspaces: Dispatch<SetStateAction<string[]>>;
  setProviders: Dispatch<SetStateAction<ProviderSummary[]>>;
  setSelectedProvider: Dispatch<SetStateAction<string | undefined>>;
  setSelectedModel: Dispatch<SetStateAction<string | undefined>>;
  setManagedProjects: Dispatch<SetStateAction<ProjectSummary[]>>;
  setSandboxBackends: Dispatch<SetStateAction<SandboxBackendInfo[]>>;
  setSlotEntries: Dispatch<SetStateAction<PluginUiViewDescriptor[]>>;
  setSlotConflicts: Dispatch<SetStateAction<SlotConflict[]>>;
  setSelectedSandboxBackend: Dispatch<SetStateAction<string | undefined>>;
  setKeybindings: Dispatch<SetStateAction<KeybindingMap>>;
  setOnboarded: Dispatch<SetStateAction<boolean | null>>;
  setView: Dispatch<SetStateAction<NavView>>;
}

/** Manage app bootstrap, RPC discovery refreshers, theme/font vars, and OS notifications. */
export function useAppBootstrap({
  client,
  initialSettings,
  activeThreadIdRef,
  selectedProviderRef,
  transportStatus,
  theme,
  view,
  onboarded,
  pending,
  setLocale,
  setTheme,
  setVimMode,
  setSendShortcut,
  setInspectorKeepAliveLimit,
  setTier,
  setLlmAutoApprove,
  setApproverModelLabel,
  setConnecting,
  setTransportStatus,
  setBanner,
  setConnectionError,
  setRecentThreads,
  setRecentWorkspaces,
  setProviders,
  setSelectedProvider,
  setSelectedModel,
  setManagedProjects,
  setSandboxBackends,
  setSlotEntries,
  setSlotConflicts,
  setSelectedSandboxBackend,
  setKeybindings,
  setOnboarded,
  setView,
}: UseAppBootstrapParams) {
  const { t } = useI18n();
  const { toast, notify, resolveNotification } = useFeedback();

  const applySettingsValues = useCallback(
    (vals: Record<string, SettingValue>) => {
      const pluginThemeId = typeof vals['ui.theme_id'] === 'string' ? vals['ui.theme_id'].trim() : '';
      if (!pluginThemeId) setTheme(themeFromSetting(vals['ui.theme']));
      if (vals['ui.language'] !== undefined) setLocale(resolveLocaleFromSetting(vals['ui.language']));
      setVimMode(Boolean(vals['keyboard.vim']));
      setSendShortcut(vals['keyboard.send_shortcut'] === 'Ctrl + Enter' ? 'ctrl-enter' : 'enter');
      const rawKeepAlive = Number(vals['ui.inspector_keep_alive_limit'] ?? 6);
      if (Number.isFinite(rawKeepAlive)) {
        setInspectorKeepAliveLimit(Math.min(24, Math.max(1, Math.round(rawKeepAlive))));
      }
      if (!activeThreadIdRef.current) {
        setTier(tierFromSetting(vals['security.default_tier']));
        setLlmAutoApprove(Boolean(vals['security.llm_auto_approve']));
      }
      const rawApprover =
        typeof vals['models.approver'] === 'string' ? vals['models.approver'].trim() : '';
      setApproverModelLabel(rawApprover && rawApprover !== 'Inherit default' ? rawApprover : '');
      const fontSize = Number(vals['ui.font_size'] ?? 14);
      if (Number.isFinite(fontSize) && fontSize >= 12 && fontSize <= 18) {
        document.documentElement.style.setProperty('--ui-font-size', `${fontSize}px`);
        document.documentElement.style.setProperty('--ui-font-scale', String(fontSize / 14));
      }
      const uiFont = typeof vals['ui.font_family'] === 'string' ? vals['ui.font_family'] : '';
      document.documentElement.style.setProperty('--ui-font-family', resolveUiFontStack(uiFont));
      const codeFont = typeof vals['ui.code_font'] === 'string' ? vals['ui.code_font'] : '';
      document.documentElement.style.setProperty('--ui-code-font', resolveCodeFontStack(codeFont));
    },
    [
      activeThreadIdRef,
      setApproverModelLabel,
      setLlmAutoApprove,
      setLocale,
      setSendShortcut,
      setInspectorKeepAliveLimit,
      setTheme,
      setTier,
      setVimMode,
    ],
  );

  useEffect(() => {
    applySettingsValues(initialSettings);
  }, [applySettingsValues, initialSettings]);

  useEffect(() => {
    const root = document.documentElement;
    const apply = (mode: Theme) => {
      const dark =
        mode === 'dark' || (mode === 'system' && window.matchMedia?.('(prefers-color-scheme: dark)').matches);
      root.classList.toggle('dark', Boolean(dark));
      const snap = loadThemeSnapshot();
      if (!snap?.themeId) {
        saveThemeSnapshot({
          themeId: null,
          appearance: dark ? 'dark' : 'light',
          tokens: snap?.tokens ?? {},
        });
      }
    };
    apply(theme);
    if (theme !== 'system') return undefined;
    const mq = window.matchMedia?.('(prefers-color-scheme: dark)');
    const onChange = () => apply('system');
    mq?.addEventListener?.('change', onChange);
    return () => mq?.removeEventListener?.('change', onChange);
  }, [theme]);

  const refreshRecentThreads = useCallback(async () => {
    try {
      const res = await client.call('thread.list', { limit: 30 });
      const list = Array.isArray(res.threads) ? res.threads : [];
      setRecentThreads(list);
      setRecentWorkspaces((prev) => mergeRecentWorkspaces(prev, list.map((th) => th.workspace_root)));
    } catch {
      /* ignore list failures */
    }
  }, [client, setRecentThreads, setRecentWorkspaces]);

  const refreshProviders = useCallback(async () => {
    try {
      const res = await client.call('provider.list', {});
      const disabledSet = new Set<string>([
        ...(res.disabled_providers ?? []),
        ...loadLocalDisabledProviders(),
        ...res.providers.filter((p) => p.disabled).map((p) => p.name),
      ]);
      const enabledProviders = res.providers.filter((p) => !disabledSet.has(p.name));
      setProviders(enabledProviders);
      const validNames = new Set(enabledProviders.map((p) => p.name));
      const prevProvider = selectedProviderRef.current;
      const prevRemoved = Boolean(prevProvider && !validNames.has(prevProvider));
      const effectiveDefault =
        res.default_provider && validNames.has(res.default_provider) ? res.default_provider : undefined;
      const fallbackProv = effectiveDefault ?? enabledProviders[0]?.name ?? undefined;
      const fallbackProvObj =
        enabledProviders.find((p) => p.name === fallbackProv) ??
        enabledProviders.find((p) => p.is_default) ??
        enabledProviders[0];
      const fallbackModel =
        (effectiveDefault ? res.default_model : undefined) ||
        fallbackProvObj?.default_model ||
        undefined;

      setSelectedProvider((prev) => (prev && validNames.has(prev) ? prev : fallbackProv));
      setSelectedModel((prev) => (prev && !prevRemoved ? prev : fallbackModel));
    } catch {
      /* ignore provider list failures */
    }
  }, [client, selectedProviderRef, setProviders, setSelectedModel, setSelectedProvider]);

  const refreshProjects = useCallback(async () => {
    try {
      const res = await client.call('project.list', {});
      setManagedProjects(Array.isArray(res.projects) ? res.projects : []);
    } catch {
      /* ignore if project.list is unavailable */
    }
  }, [client, setManagedProjects]);

  const refreshExtensions = useCallback(async () => {
    try {
      const tid = activeThreadIdRef.current;
      const [sbRes, uiRes] = await Promise.all([
        client.call('sandbox.backend.list', {}).catch(() => ({ backends: [] as SandboxBackendInfo[] })),
        client
          .call('plugin.ui.list', tid ? { thread_id: tid } : {})
          .catch(() => ({ views: [] as PluginUiViewDescriptor[], entries: [], conflicts: [] })),
      ]);
      const backends = Array.isArray(sbRes.backends) ? sbRes.backends : [];
      const rawEntries =
        Array.isArray(uiRes.entries) && uiRes.entries.length > 0
          ? uiRes.entries
          : Array.isArray(uiRes.views)
            ? uiRes.views
            : [];
      setSandboxBackends(backends);
      setSlotEntries(rawEntries);
      setSlotConflicts(Array.isArray(uiRes.conflicts) ? uiRes.conflicts : []);
      setSelectedSandboxBackend((prev) =>
        prev && !backends.some((b) => b.backend_id === prev && b.configured) ? undefined : prev,
      );
    } catch {
      /* ignore extension discovery errors */
    }
  }, [activeThreadIdRef, client, setSandboxBackends, setSelectedSandboxBackend, setSlotConflicts, setSlotEntries]);

  const ensureConnected = useCallback(
    async (options?: ConnectOptions): Promise<boolean> => {
      setConnecting(true);
      try {
        const st = options ? await window.tobi.connect(options) : await window.tobi.getStatus();
        const finalStatus = st.connected || options ? st : await window.tobi.connect({});
        setTransportStatus(finalStatus);
        if (!finalStatus.connected) {
          setBanner(`Could not reach tobi-app-server: ${finalStatus.error ?? 'transport not connected'}`);
          return false;
        }
        setBanner(null);
        await Promise.all([refreshRecentThreads(), refreshProjects(), refreshProviders(), refreshExtensions()]);
        const pulled = await pullSettings(client, 'user');
        applySettingsValues(pulled);
        const activeThemeId =
          typeof pulled['ui.theme_id'] === 'string' && pulled['ui.theme_id'].trim()
            ? pulled['ui.theme_id'].trim()
            : null;
        await applyPluginThemeById(client, activeThemeId, setTheme).catch(() => undefined);
        try {
          const kbRes = await client.call('config.get', { key: 'keybindings', scope: 'user' });
          if (kbRes?.value && typeof kbRes.value === 'object' && !Array.isArray(kbRes.value)) {
            const merged = mergeKeybindings(kbRes.value);
            setKeybindings(merged);
            persistKeybindings(merged);
          }
        } catch {
          /* ignore keybindings sync errors */
        }
        return true;
      } catch (e) {
        const msg = e instanceof Error ? e.message : String(e);
        setTransportStatus({ connected: false, error: msg });
        setBanner(`Could not reach tobi-app-server: ${msg}`);
        return false;
      } finally {
        setConnecting(false);
      }
    },
    [
      applySettingsValues,
      client,
      refreshExtensions,
      refreshProjects,
      refreshProviders,
      refreshRecentThreads,
      setBanner,
      setConnecting,
      setKeybindings,
      setTheme,
      setTransportStatus,
    ],
  );

  const handleZoom = useCallback(
    (action: 'in' | 'out' | 'reset') => {
      const current = loadLocalSettings();
      const curSize = Number(current['ui.font_size'] ?? 14);
      const safeCur = Number.isFinite(curSize) ? curSize : 14;
      const nextSize =
        action === 'reset' ? 14 : Math.max(12, Math.min(18, safeCur + (action === 'in' ? 1 : -1)));
      const updated = { ...current, 'ui.font_size': nextSize };
      persistLocalSettings(updated);
      applySettingsValues(updated);
    },
    [applySettingsValues],
  );

  const handleCheckUpdates = useCallback(() => {
    const checker = window.tobi?.checkForUpdates;
    if (!checker) {
      toast(t('appMenu.noReleases', { version: APP_VERSION, channel: APP_CHANNEL }), { tone: 'info' });
      return;
    }
    toast(t('appMenu.checkingUpdates'), { id: 'tobi-update-check', tone: 'info', durationMs: 4000 });
    void checker({ currentVersion: APP_VERSION, channel: APP_CHANNEL }).then((res) => {
      if (res.status === 'update_available' && res.latestVersion) {
        const releaseUrl = res.releaseUrl;
        toast(
          t('appMenu.updateAvailable', { latest: res.latestVersion, version: res.currentVersion }),
          {
            id: 'tobi-update-check',
            tone: 'info',
            kind: releaseUrl ? 'action' : 'status',
            durationMs: 10_000,
            action: releaseUrl
              ? {
                  label: t('appMenu.viewRelease'),
                  onClick: () => void window.tobi?.openExternal?.(releaseUrl),
                }
              : undefined,
          },
        );
        return;
      }
      if (res.status === 'up_to_date') {
        toast(t('appMenu.upToDate', { version: res.currentVersion }), {
          id: 'tobi-update-check',
          tone: 'success',
        });
        return;
      }
      if (res.status === 'no_releases') {
        toast(t('appMenu.noReleases', { version: res.currentVersion, channel: res.channel }), {
          id: 'tobi-update-check',
          tone: 'info',
        });
        return;
      }
      toast(t('appMenu.updateCheckFailed'), { id: 'tobi-update-check', tone: 'error' });
    });
  }, [t, toast]);

  const notifiedApprovalIdsRef = useRef<Set<string>>(new Set());
  useEffect(() => {
    const activeIds = new Set(pending.map((p) => p.approval_id));
    for (const prevId of Array.from(notifiedApprovalIdsRef.current)) {
      if (!activeIds.has(prevId)) {
        notifiedApprovalIdsRef.current.delete(prevId);
        resolveNotification(`approval:${prevId}`);
      }
    }
    const offThreadOrBlurred =
      view !== 'conversation' ||
      (typeof document !== 'undefined' && (document.hidden || !document.hasFocus()));
    if (!offThreadOrBlurred) return;
    for (const ap of pending) {
      if (notifiedApprovalIdsRef.current.has(ap.approval_id)) continue;
      notifiedApprovalIdsRef.current.add(ap.approval_id);
      const title = t('notifications.approvalTitle');
      const body = ap.reason || ap.tool_name || t('notifications.approvalBody');
      notify({
        id: `approval:${ap.approval_id}`,
        title,
        body,
        icon: 'shield',
        tone: 'warning',
        requiresDecision: true,
        actions: [{ label: t('notifications.approvalAction'), primary: true, onClick: () => setView('conversation') }],
      });
      maybeSendSystemNotification(title, body, `approval:${ap.approval_id}`);
    }
  }, [notify, pending, resolveNotification, setView, t, view]);

  useEffect(() => {
    if (transportStatus.connected) {
      setConnectionError(null);
      resolveNotification('backend-disconnected');
    }
  }, [resolveNotification, setConnectionError, transportStatus.connected]);

  useEffect(() => {
    if (onboarded !== null || typeof window === 'undefined' || !window.tobi) return;
    let active = true;
    void (async () => {
      try {
        const [threads, cfg] = await Promise.all([
          client.call('thread.list', { limit: 1 }).catch(() => ({ threads: [] as ThreadSummary[] })),
          client.call('config.get', { scope: 'user' }).catch(() => ({}) as Record<string, unknown>),
        ]);
        if (!active) return;
        const hasThreads = Array.isArray(threads.threads) && threads.threads.length > 0;
        const hasConfig = cfg && Object.keys(cfg).length > 0;
        const decided = hasThreads || hasConfig;
        if (decided) {
          try {
            window.localStorage.setItem(ONBOARDED_KEY, '1');
          } catch {
            /* ignore */
          }
        }
        setOnboarded(decided);
      } catch {
        if (active) setOnboarded(false);
      }
    })();
    return () => {
      active = false;
    };
  }, [client, onboarded, setOnboarded]);

  useEffect(() => {
    const sync = () => setKeybindings(loadKeybindings());
    window.addEventListener('tobi:keybindings-changed', sync);
    return () => window.removeEventListener('tobi:keybindings-changed', sync);
  }, [setKeybindings]);

  return {
    applySettingsValues,
    refreshRecentThreads,
    refreshProviders,
    refreshProjects,
    refreshExtensions,
    ensureConnected,
    handleZoom,
    handleCheckUpdates,
  };
}
