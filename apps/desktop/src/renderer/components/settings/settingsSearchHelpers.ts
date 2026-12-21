/**
 * settingsSearchHelpers — pure derivation helpers for SettingsView: model
 * option assembly, localized search indexing, project sidebar grouping, and
 * category section grouping.
 */
import type {
  InstalledPluginInfo,
  ProjectSummary,
  ProviderSummary,
} from '../../../rpc/protocol';
import { OPTION_ZH, SETTING_ZH } from '../../i18n';
import type { ProjectSettingsItem } from './projectSettingsHelpers';
import { SETTINGS, type SettingDef, type SettingsCategory } from './model';
import type { SearchPluginHit, SearchSectionHit } from './SearchResults';

// ---------------------------------------------------------------------------
// Types & Constants
// ---------------------------------------------------------------------------

export type SidebarProjectItem = ProjectSettingsItem & { subtitle?: string };

type TranslateFn = (key: never) => string;

const CATEGORY_SYNONYMS: Record<SettingsCategory, string> = {
  general: '通用 general',
  appearance: '外观 主题 壁纸 配色 字体 轮播 appearance theme wallpaper color font typography',
  models: '模型 供应商 model provider',
  context: '上下文 记忆 规则 压缩 context memory compact',
  shell: '终端 shell 命令',
  usage: '用量 预算 价格 cost usage budget',
  server: '服务端 后端 进程 热重载 重启 server backend app-server daemon',
  keyboard: '快捷键 热键 keyboard shortcut',
  automations: '自动化 守护进程 定时 调度 工作树 护栏 automations daemon schedule worktree guardrails',
  extensions: '插件 扩展 mcp theme extensions',
  archived: '归档 已归档 会话 恢复 删除 archived archive restore delete conversations threads',
  storage: '存储 空间 清理 缓存 磁盘 数据库 压缩 storage disk space clean cache vacuum sqlite',
  advanced: '高级 体检 诊断 导出 重置 advanced doctor diagnostics',
  credits:
    '致谢 开源 鸣谢 许可证 第三方 声明 credits acknowledgments open source license notice cordis codex claude opencode',
};

// ---------------------------------------------------------------------------
// Pure Helpers
// ---------------------------------------------------------------------------

/** Build bilingual search keywords per setting key for instant filtering. */
export function buildLocalizedSearchMap(): Record<string, string> {
  const map: Record<string, string> = {};
  for (const s of SETTINGS) {
    const zh = SETTING_ZH[s.key];
    const opts =
      s.control.type === 'select'
        ? s.control.options.map((o) => OPTION_ZH[o] ?? '').join(' ')
        : '';
    map[s.key] = [
      zh?.label ?? '',
      zh?.hint ?? '',
      zh?.section ?? '',
      CATEGORY_SYNONYMS[s.category] ?? '',
      opts,
    ]
      .join(' ')
      .trim();
  }
  return map;
}

