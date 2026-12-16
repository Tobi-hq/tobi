/**
 * OnboardingSteps — step body subcomponents for the four-step first-run
 * onboarding flow (Welcome & Theme, Provider Setup, Workspace & Plugins,
 * Open First Project).
 */
import type { TobiRpcClient } from '../../../rpc/client';
import { useI18n } from '../../i18n';
import { ExternalImportCard } from '../ExternalImportCard';
import { ProviderManager } from '../ProviderManager';
import { Checkbox, Icon, RadioGroup, TobiLogoMark, cx } from '../ui';

// ---------------------------------------------------------------------------
// Types & Constants
// ---------------------------------------------------------------------------

export type ThemeChoice = 'light' | 'dark' | 'system';
export type EnvironmentChoice = 'local' | 'worktree' | 'sandbox';
export type ApprovalChoice = 'ask' | 'auto' | 'plan';

const STARTER_PLUGINS = [
  {
    id: 'git-diff',
    icon: 'account_tree',
    nameKey: 'onboarding.plugin.gitDiff.name',
    detailKey: 'onboarding.plugin.gitDiff.detail',
  },
  {
    id: 'terminal',
    icon: 'terminal',
    nameKey: 'onboarding.plugin.terminal.name',
    detailKey: 'onboarding.plugin.terminal.detail',
  },
  {
    id: 'web-preview',
    icon: 'web',
    nameKey: 'onboarding.plugin.webPreview.name',
    detailKey: 'onboarding.plugin.webPreview.detail',
  },
  {
    id: 'mcp',
    icon: 'extension',
    nameKey: 'onboarding.plugin.mcp.name',
    detailKey: 'onboarding.plugin.mcp.detail',
  },
] as const;

// ---------------------------------------------------------------------------
// Pure Helpers
// ---------------------------------------------------------------------------

function extractFolderName(path: string): string {
  return path.split(/[\\/]/).filter(Boolean).pop() ?? path;
}

// ---------------------------------------------------------------------------
// Step Components
// ---------------------------------------------------------------------------

/** Step 1: Welcome banner and initial color theme selector. */
export function WelcomeThemeStep({
  theme,
  onThemeChange,
}: {
  theme: ThemeChoice;
  onThemeChange: (next: ThemeChoice) => void;
}) {
  const { t } = useI18n();
  return (
    <div className="flex w-full max-w-md flex-col items-center gap-gutter-lg text-center">
      <div className="flex h-12 w-12 items-center justify-center rounded-lg border-2 border-primary">
        <TobiLogoMark size={28} className="text-primary" />
      </div>
      <div className="flex flex-col gap-gutter-xs">
        <h1 className="font-headline text-headline-lg text-on-surface">
          {t('onboarding.welcome.title')}
        </h1>
        <p className="font-body text-body-md text-on-surface-variant">
          {t('onboarding.welcome.subtitle')}
        </p>
      </div>
      <RadioGroup<ThemeChoice>
        label={t('onboarding.theme.preference')}
        orientation="horizontal"
        variant="card"
        value={theme}
        onChange={onThemeChange}
        className="w-full"
        options={[
          { value: 'light', icon: 'light_mode', label: t('onboarding.theme.light') },
          { value: 'dark', icon: 'dark_mode', label: t('onboarding.theme.dark') },
          { value: 'system', icon: 'desktop_windows', label: t('onboarding.theme.system') },
        ]}
      />
    </div>
  );
}

/** Step 2: Connect model providers via fixed-height ProviderManager. */
export function ProviderSetupStep({ client }: { client: TobiRpcClient }) {
  const { t } = useI18n();
  return (
    <div className="flex w-full max-w-4xl flex-col gap-gutter-lg">
      <div className="flex flex-col gap-gutter-2xs text-center">
        <h1 className="font-headline text-headline-lg text-on-surface">
          {t('onboarding.step2.title')}
        </h1>
        <p className="font-body text-body-md text-on-surface-variant">
          {t('onboarding.step2.subtitle')}
        </p>
      </div>
      {/* Fixed height + internal scrolling: switching providers must not resize the card. */}
      <ProviderManager client={client} heightClass="md:h-[560px]" />
    </div>
  );
}

