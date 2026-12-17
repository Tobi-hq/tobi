/**
 * ProviderOAuthSection — adaptive OAuth PKCE (loopback + manual fallback),
 * Device Code polling, External CLI status, and signed-in account controls
 * for plugin-registered model providers.
 */
import { memo, useCallback, useEffect, useRef, useState } from 'react';
import type { TobiRpcClient } from '../../../rpc/client';
import type {
  ProviderAuthMode,
  ProviderAuthStartResult,
} from '../../../rpc/protocol';
import { useI18n, type MsgKey } from '../../i18n';
import { Button, ConfirmDialog, Icon, Segmented, Tag, useFeedback } from '../ui';
import type { ProviderEntry } from './providerHelpers';

export interface ProviderOAuthSectionProps {
  client: TobiRpcClient;
  active: ProviderEntry;
  selectedMode: ProviderAuthMode;
  onSelectMode: (mode: ProviderAuthMode) => void;
  credentialBackend?: string | null;
  checking: boolean;
  syncingModels: boolean;
  onCheckConnection: () => void;
  onAuthUpdated: (autoDiscover: boolean) => Promise<void>;
}

function openExternalUrl(url: string | null | undefined): void {
  if (!url) return;
  if (typeof window.tobi?.openExternal === 'function') {
    void window.tobi.openExternal(url);
  } else {
    window.open(url, '_blank', 'noopener,noreferrer');
  }
}