/** Find matching special section shortcut hits for the search query. */
export function findSectionSearchHits(query: string, t: TranslateFn): SearchSectionHit[] {
  const tokens = query.trim().toLowerCase().split(/\s+/).filter(Boolean);
  if (tokens.length === 0) return [];
  const catalog: (SearchSectionHit & { keywords: string })[] = [
    {
      id: 'typography',
      category: 'general',
      icon: 'font_download',
      title: t('typography.sectionTitle' as never),
      description: t('typography.sectionDesc' as never),
      keywords: '字体 等宽 思源黑体 font typography inter geist jetbrains mono noto sans sc',
    },
    {
      id: 'server-runtime',
      category: 'server',
      icon: 'restart_alt',
      title: t('server.runtimeTitle' as never),
      description: t('server.runtimeDesc' as never),
      keywords: '后端 服务端 重启 热加载 热重载 backend server restart reload app-server runtime',
    },
    {
      id: 'providers',
      category: 'models',
      icon: 'hub',
      title: t('providers.sectionTitle' as never),
      description: t('onboarding.step2.subtitle' as never),
      keywords: '模型 供应商 接口 密钥 同步 价格 provider model api key pricing sync',
    },
    {
      id: 'keybindings',
      category: 'keyboard',
      icon: 'keyboard',
      title: t('kb.title' as never),
      description: t('kb.hint' as never),
      keywords: '快捷键 热键 按键 keybindings shortcut',
    },
    {
      id: 'automations-daemon',
      category: 'automations',
      icon: 'podcasts',
      title: t('automations.daemonLabel' as never),
      description: t('settings.cat.automationsDesc' as never),
      keywords: '自动化 守护进程 自启 开机 后台 定时 调度 daemon autostart background schedule',
    },
    {
      id: 'extensions',
      category: 'extensions',
      icon: 'extension',
      title: t('settings.cat.extensions' as never),
      description: t('plugins.subtitleInstalled' as never),
      keywords: '插件 扩展 主题 mcp plugins extensions theme hot reload',
    },
    {
      id: 'archived',
      category: 'archived',
      icon: 'archive',
      title: t('settings.cat.archived' as never),
      description: t('settings.cat.archivedDesc' as never),
      keywords: '归档 已归档 会话 恢复 删除 archived archive restore delete conversations threads',
    },
    {
      id: 'storage',
      category: 'storage',
      icon: 'hard_drive',
      title: t('settings.cat.storage' as never),
      description: t('settings.cat.storageDesc' as never),
      keywords: '存储 空间 清理 缓存 磁盘 数据库 压缩 storage disk space clean cache vacuum sqlite',
    },
    {
      id: 'doctor',
      category: 'advanced',
      icon: 'health_and_safety',
      title: t('settings.runDoctor' as never),
      description: 'Doctor check, diagnostics export, and local settings reset.',
      keywords: '体检 诊断 导出 重置 doctor diagnostics export reset advanced',
    },
    {
      id: 'permissions-sandbox',
      category: 'general',
      icon: 'shield',
      title: t('settings.sandboxCard.title' as never),
      description: 'Sandbox backend, Docker resources, command permissions, and env allow/deny.',
      keywords: '沙箱 权限 环境变量 容器 sandbox permissions allow ask deny env docker local-os',
    },
    {
      id: 'agent-compaction',
      category: 'context',
      icon: 'tune',
      title: t('settings.agentCard.title' as never),
      description: 'Agent max steps, temperature, subagent limits, and compaction thresholds.',
      keywords: '智能体 步数 压缩 上下文 预算 子代理 agent max_steps max_tokens compaction budget subagents',
    },
    {
      id: 'tools-shell',
      category: 'shell',
      icon: 'terminal',
      title: t('settings.toolsCard.title' as never),
      description: 'Preferred shell, read limits, shell timeout, and search skip directories.',
      keywords: '终端 工具 搜索 跳过目录 shell preferred read_max_lines shell_timeout extra_skip_dirs max_matches',
    },
    {
      id: 'network-resilience',
      category: 'advanced',
      icon: 'cloud_sync',
      title: t('settings.networkCard.title' as never),
      description: 'Retry backoff, offline pricing, and trace redaction patterns.',
      keywords: '重试 退避 离线 脱敏 导出 retry backoff pricing offline trace redact sensitive',
    },
    {
      id: 'credits',
      category: 'credits',
      icon: 'auto_awesome',
      title: t('settings.cat.credits' as never),
      description: t('settings.cat.creditsDesc' as never),
      keywords:
        '致谢 开源 鸣谢 许可证 协议 第三方 声明 credits acknowledgments open source license notice cordis codex claude opencode',
    },
  ];
  return catalog.filter((item) => {
    const hay = `${item.title} ${item.description} ${item.keywords}`.toLowerCase();
    return tokens.every((tok) => hay.includes(tok));
  });
}

/** Find installed plugins whose settings or secret schemas match the query. */
export function findPluginSearchHits(
  installedPlugins: InstalledPluginInfo[],
  query: string,
): SearchPluginHit[] {
  const q = query.trim().toLowerCase();
  if (!q) return [];
  const hits: SearchPluginHit[] = [];
  for (const p of installedPlugins) {
    const sKeys = Object.entries(p.settings_schema ?? {})
      .filter(([k, s]) =>
        [k, s.title ?? '', s.description ?? '', p.name ?? p.plugin_id]
          .join(' ')
          .toLowerCase()
          .includes(q),
      )
      .map(([k]) => k);
    const secKeys = Object.entries(p.secrets_schema ?? {})
      .filter(([k, s]) =>
        [k, s.title ?? '', s.description ?? '', p.name ?? p.plugin_id]
          .join(' ')
          .toLowerCase()
          .includes(q),
      )
      .map(([k]) => k);
    if (sKeys.length > 0 || secKeys.length > 0) {
      hits.push({ plugin: p, matchingSettingKeys: sKeys, matchingSecretKeys: secKeys });
    }
  }
  return hits;
}

function normalizePathKey(p: string): string {
  const cleaned = (p || '').trim().replace(/[\\/]+$/, '');
  return /^[A-Za-z]:/.test(cleaned) ? cleaned.toLowerCase() : cleaned;
}

function pathBasename(p: string): string {
  const cleaned = (p || '').trim().replace(/[\\/]+$/, '');
  const parts = cleaned.split(/[\\/]/).filter(Boolean);
  return parts[parts.length - 1] ?? cleaned;
}

