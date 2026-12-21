/**
 * settingsTypes — shared types and category metadata for the desktop Settings
 * catalog, scope management, and automation default resolution.
 */
import type {
  ConcurrencyPolicy,
  DesktopNotificationPolicy,
  MissedRunPolicy,
  OnApprovalRequiredPolicy,
  SandboxPolicy,
  WorktreeIsolationMode,
} from '../../../rpc/protocol';

// ---------------------------------------------------------------------------
// Types & Constants
// ---------------------------------------------------------------------------

export type SettingsCategory =
  | 'general'
  | 'appearance'
  | 'models'
  | 'context'
  | 'shell'
  | 'usage'
  | 'server'
  | 'keyboard'
  | 'automations'
  | 'extensions'
  | 'archived'
  | 'storage'
  | 'advanced'
  | 'credits';

export const SETTINGS_CATEGORY_ORDER: readonly SettingsCategory[] = [
  'general',
  'appearance',
  'models',
  'context',
  'shell',
  'usage',
  'server',
  'keyboard',
  'automations',
  'extensions',
  'archived',
  'storage',
  'advanced',
  'credits',
];

export type AppliesTo = 'immediate' | 'newThread' | 'restart';

export type SettingValue = string | number | boolean | string[];

export type SettingsScope = 'user' | 'project';

export interface SettingDef {
  key: string;
  category: SettingsCategory;
  section: string;
  label: string;
  hint?: string;
  applies: AppliesTo;
  control:
    | { type: 'switch' }
    | { type: 'select'; options: string[] }
    | { type: 'segmented'; options: string[] }
    | {
        type: 'radio';
        options: string[];
        descriptions?: Record<string, { en: string; zh: string }>;
      }
    | { type: 'text'; placeholder?: string; mono?: boolean }
    | { type: 'number'; min: number; max: number; step?: number; unit?: string }
    | { type: 'range'; min: number; max: number; step?: number; unit?: string }
    | { type: 'list'; placeholder?: string };
  /** Search keywords so the search view can match synonyms. */
  keywords?: string[];
}

export interface ResolvedAutomationDefaults {
  sandboxPolicy: SandboxPolicy;
  worktreeIsolation: WorktreeIsolationMode;
  onApproval: OnApprovalRequiredPolicy;
  missedRunPolicy: MissedRunPolicy;
  maxCostRun: number;
  maxCostDay: number;
  maxTurns: number;
  timeoutS: number;
  concurrency: ConcurrencyPolicy;
  desktopNotification: DesktopNotificationPolicy;
  applyMode: 'merge' | 'patch';
  cleanupWorktreeOnApply: boolean;
}

export const CATEGORY_META: Record<
  SettingsCategory,
  { label: string; icon: string; description: string }
> = {
  general: { label: 'General', icon: 'tune', description: 'Language, startup, and notifications' },
  appearance: {
    label: 'Appearance',
    icon: 'palette',
    description: 'Themes, wallpapers, colors, and typography',
  },
  models: { label: 'Models', icon: 'deployed_code', description: 'Role defaults and providers' },
  context: {
    label: 'Context & Memory',
    icon: 'layers',
    description: 'Context engine, folding, and rules',
  },
  shell: { label: 'Shell', icon: 'terminal', description: 'Execution shell and PATH' },
  usage: { label: 'Usage', icon: 'database', description: 'Budgets and price overrides' },
  server: { label: 'Server', icon: 'dns', description: 'Transport, binding, and remote access' },
  keyboard: { label: 'Keyboard', icon: 'keyboard', description: 'Input behaviour and keybindings' },
  automations: {
    label: 'Automations',
    icon: 'bolt',
    description: 'Background daemon, defaults, and guardrails',
  },
  extensions: {
    label: 'Plugins & Extensions',
    icon: 'extension',
    description: 'Plugin settings, secrets, and custom panels',
  },
  archived: {
    label: 'Archived Sessions',
    icon: 'archive',
    description: 'View, restore, or permanently delete archived conversations',
  },
  storage: {
    label: 'Storage',
    icon: 'hard_drive',
    description: 'Inspect Tobi disk usage and safely reclaim cache & archive space',
  },
  advanced: {
    label: 'Advanced',
    icon: 'monitoring',
    description: 'Experimental, doctor, and maintenance',
  },
  credits: {
    label: 'Credits',
    icon: 'auto_awesome',
    description: 'Open-source acknowledgments, inspirations, and third-party notices',
  },
};