export const ProviderOAuthSection = memo(function ProviderOAuthSection({
  client,
  active,
  selectedMode,
  onSelectMode,
  credentialBackend,
  checking,
  syncingModels,
  onCheckConnection,
  onAuthUpdated,
}: ProviderOAuthSectionProps) {
  const { t } = useI18n();
  const { toast } = useFeedback();

  const [pendingFlow, setPendingFlow] = useState<ProviderAuthStartResult | null>(null);
  const [starting, setStarting] = useState(false);
  const [completing, setCompleting] = useState(false);
  const [loggingOut, setLoggingOut] = useState(false);
  const [logoutConfirmOpen, setLogoutConfirmOpen] = useState(false);
  const [manualOpen, setManualOpen] = useState(false);
  const [manualInput, setManualInput] = useState('');
  const [authError, setAuthError] = useState<string | null>(null);
  const [cliHint, setCliHint] = useState<string | null>(null);
  const pollTimerRef = useRef<number | null>(null);

  const authModes = (active.authModes ?? ['oauth_pkce']).filter((m) => m !== 'none');
  const authState = active.authState ?? null;
  const isAuthenticated = Boolean(authState?.authenticated);
  const needsReauth = Boolean(authState?.needs_reauth);

  const clearPollTimer = useCallback(() => {
    if (pollTimerRef.current !== null) {
      window.clearTimeout(pollTimerRef.current);
      pollTimerRef.current = null;
    }
  }, []);

  useEffect(() => {
    clearPollTimer();
    setPendingFlow(null);
    setManualOpen(false);
    setManualInput('');
    setAuthError(null);
    setCliHint(null);
    return clearPollTimer;
  }, [active.name, clearPollTimer]);

  const schedulePoll = useCallback(
    (flow: ProviderAuthStartResult) => {
      clearPollTimer();
      const delayMs = Math.max(1000, (flow.interval_s ?? (flow.kind === 'device_code' ? 3 : 1)) * 1000);
      pollTimerRef.current = window.setTimeout(() => {
        void (async () => {
          try {
            const res = await client.call('provider.auth.poll', { flow_id: flow.flow_id });
            if (res.status === 'completed') {
              clearPollTimer();
              setPendingFlow(null);
              setManualOpen(false);
              setManualInput('');
              setAuthError(null);
              await onAuthUpdated(true);
              toast(t('providers.oauth.signedInToast', { name: active.label }), { tone: 'success' });
              return;
            }
            if (res.status === 'failed' || res.status === 'expired') {
              clearPollTimer();
              setPendingFlow(null);
              setAuthError(res.error || t('providers.oauth.expired'));
              return;
            }
            schedulePoll({ ...flow, interval_s: res.interval_s ?? flow.interval_s });
          } catch (e) {
            clearPollTimer();
            setPendingFlow(null);
            setAuthError(e instanceof Error ? e.message : String(e));
          }
        })();
      }, delayMs);
    },
    [active.label, clearPollTimer, client, onAuthUpdated, t, toast],
  );

  const startAuthFlow = async (mode: ProviderAuthMode) => {
    setStarting(true);
    setAuthError(null);
    setCliHint(null);
    try {
      const res = await client.call('provider.auth.start', {
        provider: active.name,
        mode,
      });
      if (res.kind === 'external_cli') {
        if (res.auth_state?.authenticated) {
          await onAuthUpdated(true);
          toast(t('providers.oauth.signedInToast', { name: active.label }), { tone: 'success' });
        } else {
          setCliHint(res.cli_hint || res.auth_state?.detail || t('providers.oauth.externalCliPending'));
        }
        return;
      }
      setPendingFlow(res);
      if (res.auth_url) {
        openExternalUrl(res.auth_url);
      }
      schedulePoll(res);
    } catch (e) {
      setAuthError(e instanceof Error ? e.message : String(e));
    } finally {
      setStarting(false);
    }
  };

  const cancelFlow = async () => {
    clearPollTimer();
    const cur = pendingFlow;
    setPendingFlow(null);
    setManualOpen(false);
    setManualInput('');
    if (cur?.flow_id) {
      await client.call('provider.auth.cancel', { flow_id: cur.flow_id }).catch(() => {});
    }
  };

  const submitManualComplete = async () => {
    if (!pendingFlow?.flow_id || !manualInput.trim()) return;
    setCompleting(true);
    setAuthError(null);
    try {
      const raw = manualInput.trim();
      await client.call('provider.auth.complete', {
        flow_id: pendingFlow.flow_id,
        ...(raw.includes('://') || raw.includes('=')
          ? { redirect_url: raw }
          : { code: raw }),
      });
      clearPollTimer();
      setPendingFlow(null);
      setManualOpen(false);
      setManualInput('');
      await onAuthUpdated(true);
      toast(t('providers.oauth.signedInToast', { name: active.label }), { tone: 'success' });
    } catch (e) {
      setAuthError(e instanceof Error ? e.message : String(e));
    } finally {
      setCompleting(false);
    }
  };

  const executeLogout = async () => {
    setLoggingOut(true);
    setAuthError(null);
    try {
      await client.call('provider.auth.logout', { provider: active.name });
      setLogoutConfirmOpen(false);
      await onAuthUpdated(false);
      toast(t('providers.oauth.signedOutToast', { name: active.label }), { tone: 'success' });
    } catch (e) {
      setAuthError(e instanceof Error ? e.message : String(e));
    } finally {
      setLoggingOut(false);
    }
  };

  const modeLabel = (mode: ProviderAuthMode): string => {
    switch (mode) {
      case 'oauth_pkce':
        return t('providers.oauth.modeBrowser');
      case 'device_code':
        return t('providers.oauth.modeDeviceCode');
      case 'external_cli':
        return t('providers.oauth.modeExternalCli');
      case 'api_key':
      default:
        return t('onboarding.step2.apiKey');
    }
  };

  const credBackendLabel = (() => {
    if (credentialBackend === 'windows_dpapi') return t('workbench.credBackendDpapi' as MsgKey);
    if (credentialBackend === 'macos_keychain') return t('workbench.credBackendKeychain' as MsgKey);
    if (credentialBackend === 'linux_secret_service') {
      return t('workbench.credBackendSecretService' as MsgKey);
    }
    if (credentialBackend === 'file_0600') return t('workbench.credBackendFile0600' as MsgKey);
    return credentialBackend ?? '';
  })();

  return (
    <div className="flex flex-col gap-gutter-sm">
      {authModes.length > 1 && (
        <div className="flex flex-wrap items-center justify-between gap-gutter-xs">
          <span className="font-label text-label-md text-on-surface">
            {t('providers.oauth.methodLabel')}
          </span>
          <Segmented<ProviderAuthMode>
            label={t('providers.oauth.methodLabel')}
            value={selectedMode}
            onChange={(m) => {
              void cancelFlow();
              onSelectMode(m);
            }}
            options={authModes.map((m) => ({ value: m, label: modeLabel(m) }))}
          />
        </div>
      )}

      {selectedMode !== 'api_key' && (
        <div className="flex flex-col gap-gutter-sm rounded-lg border border-hairline bg-surface-container-low p-gutter-md">
          {needsReauth && (
            <div className="flex flex-wrap items-center justify-between gap-gutter-xs rounded border border-hairline bg-diff-del-bg px-gutter-sm py-gutter-xs">
              <div className="flex min-w-0 items-center gap-gutter-xs">
                <Icon name="warning" size={16} className="shrink-0 text-diff-del" />
                <span className="font-body text-body-sm text-diff-del">
                  {t('providers.oauth.reauthRequired')}
                </span>
              </div>
              <div className="flex items-center gap-gutter-xs">
                <Button
                  variant="primary"
                  size="sm"
                  loading={starting}
                  onClick={() => void startAuthFlow(selectedMode)}
                >
                  {t('providers.oauth.reauthorize')}
                </Button>
                <Button
                  variant="ghost"
                  size="sm"
                  onClick={() => setLogoutConfirmOpen(true)}
                >
                  {t('providers.oauth.signOut')}
                </Button>
              </div>
            </div>
          )}

          {pendingFlow ? (
            pendingFlow.kind === 'device_code' ? (
              <div className="flex flex-col gap-gutter-sm">
                <div className="flex items-center justify-between gap-gutter-xs">
                  <span className="font-title text-title-sm text-on-surface">
                    {t('providers.oauth.deviceCodeTitle')}
                  </span>
                  <Tag tone="running">{t('providers.oauth.waitingAuth')}</Tag>
                </div>
                <p className="font-body text-body-sm text-on-surface-variant">
                  {t('providers.oauth.deviceCodeDesc')}
                </p>
                {pendingFlow.user_code && (
                  <div className="flex items-center justify-between gap-gutter-sm rounded border border-hairline bg-surface-container-lowest px-gutter-md py-gutter-sm">
                    <code className="font-code text-headline-md tracking-wider text-on-surface selectable">
                      {pendingFlow.user_code}
                    </code>
                    <Button
                      variant="secondary"
                      size="sm"
                      icon="content_copy"
                      onClick={() => {
                        void navigator.clipboard?.writeText(pendingFlow.user_code ?? '');
                        toast(t('modelEdit.copied'), { tone: 'success' });
                      }}
                    >
                      {t('providers.oauth.copyCode')}
                    </Button>
                  </div>
                )}
                <div className="flex flex-wrap items-center justify-between gap-gutter-xs">
                  {pendingFlow.verification_uri && (
                    <div className="flex flex-wrap items-center gap-gutter-xs">
                      <Button
                        variant="primary"
                        icon="open_in_new"
                        onClick={() => openExternalUrl(pendingFlow.verification_uri)}
                      >
                        {t('providers.oauth.openVerificationPage')}
                      </Button>
                      <Button
                        variant="secondary"
                        icon="content_copy"
                        onClick={() => {
                          void navigator.clipboard?.writeText(pendingFlow.verification_uri ?? '');
                          toast(t('modelEdit.copied'), { tone: 'success' });
                        }}
                      >
                        {t('providers.oauth.copyAuthUrl')}
                      </Button>
                    </div>
                  )}
                  <Button variant="ghost" onClick={() => void cancelFlow()}>
                    {t('common.cancel')}
                  </Button>
                </div>
              </div>
            ) : (
              <div className="flex flex-col gap-gutter-sm">
                <div className="flex items-center gap-gutter-xs">
                  <Icon name="progress_activity" size={16} spin className="shrink-0 text-primary" />
                  <span className="font-title text-title-sm text-on-surface">
                    {t('providers.oauth.waitingBrowserTitle')}
                  </span>
                </div>
                <p className="font-body text-body-sm text-on-surface-variant">
                  {t('providers.oauth.waitingBrowserDesc')}
                </p>
                {pendingFlow.callback_url && (
                  <div
                    className="truncate font-code text-code-sm text-on-surface-variant"
                    title={pendingFlow.callback_url}
                  >
                    {pendingFlow.callback_url}
                  </div>
                )}
                <div className="flex flex-wrap items-center justify-between gap-gutter-xs pt-gutter-2xs">
                  <div className="flex flex-wrap items-center gap-gutter-xs">
                    {pendingFlow.auth_url && (
                      <Button
                        variant="secondary"
                        icon="open_in_new"
                        onClick={() => openExternalUrl(pendingFlow.auth_url)}
                      >
                        {t('providers.oauth.reopenBrowser')}
                      </Button>
                    )}
                    {pendingFlow.auth_url && (
                      <Button
                        variant="secondary"
                        icon="content_copy"
                        onClick={() => {
                          void navigator.clipboard?.writeText(pendingFlow.auth_url ?? '');
                          toast(t('modelEdit.copied'), { tone: 'success' });
                        }}
                      >
                        {t('providers.oauth.copyAuthUrl')}
                      </Button>
                    )}
                    {pendingFlow.callback_mode !== 'loopback' && (
                      <Button
                        variant="ghost"
                        onClick={() => setManualOpen((v) => !v)}
                      >
                        {t('providers.oauth.manualFallbackToggle')}
                      </Button>
                    )}
                  </div>
                  <Button variant="ghost" onClick={() => void cancelFlow()}>
                    {t('common.cancel')}
                  </Button>
                </div>
                {manualOpen && (
                  <div className="flex flex-col gap-gutter-xs border-t border-hairline pt-gutter-xs">
                    <label
                      htmlFor="pm-oauth-manual-input"
                      className="font-label text-label-sm text-on-surface-variant"
                    >
                      {t('providers.oauth.manualFallbackLabel')}
                    </label>
                    <div className="flex items-center gap-gutter-xs">
                      <input
                        id="pm-oauth-manual-input"
                        type="text"
                        value={manualInput}
                        onChange={(e) => setManualInput(e.target.value)}
                        placeholder={t('providers.oauth.manualFallbackPlaceholder')}
                        className="min-w-0 flex-1 rounded border border-hairline bg-surface-container-lowest px-gutter-sm py-gutter-xs font-code text-code-sm text-on-surface focus:border-primary focus:outline-none"
                      />
                      <Button
                        variant="primary"
                        disabled={!manualInput.trim() || completing}
                        loading={completing}
                        onClick={() => void submitManualComplete()}
                      >
                        {t('providers.oauth.completeManual')}
                      </Button>
                    </div>
                  </div>
                )}
              </div>
            )
          ) : isAuthenticated ? (
            <div className="flex flex-col gap-gutter-sm">
              <div className="flex flex-wrap items-center justify-between gap-gutter-xs">
                <div className="flex flex-wrap items-center gap-gutter-xs">
                  <Tag tone={needsReauth ? 'del' : 'add'}>
                    {needsReauth
                      ? t('providers.oauth.statusNeedsReauth')
                      : t('providers.oauth.statusAuthorized')}
                  </Tag>
                  {authState?.account_label && (
                    <span className="font-body text-body-md text-on-surface">
                      {authState.account_label}
                    </span>
                  )}
                </div>
                {credBackendLabel && (
                  <Tag tone={credentialBackend === 'file_0600' ? 'neutral' : 'add'}>
                    <Icon name="verified_user" size={11} />
                    <span>{credBackendLabel}</span>
                  </Tag>
                )}
              </div>
              <p className="font-body text-body-sm text-on-surface-variant">
                {t('providers.oauth.autoRefreshHint')}
              </p>
              <div className="flex flex-wrap items-center gap-gutter-xs">
                <Button
                  variant="secondary"
                  icon="network_check"
                  loading={checking || syncingModels}
                  onClick={onCheckConnection}
                >
                  {t('providers.oauth.testConnection')}
                </Button>
                <Button
                  variant="secondary"
                  icon="refresh"
                  loading={starting}
                  onClick={() => void startAuthFlow(selectedMode)}
                >
                  {t('providers.oauth.reauthorize')}
                </Button>
                <Button
                  variant="ghost"
                  onClick={() => setLogoutConfirmOpen(true)}
                >
                  {t('providers.oauth.signOut')}
                </Button>
              </div>
            </div>
          ) : (
            <div className="flex flex-col gap-gutter-sm">
              <div className="flex items-start justify-between gap-gutter-xs">
                <span className="font-body text-body-md text-on-surface">
                  {selectedMode === 'external_cli'
                    ? t('providers.oauth.externalCliDesc')
                    : t('providers.oauth.notSignedInDesc')}
                </span>
                <span className="shrink-0">
                  <Tag tone="neutral">{t('providers.oauth.statusSignedOut')}</Tag>
                </span>
              </div>
              {cliHint && (
                <p className="font-code text-code-sm text-on-surface-variant">{cliHint}</p>
              )}
              <div className="flex flex-wrap items-center gap-gutter-xs">
                <Button
                  variant="primary"
                  icon={selectedMode === 'device_code' ? 'lock_open' : 'open_in_new'}
                  loading={starting}
                  onClick={() => void startAuthFlow(selectedMode)}
                >
                  {selectedMode === 'device_code'
                    ? t('providers.oauth.getDeviceCode')
                    : selectedMode === 'external_cli'
                      ? t('providers.oauth.checkCliLogin')
                      : t('providers.oauth.signInBrowser')}
                </Button>
              </div>
            </div>
          )}

          {authError && (
            <p className="font-body text-body-sm text-diff-del">{authError}</p>
          )}
        </div>
      )}

      <ConfirmDialog
        open={logoutConfirmOpen}
        title={t('providers.oauth.signOutTitle')}
        description={t('providers.oauth.signOutConfirm', { name: active.label })}
        confirmLabel={t('providers.oauth.signOut')}
        cancelLabel={t('common.cancel')}
        tone="danger"
        busy={loggingOut}
        onCancel={() => {
          if (!loggingOut) setLogoutConfirmOpen(false);
        }}
        onConfirm={() => void executeLogout()}
      />
    </div>
  );
});
