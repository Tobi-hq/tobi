/**
 * OnboardingFlow — four-step first-run flow (design: onboarding_01..04):
 *   1. Welcome & Theme
 *   2. Connect Model Provider
 *   3. Configure Workspace & Plugins
 *   4. Open your first project
 *
 * Pure RPC client: all mutations go through `provider.set` / `config.set` on
 * tobi-app-server and folder selection goes through the preload bridge.
 */
import { memo, useCallback, useEffect, useState } from 'react';
import type { TobiRpcClient } from '../../../rpc/client';
import { useI18n } from '../../i18n';
import { Button, ScrollArea, TobiLogoMark, WindowControls, cx, isMacDesktop } from '../ui';
import {
  OpenProjectStep,
  ProviderSetupStep,
  WelcomeThemeStep,
  WorkspaceConfigStep,
  type ApprovalChoice,
  type EnvironmentChoice,
  type ThemeChoice,
} from './OnboardingSteps';

// ---------------------------------------------------------------------------
// Types & Constants
// ---------------------------------------------------------------------------

type Step = 1 | 2 | 3 | 4;

const STEP_NUMBERS: readonly Step[] = [1, 2, 3, 4];

export interface OnboardingFlowProps {
  client: TobiRpcClient;
  theme: ThemeChoice;
  onThemeChange: (next: ThemeChoice) => void;
  recentWorkspaces: string[];
  onPickFolder: () => Promise<string | null>;
  onFinish: (workspaceRoot: string) => void;
  onSkip?: () => void;
}

// ---------------------------------------------------------------------------
// Primary Export
// ---------------------------------------------------------------------------