function parentPathHint(p: string): string {
  const cleaned = (p || '').trim().replace(/[\\/]+$/, '');
  const parts = cleaned.split(/[\\/]/).filter(Boolean);
  if (parts.length <= 1) return '';
  return parts.slice(Math.max(0, parts.length - 3), parts.length - 1).join('/');
}

/** Merge managed multi-root projects and legacy workspace folders for the rail. */
export function buildSidebarProjects(
  managedProjects: ProjectSummary[],
  workspaceFolders: string[],
): SidebarProjectItem[] {
  const covered = new Set<string>();
  const items: SidebarProjectItem[] = [];
  for (const mp of managedProjects) {
    for (const f of mp.folders) covered.add(normalizePathKey(f.path));
    items.push({
      key: `proj:${mp.project_id}`,
      projectId: mp.project_id,
      name: mp.name,
      folders: mp.folders,
    });
  }
  for (const ws of workspaceFolders) {
    const clean = ws.trim();
    if (!clean) continue;
    const k = normalizePathKey(clean);
    if (covered.has(k)) continue;
    covered.add(k);
    items.push({
      key: `legacy:${k}`,
      projectId: null,
      name: pathBasename(clean),
      folders: [{ path: clean, is_primary: true, readonly: false }],
      legacyRoot: clean,
    });
  }
  const nameCounts = new Map<string, number>();
  for (const item of items) {
    const low = item.name.toLowerCase();
    nameCounts.set(low, (nameCounts.get(low) ?? 0) + 1);
  }
  for (const item of items) {
    if ((nameCounts.get(item.name.toLowerCase()) ?? 0) > 1 && item.folders[0]?.path) {
      item.subtitle = parentPathHint(item.folders[0].path) || item.folders[0].path;
    }
  }
  return items;
}

/** Filter sidebar projects matching all query tokens. */
export function findProjectSearchHits(
  sidebarProjects: SidebarProjectItem[],
  query: string,
): SidebarProjectItem[] {
  const tokens = query.trim().toLowerCase().split(/\s+/).filter(Boolean);
  if (tokens.length === 0) return [];
  return sidebarProjects.filter((proj) => {
    const hay = [
      proj.name,
      proj.subtitle ?? '',
      ...proj.folders.map((f) => f.path),
      '项目 文件夹 project folder',
    ]
      .join(' ')
      .toLowerCase();
    return tokens.every((tok) => hay.includes(tok));
  });
}

/** Group declarative settings by section for the given category. */
export function groupCategorySettings(category: SettingsCategory): [string, SettingDef[]][] {
  const map = new Map<string, SettingDef[]>();
  const customRenderedKeys =
    category === 'general' ? new Set(['ui.font_family', 'ui.code_font']) : null;
  for (const s of SETTINGS) {
    if (s.category !== category) continue;
    if (customRenderedKeys?.has(s.key)) continue;
    const list = map.get(s.section);
    if (list) list.push(s);
    else map.set(s.section, [s]);
  }
  return Array.from(map.entries());
}

/** Assemble `"provider / model"` picker options and resolved default option. */
export function buildModelOptionsFromProviders(
  providers: ProviderSummary[],
  defaultProvider: string | undefined,
  defaultModel: string | undefined,
  synced: Record<string, string[]>,
  hidden: Record<string, string[]>,
): { options: string[]; defOption: string; seen: Set<string> } {
  const sortedProviders = [...providers].sort(
    (a, b) => Number(Boolean(b.is_default)) - Number(Boolean(a.is_default)),
  );
  const options: string[] = [];
  const seen = new Set<string>();
  for (const p of sortedProviders) {
    const hiddenSet = new Set(hidden[p.name] ?? []);
    const ids = Array.from(
      new Set(
        [p.default_model, ...(synced[p.name] ?? [])].filter(
          (id): id is string => Boolean(id && id.trim()),
        ),
      ),
    );
    for (const id of ids) {
      if (hiddenSet.has(id) && id !== p.default_model) continue;
      const opt = `${p.name} / ${id}`;
      if (!seen.has(opt)) {
        seen.add(opt);
        options.push(opt);
      }
    }
  }
  const defProv =
    providers.find((p) => p.is_default) ?? providers.find((p) => p.name === defaultProvider);
  const defModel =
    (defaultModel && (!defProv || !defProv.default_model)
      ? defaultModel
      : defProv?.default_model || defaultModel) || '';
  let defOption = defProv && defModel ? `${defProv.name} / ${defModel}` : '';
  if (defOption && !seen.has(defOption)) {
    seen.add(defOption);
    options.unshift(defOption);
  }
  if (!defOption) defOption = options[0] ?? '';
  return { options, defOption, seen };
}