/** Step 3: Default execution environment, approval mode, and starter plugins. */
export function WorkspaceConfigStep({
  client,
  environment,
  onEnvironmentChange,
  approval,
  onApprovalChange,
  plugins,
  onTogglePlugin,
}: {
  client: TobiRpcClient;
  environment: EnvironmentChoice;
  onEnvironmentChange: (next: EnvironmentChoice) => void;
  approval: ApprovalChoice;
  onApprovalChange: (next: ApprovalChoice) => void;
  plugins: Record<string, boolean>;
  onTogglePlugin: (id: string, next: boolean) => void;
}) {
  const { t } = useI18n();
  return (
    <div className="flex w-full max-w-md flex-col gap-gutter-lg">
      <div className="flex flex-col gap-gutter-2xs">
        <h1 className="font-headline text-headline-lg text-on-surface">
          {t('onboarding.step3.title')}
        </h1>
        <p className="font-body text-body-md text-on-surface-variant">
          {t('onboarding.step3.subtitle')}
        </p>
      </div>

      <div className="flex flex-col gap-gutter-xs">
        <span className="font-label text-label-md text-on-surface-variant">
          {t('onboarding.step3.environment')}
        </span>
        <RadioGroup<EnvironmentChoice>
          label={t('onboarding.step3.environment')}
          variant="card"
          value={environment}
          onChange={onEnvironmentChange}
          options={[
            {
              value: 'local',
              icon: 'laptop_mac',
              label: t('onboarding.step3.local'),
              description: t('onboarding.step3.localDesc'),
            },
            {
              value: 'worktree',
              icon: 'account_tree',
              label: t('onboarding.step3.worktree'),
              description: t('onboarding.step3.worktreeDesc'),
            },
            {
              value: 'sandbox',
              icon: 'deployed_code',
              label: t('onboarding.step3.sandbox'),
              description: t('onboarding.step3.sandboxDesc'),
            },
          ]}
        />
      </div>

      <div className="flex flex-col gap-gutter-xs">
        <span className="font-label text-label-md text-on-surface-variant">
          {t('onboarding.step3.approvalMode')}
        </span>
        <RadioGroup<ApprovalChoice>
          label={t('onboarding.step3.approvalMode')}
          variant="card"
          value={approval}
          onChange={onApprovalChange}
          options={[
            {
              value: 'ask',
              icon: 'shield',
              label: t('onboarding.step3.ask'),
              description: t('onboarding.step3.askDesc'),
            },
            {
              value: 'auto',
              icon: 'bolt',
              label: t('onboarding.step3.auto'),
              description: t('onboarding.step3.autoDesc'),
            },
            {
              value: 'plan',
              icon: 'checklist',
              label: t('onboarding.step3.plan'),
              description: t('onboarding.step3.planDesc'),
            },
          ]}
        />
      </div>

      <div className="flex flex-col gap-gutter-sm">
        <span className="font-label text-label-md text-on-surface-variant">
          {t('onboarding.step3.starterPlugins')}
        </span>
        <div className="flex flex-col gap-gutter-md">
          {STARTER_PLUGINS.map((p) => (
            <Checkbox
              key={p.id}
              checked={Boolean(plugins[p.id])}
              onChange={(next) => onTogglePlugin(p.id, next)}
              label={
                <span className="inline-flex items-center gap-gutter-xs font-title text-title-sm text-on-surface">
                  <Icon name={p.icon} size={16} className="text-on-surface-variant" />
                  <span>{t(p.nameKey)}</span>
                </span>
              }
              description={t(p.detailKey)}
            />
          ))}
        </div>
      </div>

      <ExternalImportCard client={client} mode="onboarding" />
    </div>
  );
}

