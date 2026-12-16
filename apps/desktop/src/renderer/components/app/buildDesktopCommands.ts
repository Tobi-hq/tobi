/**
 * Command Palette desktop action catalog builder for `App.tsx`.
 *
 * Produces global navigation, thread management, and workbench commands
 * with active keybinding hints.
 */
import type { Dispatch, SetStateAction } from 'react';
import { isLocalRestartableTransport, type CliPathStatus, type TransportStatus } from '../../../rpc/client';
import type { Thread } from '../../../rpc/protocol';
import type { DesktopCommand } from '../CommandPalette';
import type { InspectorTabRequest } from '../Inspector';
import type { NavView } from '../LeftRail';
import type { TranslateFn } from '../plugins/pluginsHelpers';
import type { SettingsCategory, SettingsScope } from '../settings/model';
import type { Theme } from './storage';

export interface BuildDesktopCommandsParams {
  t: TranslateFn;
  thread: Thread | null;
  view: NavView;
  pinnedThreads: string[];
  keybindings: Record<string, string>;
  transportStatus: TransportStatus;
  setFolderCollapseCmd: Dispatch<SetStateAction<{ action: 'collapse' | 'expand'; nonce: number } | null>>;
  selectRelativeThread: (delta: 1 | -1) => void;
  goBack: () => void;
  goForward: () => void;
  goNewConversation: (recordHistory?: boolean, targetWorkspaceRoot?: string, projectId?: string) => void;
  focusActiveComposer: () => void;
  setRailCollapsed: Dispatch<SetStateAction<boolean>>;
  setView: Dispatch<SetStateAction<NavView>>;
  setInspectorOpen: Dispatch<SetStateAction<boolean>>;
  setSettingsScope: Dispatch<SetStateAction<SettingsScope>>;
  setSettingsProjectKey: Dispatch<SetStateAction<string | null>>;
  setSettingsInitialCategory: Dispatch<SetStateAction<SettingsCategory | null>>;
  setTheme: Dispatch<SetStateAction<Theme>>;
  setRemoteError: Dispatch<SetStateAction<string | null>>;
  setRemoteModalOpen: Dispatch<SetStateAction<boolean>>;
  restartBackend: () => Promise<void>;
  downloadDiagnostics: () => Promise<void>;
  openInspectorTab: (kind: InspectorTabRequest['kind'], prefill?: string, filePath?: string, autoSubmit?: boolean) => void;
  togglePinThread: (threadId: string) => void;
  toggleUnreadThread: (threadId: string) => void;
  archiveThread: (threadId: string) => void;
  cliPathStatus?: CliPathStatus | null;
  toggleCliPath?: () => Promise<void>;
}

