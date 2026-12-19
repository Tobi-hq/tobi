/**
 * settingsDefinitionsGeneral — declarative setting definitions for General,
 * Models, Context & Memory, and Shell categories.
 */
import { getHostPlatform } from '../ui';
import type { SettingDef } from './settingsTypes';

// ---------------------------------------------------------------------------
// Constants
// ---------------------------------------------------------------------------

const IS_WINDOWS_HOST = getHostPlatform() === 'win32';

export const GENERAL_AND_WORKSPACE_SETTINGS: SettingDef[] = [
  // ---- General › Basics -----------------------------------------------------
  {
    key: 'ui.language',
    category: 'general',
    section: 'Appearance',
    label: 'Language',
    applies: 'immediate',
    control: { type: 'select', options: ['System', 'English', '简体中文'] },
    keywords: ['locale', 'language'],
  },
  // ---- Appearance › Display & Typography ------------------------------------
  {
    key: 'ui.theme',
    category: 'appearance',
    section: 'Display',
    label: 'Theme',
    applies: 'immediate',
    control: { type: 'segmented', options: ['System', 'Light', 'Dark'] },
    keywords: ['dark mode', 'light mode', 'appearance'],
  },
  {
    key: 'ui.font_family',
    category: 'appearance',
    section: 'Display',
    label: 'Interface font',
    applies: 'immediate',
    control: { type: 'select', options: ['inter', 'geist', 'ibm-plex', 'system'] },
    keywords: ['typography', 'font family', 'inter', 'geist', 'noto', 'sans'],
  },
  {
    key: 'ui.font_size',
    category: 'appearance',
    section: 'Display',
    label: 'UI font size',
    applies: 'immediate',
    control: { type: 'range', min: 12, max: 18, step: 1, unit: 'px' },
    keywords: ['zoom', 'text size'],
  },
  {
    key: 'ui.code_font',
    category: 'appearance',
    section: 'Display',
    label: 'Code font',
    applies: 'immediate',
    control: { type: 'text', placeholder: 'jetbrains-mono', mono: true },
    keywords: ['monospace', 'font family', 'jetbrains', 'geist mono', 'ibm plex mono'],
  },
  {
    key: 'ui.density',
    category: 'appearance',
    section: 'Display',
    label: 'Interface density',
    applies: 'immediate',
    control: { type: 'segmented', options: ['Compact', 'Standard', 'Relaxed'] },
  },
  {
    key: 'ui.intelligent_ui',
    category: 'general',
    section: 'Appearance',
    label: 'Intelligent UI',
    hint: 'Allow the model to render offline interactive diagrams, calculators, and visual widgets inline.',
    applies: 'newThread',
    control: { type: 'segmented', options: ['Auto', 'On request', 'Off'] },
    keywords: ['intelligent ui', 'generative ui', 'widget', 'visual', 'interactive'],
  },
  {
    key: 'ui.auto_title',
    category: 'general',
    section: 'Appearance',
    label: 'Auto-name conversations',
    hint: 'Automatically generate a concise title in the background from your first message',
    applies: 'immediate',
    control: { type: 'switch' },
    keywords: ['title', 'auto', 'rename', 'summary', 'naming'],
  },
  {
    key: 'ui.inspector_keep_alive_limit',
    category: 'general',
    section: 'Appearance',
    label: 'Kept sidebar sessions',
    hint: 'Maximum number of threads whose side panel (terminals, files, tabs) stays alive when switching conversations.',
    applies: 'immediate',
    control: { type: 'number', min: 1, max: 24, step: 1 },
    keywords: ['inspector', 'sidebar', 'terminal', 'keep alive', 'cache', 'tabs', 'lru'],
  },

  // ---- General › Startup & Security ----------------------------------------
  {
    key: 'app.startup',
    category: 'general',
    section: 'Startup & Security',
    label: 'On startup',
    applies: 'immediate',
    control: { type: 'segmented', options: ['Restore last session', 'New conversation', 'Onboarding'] },
  },
  {
    key: 'security.default_tier',
    category: 'general',
    section: 'Startup & Security',
    label: 'Default security tier',
    applies: 'newThread',
    control: {
      type: 'radio',
      options: ['Read-only & Ask', 'Sandbox Auto', 'Full Access'],
      descriptions: {
        'Read-only & Ask': {
          en: 'Read workspace files only; ask confirmation for every edit or command.',
          zh: '仅读取工作区文件，每次编辑或执行命令前均需人工确认。',
        },
        'Sandbox Auto': {
          en: 'Edit inside workspace automatically; ask before network or risky commands.',
          zh: '自动在工作区内读写与运行测试，仅在涉及网络或高风险命令时询问。',
        },
        'Full Access': {
          en: 'Unrestricted workspace and host execution without per-action prompts.',
          zh: '完全放开工作区与本机执行权限，无需逐条审批确认。',
        },
      },
    },
    keywords: ['sandbox', 'approval', 'permissions'],
  },
  {
    key: 'security.confirm_full_access',
    category: 'general',
    section: 'Startup & Security',
    label: 'Confirm before Full Access',
    applies: 'immediate',
    control: { type: 'switch' },
  },
  {
    key: 'security.allow_full_access_default',
    category: 'general',
    section: 'Startup & Security',
    label: 'Allow Full Access by default',
    applies: 'immediate',
    control: { type: 'switch' },
  },
  {
    key: 'security.llm_auto_approve',
    category: 'general',
    section: 'Startup & Security',
    label: 'AI auto-approval in Sandbox Auto',
    hint: 'Use a lightweight LLM classifier to auto-approve safe commands and explain risky ones',
    applies: 'newThread',
    control: { type: 'switch' },
    keywords: ['auto', 'approval', 'llm', 'ai', 'security'],
  },

  // ---- General › Notifications & Updates -----------------------------------
  {
    key: 'notify.approval',
    category: 'general',
    section: 'Notifications & Updates',
    label: 'Notify on approval needed',
    applies: 'immediate',
    control: { type: 'switch' },
  },
  {
    key: 'notify.error',
    category: 'general',
    section: 'Notifications & Updates',
    label: 'Notify on error',
    applies: 'immediate',
    control: { type: 'switch' },
  },
  {
    key: 'notify.turn_complete',
    category: 'general',
    section: 'Notifications & Updates',
    label: 'Notify on turn complete',
    applies: 'immediate',
    control: { type: 'switch' },
  },
  {
    key: 'update.channel',
    category: 'general',
    section: 'Notifications & Updates',
    label: 'Update channel',
    applies: 'restart',
    control: { type: 'segmented', options: ['Stable', 'Beta'] },
  },
  {
    key: 'update.auto',
    category: 'general',
    section: 'Notifications & Updates',
    label: 'Auto-update',
    applies: 'restart',
    control: { type: 'switch' },
  },

  // ---- Models ---------------------------------------------------------------
  {
    key: 'models.default',
    category: 'models',
    section: 'Role Defaults & Thinking',
    label: 'Default model',
    applies: 'newThread',
    control: { type: 'select', options: [] },
    keywords: ['model', 'llm'],
  },
  {
    key: 'models.subagent',
    category: 'models',
    section: 'Role Defaults & Thinking',
    label: 'Subagent model',
    applies: 'newThread',
    control: { type: 'select', options: ['Inherit default'] },
  },
  {
    key: 'models.approver',
    category: 'models',
    section: 'Role Defaults & Thinking',
    label: 'Security approver model',
    hint: 'Model used to evaluate commands when AI auto-approval is active',
    applies: 'immediate',
    control: { type: 'select', options: ['Inherit default'] },
    keywords: ['approval', 'approver', 'security', 'model'],
  },
  {
    key: 'models.title',
    category: 'models',
    section: 'Role Defaults & Thinking',
    label: 'Title generation model',
    hint: 'Optional lightweight model for auto-naming conversations; falls back to the current thread model when unset',
    applies: 'immediate',
    control: { type: 'select', options: ['Inherit default'] },
    keywords: ['title', 'naming', 'summary', 'lightweight', 'model'],
  },
  {
    key: 'models.effort',
    category: 'models',
    section: 'Role Defaults & Thinking',
    label: 'Thinking effort',
    applies: 'newThread',
    control: { type: 'segmented', options: ['Off', 'Low', 'Medium', 'High'] },
    keywords: ['thinking', 'reasoning'],
  },

  // ---- Context & Memory -----------------------------------------------------
  {
    key: 'context.engine',
    category: 'context',
    section: 'Context Engine',
    label: 'Context engine',
    applies: 'newThread',
    control: { type: 'segmented', options: ['Standard Compaction (compact)', 'None (raw ledger)'] },
    keywords: ['compact', 'compaction', 'folding'],
  },
  {
    key: 'context.fold_threshold',
    category: 'context',
    section: 'Context Engine',
    label: 'Fold threshold',
    hint: 'Automatically fold older turns when context occupancy reaches this threshold',
    applies: 'newThread',
    control: { type: 'range', min: 50, max: 90, step: 5, unit: '%' },
    keywords: ['fold', 'compaction', 'threshold'],
  },
  {
    key: 'context.show_cache_hit',
    category: 'context',
    section: 'Context Engine',
    label: 'Show cache hit indicator',
    hint: 'Display prompt cache hit status in the conversation header',
    applies: 'immediate',
    control: { type: 'switch' },
    keywords: ['cache', 'kv', 'prefix'],
  },
  {
    key: 'context.archive_retention',
    category: 'context',
    section: 'Context Engine',
    label: 'Session archive retention',
    applies: 'restart',
    control: { type: 'segmented', options: ['Keep forever', '7 days', '30 days', '90 days'] },
    keywords: ['archive', 'sessions', 'retention'],
  },
  {
    key: 'context.memory_enabled',
    category: 'context',
    section: 'Memory & Rules',
    label: 'Enable persistent memory & rules',
    hint: 'Rules are loaded once at conversation start',
    applies: 'newThread',
    control: { type: 'switch' },
    keywords: ['memory', 'rules', 'agents.md'],
  },

  // ---- Shell ----------------------------------------------------------------
  {
    key: 'shell.preferred',
    category: 'shell',
    section: 'Execution',
    label: 'Preferred shell',
    applies: 'newThread',
    control: {
      type: 'segmented',
      options: IS_WINDOWS_HOST
        ? ['Auto', 'Git Bash', 'PowerShell 7', 'WSL2', 'Custom']
        : ['Auto', 'zsh', 'bash', 'fish', 'Custom'],
    },
    keywords: IS_WINDOWS_HOST
      ? ['bash', 'pwsh', 'wsl', 'terminal']
      : ['zsh', 'bash', 'fish', 'terminal'],
  },
  {
    key: 'shell.custom',
    category: 'shell',
    section: 'Execution',
    label: 'Custom shell executable',
    hint: 'Only used when Preferred shell is Custom',
    applies: 'newThread',
    control: {
      type: 'text',
      placeholder: IS_WINDOWS_HOST ? 'C:\\Program Files\\PowerShell\\7\\pwsh.exe' : '/bin/zsh',
      mono: true,
    },
  },
  {
    key: 'shell.timeout',
    category: 'shell',
    section: 'Execution',
    label: 'Command timeout',
    applies: 'newThread',
    control: { type: 'number', min: 10, max: 3600, step: 10, unit: 'sec' },
  },
  {
    key: 'shell.path_prepend',
    category: 'shell',
    section: 'PATH Prepend',
    label: 'PATH directories',
    hint: 'Prepended to PATH for every spawned command',
    applies: 'newThread',
    control: { type: 'list', placeholder: '~/.cargo/bin' },
    keywords: ['path', 'env', 'environment'],
  },
];