/** Step 4: Pick or confirm the initial workspace folder. */
export function OpenProjectStep({
  recentWorkspaces,
  selectedProject,
  error,
  onPickFolder,
  onSelectProject,
}: {
  recentWorkspaces: string[];
  selectedProject: string | null;
  error: string | null;
  onPickFolder: () => Promise<string | null>;
  onSelectProject: (path: string) => void;
}) {
  const { t } = useI18n();
  return (
    <div className="flex w-full max-w-md flex-col gap-gutter-lg">
      <div className="flex flex-col gap-gutter-2xs text-center">
        <h1 className="font-headline text-headline-lg text-on-surface">
          {t('onboarding.step4.title')}
        </h1>
        <p className="font-body text-body-md text-on-surface-variant">
          {t('onboarding.step4.subtitle')}
        </p>
      </div>

      <div className="grid grid-cols-2 gap-gutter-sm">
        <button
          type="button"
          onClick={() => {
            void onPickFolder().then((chosen) => {
              if (chosen) onSelectProject(chosen);
            });
          }}
          className="flex flex-col items-center justify-center gap-gutter-xs rounded border border-hairline bg-surface-container-low px-gutter-md py-gutter-lg text-on-surface transition-colors duration-state-change ease-state-change hover:bg-surface-container"
        >
          <Icon name="folder" size={24} />
          <span className="font-title text-title-sm">{t('onboarding.step4.openLocal')}</span>
        </button>
        <button
          type="button"
          disabled
          aria-disabled="true"
          className="flex cursor-not-allowed flex-col items-center justify-center gap-gutter-xs rounded border border-hairline bg-surface-container-low px-gutter-md py-gutter-lg text-center text-on-surface opacity-55"
        >
          <Icon name="account_tree" size={24} />
          <span className="font-title text-title-sm">{t('onboarding.step4.clone')}</span>
          <span className="font-body text-body-sm text-on-surface-variant">
            {t('onboarding.step4.cloneUnavailable')}
          </span>
        </button>
      </div>

      {selectedProject && (
        <div className="flex items-center gap-gutter-xs rounded border border-hairline bg-surface-container-low px-gutter-md py-gutter-sm">
          <Icon name="check_circle" size={16} className="text-diff-add" />
          <div className="flex min-w-0 flex-col">
            <span className="font-label text-label-sm text-on-surface-variant">
              {t('onboarding.step4.selected')}
            </span>
            <span className="truncate font-code text-code-sm text-on-surface">
              {selectedProject}
            </span>
          </div>
        </div>
      )}

      {recentWorkspaces.length > 0 && (
        <div className="flex flex-col gap-gutter-xs">
          <span className="font-label text-label-md text-on-surface-variant">
            {t('onboarding.step4.detected')}
          </span>
          <div className="flex flex-col gap-gutter-2xs">
            {recentWorkspaces.slice(0, 5).map((ws) => {
              const selected = selectedProject === ws;
              return (
                <button
                  key={ws}
                  type="button"
                  onClick={() => onSelectProject(ws)}
                  className={cx(
                    'flex items-center justify-between rounded px-gutter-md py-gutter-sm text-left',
                    'transition-colors duration-state-change ease-state-change',
                    selected ? 'bg-surface-container' : 'hover:bg-surface-container-low',
                  )}
                >
                  <div className="flex min-w-0 flex-col">
                    <span className="font-title text-title-sm text-on-surface">
                      {extractFolderName(ws)}
                    </span>
                    <span className="truncate font-code text-code-sm text-on-surface-variant">
                      {ws}
                    </span>
                  </div>
                  {selected ? (
                    <Icon name="check" size={18} className="text-on-surface" />
                  ) : (
                    <span className="inline-flex items-center gap-gutter-2xs font-label text-label-md text-on-surface-variant">
                      <Icon name="add" size={15} /> {t('onboarding.step4.add')}
                    </span>
                  )}
                </button>
              );
            })}
          </div>
        </div>
      )}

      {error && <span className="font-body text-body-sm text-error">{error}</span>}
    </div>
  );
}