/** Build the ordered list of `DesktopCommand` entries for `CommandPalette`. */
export function buildDesktopCommands({
  t,
  thread,
  view,
  pinnedThreads,
  keybindings,
  transportStatus,
  setFolderCollapseCmd,
  selectRelativeThread,
  goBack,
  goForward,
  goNewConversation,
  focusActiveComposer,
  setRailCollapsed,
  setView,
  setInspectorOpen,
  setSettingsScope,
  setSettingsProjectKey,
  setSettingsInitialCategory,
  setTheme,
  setRemoteError,
  setRemoteModalOpen,
  restartBackend,
  downloadDiagnostics,
  openInspectorTab,
  togglePinThread,
  toggleUnreadThread,
  archiveThread,
  cliPathStatus,
  toggleCliPath,
}: BuildDesktopCommandsParams): DesktopCommand[] {
  const openSettingsCategory = (category: SettingsCategory) => {
    setSettingsScope('user');
    setSettingsProjectKey(null);
    setSettingsInitialCategory(category);
    setView('settings');
  };

  const cmds: DesktopCommand[] = [
    {
      id: 'folders.collapseAll',
      label: t('desktopCmd.collapseFolders'),
      keywords: 'collapse fold sidebar projects folders 全部折叠 文件夹',
      icon: 'unfold_less',
      run: () => setFolderCollapseCmd((prev) => ({ action: 'collapse', nonce: (prev?.nonce ?? 0) + 1 })),
    },
    {
      id: 'folders.expandAll',
      label: t('desktopCmd.expandFolders'),
      keywords: 'expand unfold sidebar projects folders 全部展开 文件夹',
      icon: 'unfold_more',
      run: () => setFolderCollapseCmd((prev) => ({ action: 'expand', nonce: (prev?.nonce ?? 0) + 1 })),
    },
    {
      id: 'thread.next',
      label: t('desktopCmd.nextThread'),
      keywords: 'next conversation session thread 下一 会话',
      icon: 'arrow_downward',
      shortcut: 'Alt+↓',
      run: () => selectRelativeThread(1),
    },
    {
      id: 'thread.prev',
      label: t('desktopCmd.prevThread'),
      keywords: 'previous conversation session thread 上一 会话',
      icon: 'arrow_upward',
      shortcut: 'Alt+↑',
      run: () => selectRelativeThread(-1),
    },
    {
      id: 'nav.back',
      label: t('desktopCmd.goBack'),
      keywords: 'back history navigation 后退',
      icon: 'arrow_back',
      shortcut: 'Ctrl+[',
      run: goBack,
    },
    {
      id: 'nav.forward',
      label: t('desktopCmd.goForward'),
      keywords: 'forward history navigation 前进',
      icon: 'arrow_forward',
      shortcut: 'Ctrl+]',
      run: goForward,
    },
    {
      id: 'thread.new',
      label: t('desktopCmd.newConversation'),
      keywords: 'new chat conversation thread 新建 会话',
      icon: 'edit_square',
      shortcut: keybindings['thread.new'] || 'Ctrl+N',
      run: () => goNewConversation(),
    },
    {
      id: 'ui.sidebar.toggle',
      label: t('desktopCmd.toggleSidebar'),
      keywords: 'sidebar rail toggle left 切换 侧边栏',
      icon: 'dock_to_right',
      shortcut: keybindings['ui.sidebar.toggle'] || 'Ctrl+B',
      run: () => setRailCollapsed((v) => !v),
    },
    {
      id: 'ui.inspector.toggle',
      label: t('desktopCmd.toggleInspector'),
      keywords: 'inspector side panel right workbench 切换 侧面板',
      icon: 'view_sidebar',
      shortcut: 'Ctrl+Shift+B',
      run: () => {
        if (view !== 'conversation') setView('conversation');
        setInspectorOpen((v) => !v);
      },
    },
    {
      id: 'composer.focus',
      label: t('desktopCmd.focusComposer'),
      keywords: 'focus composer input prompt 聚焦 输入框',
      icon: 'edit',
      run: focusActiveComposer,
    },
    {
      id: 'ui.settings',
      label: t('desktopCmd.openSettings'),
      keywords: 'settings preferences config 打开 设置',
      icon: 'settings',
      shortcut: keybindings['ui.settings'] || 'Ctrl+,',
      run: () => openSettingsCategory('general'),
    },
    {
      id: 'ui.keybindings',
      label: t('desktopCmd.openKeybindings'),
      keywords: 'keyboard shortcuts keybindings 打开 快捷键',
      icon: 'keyboard',
      shortcut: 'Ctrl+Shift+/',
      run: () => openSettingsCategory('keyboard'),
    },
    {
      id: 'settings.archived',
      label: t('desktopCmd.openArchived'),
      keywords: 'archived archive restore delete sessions threads conversations 已归档 归档 会话 恢复 删除',
      icon: 'archive',
      run: () => openSettingsCategory('archived'),
    },
    {
      id: 'ui.theme.toggle',
      label: t('desktopCmd.toggleTheme'),
      keywords: 'theme light dark appearance 切换 浅色 深色 主题',
      icon: 'dark_mode',
      run: () => setTheme((prev) => (prev === 'dark' ? 'light' : 'dark')),
    },
    {
      id: 'nav.automations',
      label: t('desktopCmd.openAutomations'),
      keywords: 'automations cron schedule 自动化',
      icon: 'bolt',
      run: () => setView('automations'),
    },
    {
      id: 'nav.plugins',
      label: t('desktopCmd.openPlugins'),
      keywords: 'plugins mcp extensions 插件',
      icon: 'extension',
      run: () => setView('plugins'),
    },
    {
      id: 'remote.connect',
      label: t('desktopCmd.connectRemote'),
      keywords: 'remote server ssh endpoint 远程 服务器',
      icon: 'dns',
      run: () => {
        setRemoteError(null);
        setRemoteModalOpen(true);
      },
    },
    {
      id: 'diagnostics.download',
      label: t('desktopCmd.downloadDiagnostics'),
      keywords: 'diagnostics doctor log export 下载 诊断 日志',
      icon: 'download',
      run: () => void downloadDiagnostics(),
    },
  ];

  if (isLocalRestartableTransport(transportStatus)) {
    cmds.push({
      id: 'server.restart',
      label: t('desktopCmd.restartBackend'),
      keywords: 'restart backend server daemon 重启 后端 服务端',
      icon: 'restart_alt',
      run: () => void restartBackend(),
    });
  }

  if (cliPathStatus?.supported && toggleCliPath) {
    cmds.push({
      id: cliPathStatus.installed ? 'shell.uninstallCliPath' : 'shell.installCliPath',
      label: t(
        cliPathStatus.installed ? 'desktopCmd.uninstallCliPath' : 'desktopCmd.installCliPath',
      ),
      keywords: cliPathStatus.installed
        ? 'shell cli path uninstall remove tobi command terminal 命令行 移除'
        : 'shell cli path install tobi command terminal 命令行 安装',
      icon: 'terminal',
      run: () => void toggleCliPath(),
    });
  }

  if (thread) {
    const isPinned = pinnedThreads.includes(thread.thread_id);
    cmds.splice(
      7,
      0,
      {
        id: 'workbench.newTab',
        label: t('desktopCmd.newTab'),
        keywords: 'new tab workbench launcher 新建 标签页',
        icon: 'add',
        shortcut: 'Ctrl+T',
        run: () => openInspectorTab('launcher'),
      },
      {
        id: 'workbench.nextTab',
        label: t('desktopCmd.nextTab'),
        keywords: 'next tab side panel 下一个 侧面板 标签页',
        icon: 'tab',
        shortcut: 'Ctrl+Tab',
        run: () => openInspectorTab('next_tab'),
      },
      {
        id: 'workbench.prevTab',
        label: t('desktopCmd.prevTab'),
        keywords: 'previous tab side panel 上一个 侧面板 标签页',
        icon: 'tab',
        shortcut: 'Ctrl+Shift+Tab',
        run: () => openInspectorTab('prev_tab'),
      },
      {
        id: 'workbench.terminal',
        label: t('desktopCmd.toggleTerminal'),
        keywords: 'terminal console output 切换 终端',
        icon: 'terminal',
        shortcut: keybindings['ui.drawer.toggle'] || 'Ctrl+J',
        run: () => openInspectorTab('terminal'),
      },
      {
        id: 'workbench.review',
        label: t('desktopCmd.openReview'),
        keywords: 'review git diff changes 变更 审查',
        icon: 'difference',
        run: () => openInspectorTab('review'),
      },
      {
        id: 'workbench.browser',
        label: t('desktopCmd.openBrowser'),
        keywords: 'browser preview web 浏览器',
        icon: 'language',
        run: () => openInspectorTab('browser'),
      },
      {
        id: 'workbench.btw',
        label: t('desktopCmd.openSideQuestion'),
        keywords: 'btw side question 旁路 提问',
        icon: 'chat_add_on',
        run: () => openInspectorTab('btw'),
      },
      {
        id: 'thread.pinToggle',
        label: isPinned ? t('desktopCmd.unpinThread') : t('desktopCmd.pinThread'),
        keywords: 'pin unpin conversation 置顶 会话',
        icon: 'keep',
        shortcut: 'Alt+Shift+P',
        run: () => togglePinThread(thread.thread_id),
      },
      {
        id: 'thread.unreadToggle',
        label: t('desktopCmd.markUnread'),
        keywords: 'unread mark conversation 标为未读 会话',
        icon: 'mark_chat_unread',
        run: () => toggleUnreadThread(thread.thread_id),
      },
      {
        id: 'thread.archive',
        label: t('desktopCmd.archiveThread'),
        keywords: 'archive conversation 归档 会话',
        icon: 'archive',
        shortcut: 'Ctrl+Alt+A',
        run: () => archiveThread(thread.thread_id),
      },
    );
  }

  return cmds;
}