/** Four-step onboarding wizard with a fixed bottom action bar. */
export const OnboardingFlow = memo(function OnboardingFlow({
  client,
  theme,
  onThemeChange,
  recentWorkspaces,
  onPickFolder,
  onFinish,
  onSkip,
}: OnboardingFlowProps) {
  const { t } = useI18n();
  const [step, setStep] = useState<Step>(1);
  const [environment, setEnvironment] = useState<EnvironmentChoice>('local');
  const [approval, setApproval] = useState<ApprovalChoice>('auto');
  const [plugins, setPlugins] = useState<Record<string, boolean>>({
    'git-diff': true,
    terminal: true,
    'web-preview': true,
    mcp: false,
  });
  const [selectedProject, setSelectedProject] = useState<string | null>(recentWorkspaces[0] ?? null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!selectedProject && recentWorkspaces.length > 0) {
      setSelectedProject(recentWorkspaces[0]);
    }
  }, [recentWorkspaces, selectedProject]);

  const saveConfig = useCallback(
    async (key: string, value: unknown): Promise<boolean> => {
      try {
        await client.call('config.set', { key, value, scope: 'user' });
        return true;
      } catch {
        return false;
      }
    },
    [client],
  );

  const finishOnboarding = useCallback(async () => {
    setError(null);
    if (!selectedProject) {
      setError(t('onboarding.step4.chooseFolder'));
      return;
    }
    await saveConfig(
      'security.default_tier',
      approval === 'ask' ? 'Read-only & Ask' : 'Sandbox Auto',
    );
    await saveConfig('harness.environment', environment);
    onFinish(selectedProject);
  }, [approval, environment, onFinish, saveConfig, selectedProject, t]);

  const handleTogglePlugin = useCallback((id: string, next: boolean) => {
    setPlugins((prev) => ({ ...prev, [id]: next }));
  }, []);

  const handlePrimaryAction = useCallback(() => {
    if (step < 4) {
      setStep((step + 1) as Step);
      return;
    }
    void finishOnboarding();
  }, [finishOnboarding, step]);

  const primaryLabel =
    step === 1
      ? t('onboarding.footer.getStarted')
      : step === 4
        ? t('onboarding.footer.launch')
        : t('onboarding.footer.continue');
  const primaryDisabled = step === 4 && !selectedProject;

  return (
    <div className="flex h-full flex-col bg-surface-container-lowest">
      <header
        className={cx(
          'app-drag grid h-12 shrink-0 grid-cols-[minmax(0,1fr)_auto_minmax(0,1fr)] items-center border-b border-hairline',
          isMacDesktop() ? 'pl-[84px] pr-gutter-md' : 'px-gutter-md',
        )}
      >
        <div className="flex min-w-0 items-center justify-between gap-gutter-md">
          <div className="flex items-center gap-gutter-xs">
            <TobiLogoMark size={20} className="text-on-surface" />
            <span className="font-title text-title-sm text-on-surface">Tobi</span>
          </div>
          <span className="whitespace-nowrap font-label text-label-sm text-on-surface-variant">
            {t('onboarding.stepCounter', { step })}
          </span>
        </div>

        <div
          className="flex items-center gap-gutter-2xs px-gutter-sm"
          aria-label={t('onboarding.stepCounter', { step })}
        >
          {STEP_NUMBERS.map((n) => (
            <span
              key={n}
              className={cx(
                'h-1.5 w-1.5 rounded-full',
                n <= step ? 'bg-primary' : 'border border-outline-variant',
              )}
            />
          ))}
        </div>

        <div className="flex min-w-0 items-stretch justify-between gap-gutter-md">
          <span className="min-w-0 self-center truncate font-label text-label-md text-on-surface">
            {t(`onboarding.step.${step}`)}
          </span>
          <WindowControls showNotifications={false} />
        </div>
      </header>

      <ScrollArea
        axis="y"
        noEndClearance
        className="flex min-h-0 flex-1 flex-col"
        viewportClassName="min-h-0 flex-1"
      >
        <main className="flex min-h-full flex-col items-center justify-center px-gutter-lg py-gutter-lg">
          {step === 1 && <WelcomeThemeStep theme={theme} onThemeChange={onThemeChange} />}
          {step === 2 && <ProviderSetupStep client={client} />}
          {step === 3 && (
            <WorkspaceConfigStep
              client={client}
              environment={environment}
              onEnvironmentChange={setEnvironment}
              approval={approval}
              onApprovalChange={setApproval}
              plugins={plugins}
              onTogglePlugin={handleTogglePlugin}
            />
          )}
          {step === 4 && (
            <OpenProjectStep
              recentWorkspaces={recentWorkspaces}
              selectedProject={selectedProject}
              error={error}
              onPickFolder={onPickFolder}
              onSelectProject={setSelectedProject}
            />
          )}
        </main>
      </ScrollArea>

      <footer className="shrink-0 border-t border-hairline bg-surface-container-lowest px-gutter-xl py-gutter-md">
        <div className="mx-auto flex w-full max-w-4xl items-center justify-between">
          <div>
            {step > 1 ? (
              <Button
                variant="ghost"
                size="md"
                icon="arrow_back"
                onClick={() => setStep((s) => (s - 1) as Step)}
              >
                {t('onboarding.footer.back')}
              </Button>
            ) : (
              onSkip && (
                <button
                  type="button"
                  onClick={onSkip}
                  className="font-label text-label-md text-on-surface-variant transition-colors duration-state-change ease-state-change hover:text-on-surface"
                >
                  {t('onboarding.footer.skipSetup')}
                </button>
              )
            )}
          </div>
          <div className="flex items-center gap-gutter-md">
            {step === 2 && onSkip && (
              <button
                type="button"
                onClick={onSkip}
                className="font-label text-label-md text-on-surface-variant transition-colors duration-state-change ease-state-change hover:text-on-surface"
              >
                {t('onboarding.footer.skipForNow')}
              </button>
            )}
            <Button
              variant="primary"
              size="md"
              iconAfter="arrow_forward"
              disabled={primaryDisabled}
              onClick={handlePrimaryAction}
            >
              {primaryLabel}
            </Button>
          </div>
        </div>
      </footer>
    </div>
  );
});
