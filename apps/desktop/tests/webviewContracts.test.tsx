import { describe, expect, it, vi } from 'vitest';
import {
  bindWebviewRpcParams,
  isAllowedWebviewRpcMethod,
  mergeComposerInsertText,
  resolveScopedPluginUrl,
  sanitizeWebviewRpcResult,
} from '../src/renderer/components/plugins/sandboxedWebviewHelpers';
import {
  buildDefaultKeybindingMap,
  clearPluginKeybindingRegistry,
  getEffectivePluginChord,
  getPluginKeybindings,
  isCoreChordConflict,
  matchPluginKeybinding,
  normalizeAccelerator,
  registerPluginKeybinding,
  resetAllPluginKeybindingOverrides,
  setPluginKeybindingOverride,
  unregisterPluginKeybinding,
} from '../src/renderer/state/keybindings';
import {
  clearPluginComposerActions,
  getPluginComposerActions,
  registerPluginComposerAction,
  unregisterPluginComposerAction,
  unregisterPluginComposerActionsForView,
} from '../src/renderer/state/composerActions';
import { extractToolResultCards } from '../src/renderer/components/stream/ToolResultCards';
import { formatPermissionDiffEntries } from '../src/renderer/components/plugins/PluginModals';
import { applyPluginThemeById } from '../src/renderer/state/theme';
import type { TobiRpcClient } from '../src/rpc/client';

describe('WebView RPC permissions & param binding (P0-1)', () => {
  it('enforces fs_read and rpc_read_thread for core read-only RPCs', () => {
    // Denied by default when permissions are absent or false
    expect(isAllowedWebviewRpcMethod('acme/demo', 'fs.list')).toBe(false);
    expect(isAllowedWebviewRpcMethod('acme/demo', 'fs.list', {})).toBe(false);
    expect(isAllowedWebviewRpcMethod('acme/demo', 'fs.read', { fs_read: false })).toBe(false);
    expect(isAllowedWebviewRpcMethod('acme/demo', 'git.status', { rpc_read_thread: true })).toBe(
      false,
    );
    expect(isAllowedWebviewRpcMethod('acme/demo', 'context.inspect', { fs_read: true })).toBe(
      false,
    );

    // Allowed when the specific permission is granted
    expect(isAllowedWebviewRpcMethod('acme/demo', 'fs.list', { fs_read: true })).toBe(true);
    expect(isAllowedWebviewRpcMethod('acme/demo', 'fs.read', { fs_read: true })).toBe(true);
    expect(isAllowedWebviewRpcMethod('acme/demo', 'git.diff', { fs_read: true })).toBe(true);
    expect(
      isAllowedWebviewRpcMethod('acme/demo', 'context.inspect', { rpc_read_thread: true }),
    ).toBe(true);
    expect(
      isAllowedWebviewRpcMethod('acme/demo', 'sandbox.session.status', { rpc_read_thread: true }),
    ).toBe(true);
    expect(isAllowedWebviewRpcMethod('acme/demo', 'thread.list', { fs_read: true })).toBe(false);
    expect(isAllowedWebviewRpcMethod('acme/demo', 'thread.get', {})).toBe(false);
    expect(isAllowedWebviewRpcMethod('acme/demo', 'thread.list', { rpc_read_thread: true })).toBe(
      true,
    );
    expect(isAllowedWebviewRpcMethod('acme/demo', 'thread.get', { rpc_read_thread: true })).toBe(
      true,
    );
    // theme.override / theme.clear_override require theme_override permission
    expect(isAllowedWebviewRpcMethod('acme/demo', 'theme.override', { rpc_read_thread: true })).toBe(
      false,
    );
    expect(isAllowedWebviewRpcMethod('acme/demo', 'theme.clear_override', {})).toBe(false);
    expect(isAllowedWebviewRpcMethod('acme/demo', 'theme.override', { theme_override: true })).toBe(
      true,
    );
    expect(
      isAllowedWebviewRpcMethod('acme/demo', 'theme.clear_override', { theme_override: true }),
    ).toBe(true);
    // Write methods remain strictly denied even with rpc_read_thread
    expect(isAllowedWebviewRpcMethod('acme/demo', 'thread.delete', { rpc_read_thread: true })).toBe(
      false,
    );
    expect(isAllowedWebviewRpcMethod('acme/demo', 'turn.start', { rpc_read_thread: true })).toBe(
      false,
    );

    // Plugin's own namespace is allowed; other plugins' namespaces are blocked
    expect(isAllowedWebviewRpcMethod('acme/demo', 'ext.acme.demo.ping', {})).toBe(true);
    expect(isAllowedWebviewRpcMethod('acme/demo', 'ext.other.plug.ping', {})).toBe(false);
  });

  it('binds host thread_id and strips untrusted workspace_root/thread_id on core RPCs', () => {
    const ok = bindWebviewRpcParams(
      'fs.list',
      { path: 'src', workspace_root: '/', thread_id: 'forged-thread' },
      'host-thread-1',
    );
    expect(ok).toEqual({
      ok: true,
      params: { path: 'src', thread_id: 'host-thread-1' },
    });

    const denied = bindWebviewRpcParams('fs.list', { workspace_root: '/' }, null);
    expect(denied.ok).toBe(false);

    // thread.list works without an active host thread and allowlists safe pagination params
    expect(
      bindWebviewRpcParams('thread.list', { limit: 20, cursor: 0, secret: 'nope' }, null),
    ).toEqual({
      ok: true,
      params: { limit: 20, cursor: 0 },
    });

    // thread.get accepts explicit thread_id or falls back to active host thread
    expect(
      bindWebviewRpcParams('thread.get', { thread_id: 'thr_123', extra: 'drop' }, null),
    ).toEqual({
      ok: true,
      params: { thread_id: 'thr_123' },
    });
    expect(bindWebviewRpcParams('thread.get', {}, 'host-thread-1')).toEqual({
      ok: true,
      params: { thread_id: 'host-thread-1' },
    });
    expect(bindWebviewRpcParams('thread.get', {}, null).ok).toBe(false);

    // theme.override / theme.clear_override bind host plugin_id and work without active threadId
    expect(
      bindWebviewRpcParams(
        'theme.override',
        { tokens: { '--primary': '#38bdf8' }, plugin_id: 'forged/other', replace: true },
        null,
        'acme/studio',
      ),
    ).toEqual({
      ok: true,
      params: { tokens: { '--primary': '#38bdf8' }, replace: true, plugin_id: 'acme/studio' },
    });
    expect(
      bindWebviewRpcParams('theme.override', { clear: true }, null, 'acme/studio'),
    ).toEqual({
      ok: true,
      params: { clear: true, plugin_id: 'acme/studio' },
    });
    expect(
      bindWebviewRpcParams('theme.clear_override', { plugin_id: 'forged/other' }, null, 'acme/studio'),
    ).toEqual({
      ok: true,
      params: { plugin_id: 'acme/studio' },
    });

    // Plugin-scoped RPC params pass through untouched
    const ext = bindWebviewRpcParams('ext.acme.demo.ping', { foo: 'bar' }, null);
    expect(ext).toEqual({ ok: true, params: { foo: 'bar' } });
  });

  it('redacts thread.list and thread.get responses to read-only metadata summaries', () => {
    const rawList = {
      threads: [
        {
          thread_id: 'thr_1',
          title: 'Compat Layer',
          workspace_root: '/repo/demo',
          updated_at: 1700000000,
          active_turn_id: null,
          sandbox_backend: 'local-os',
          static_prefix: 'SECRET_SYSTEM_PROMPT',
          api_key: 'sk-secret',
        },
      ],
    };
    expect(sanitizeWebviewRpcResult('thread.list', rawList)).toEqual({
      threads: [
        {
          thread_id: 'thr_1',
          title: 'Compat Layer',
          updated_at: 1700000000,
          workspace: '/repo/demo',
          workspace_root: '/repo/demo',
          project_id: null,
          sandbox_backend: 'local-os',
          active_turn_id: null,
        },
      ],
    });

    expect(
      sanitizeWebviewRpcResult('thread.get', {
        thread_id: 'thr_2',
        title: 'Inspect',
        workspace_root: '/repo/b',
        updated_at: 1700000100,
        sandbox_config: { token: 'secret-token' },
      }),
    ).toEqual({
      thread_id: 'thr_2',
      title: 'Inspect',
      updated_at: 1700000100,
      workspace: '/repo/b',
      workspace_root: '/repo/b',
      project_id: null,
      sandbox_backend: 'local-os',
      active_turn_id: null,
    });
  });
});

describe('Controlled Plugin Keybindings', () => {
  it('rejects core conflicts and invalid accelerators, and supports user rebind/disable', () => {
    clearPluginKeybindingRegistry();
    resetAllPluginKeybindingOverrides();

    expect(normalizeAccelerator('CommandOrControl+Shift+L')).toBe('Ctrl+Shift+L');
    expect(normalizeAccelerator('a')).toBeNull();
    expect(isCoreChordConflict('Ctrl+K')).toBe(true);
    expect(isCoreChordConflict('Ctrl+Shift+P')).toBe(true);
    expect(isCoreChordConflict('Ctrl+Shift+L')).toBe(false);

    const onTrigger = vi.fn();
    // Core conflict rejected
    expect(
      registerPluginKeybinding({
        pluginId: 'acme/compat',
        viewId: 'panel',
        id: 'steal-palette',
        accelerator: 'Ctrl+K',
        label: 'Steal palette',
        onTrigger,
      }),
    ).toEqual({ ok: false, reason: 'conflict' });

    // Fixed core shortcut conflict rejected
    expect(
      registerPluginKeybinding({
        pluginId: 'acme/compat',
        viewId: 'panel',
        id: 'steal-split',
        accelerator: 'Ctrl+D',
        label: 'Steal split',
        onTrigger,
      }),
    ).toEqual({ ok: false, reason: 'conflict' });

    // Non-conflicting registration succeeds
    const ok = registerPluginKeybinding({
      pluginId: 'acme/compat',
      viewId: 'panel',
      id: 'toggle-compat',
      accelerator: 'CommandOrControl+Shift+L',
      label: 'Toggle Compat Panel',
      onTrigger,
    });
    expect(ok).toEqual({
      ok: true,
      fullId: 'acme/compat:toggle-compat',
      chord: 'Ctrl+Shift+L',
    });
    expect(getPluginKeybindings()).toHaveLength(1);

    // Cross-plugin conflict rejected
    expect(
      registerPluginKeybinding({
        pluginId: 'other/plugin',
        viewId: 'v1',
        id: 'dup',
        accelerator: 'Ctrl+Shift+L',
        label: 'Dup',
        onTrigger,
      }),
    ).toEqual({ ok: false, reason: 'conflict' });

    // Trigger matches KeyboardEvent
    const fakeEvent = {
      key: 'l',
      ctrlKey: true,
      shiftKey: true,
      altKey: false,
      metaKey: false,
    } as KeyboardEvent;
    const coreMap = buildDefaultKeybindingMap();
    const matched = matchPluginKeybinding(fakeEvent, coreMap, {
      hasThread: true,
      paletteOpen: false,
    });
    expect(matched?.fullId).toBe('acme/compat:toggle-compat');
    matched?.onTrigger();
    expect(onTrigger).toHaveBeenCalledTimes(1);

    // User disable prevents trigger
    setPluginKeybindingOverride('acme/compat:toggle-compat', '');
    expect(
      getEffectivePluginChord(getPluginKeybindings()[0], undefined, coreMap),
    ).toBe('');
    expect(
      matchPluginKeybinding(fakeEvent, coreMap, { hasThread: true, paletteOpen: false }),
    ).toBeNull();

    // Unregister cleans up
    expect(unregisterPluginKeybinding('acme/compat', 'toggle-compat')).toBe(true);
    expect(getPluginKeybindings()).toHaveLength(0);
    resetAllPluginKeybindingOverrides();
  });
});

describe('WebView Composer Insert helper (tobi:composer:insert)', () => {
  it('appends with smart spacing, supports replace mode, and never empties existing draft on empty input', () => {
    expect(mergeComposerInsertText('', '@"picks/btn.json"')).toBe('@"picks/btn.json"');
    expect(mergeComposerInsertText('Inspect', '@"picks/btn.json"')).toBe(
      'Inspect @"picks/btn.json"',
    );
    expect(mergeComposerInsertText('Inspect ', '@"picks/btn.json"')).toBe(
      'Inspect @"picks/btn.json"',
    );
    expect(mergeComposerInsertText('Old draft', 'New draft', 'replace')).toBe('New draft');
    expect(mergeComposerInsertText('Keep me', '')).toBe('Keep me');
  });
});

describe('Declarative Plugin Composer Actions (tobi:composer:register_action)', () => {
  it('registers, updates, triggers with draft text, and cleans up on unregister/view unmount', () => {
    clearPluginComposerActions();
    const onTrigger = vi.fn();

    const first = registerPluginComposerAction({
      pluginId: 'acme/prompt-polish',
      viewId: 'panel',
      id: 'polish',
      label: 'Polish',
      icon: 'auto_awesome',
      tooltip: 'Optimize prompt',
      onTrigger,
    });
    expect(first?.fullId).toBe('acme/prompt-polish:polish');
    expect(getPluginComposerActions()).toHaveLength(1);

    // Same id updates in place
    registerPluginComposerAction({
      pluginId: 'acme/prompt-polish',
      viewId: 'panel',
      id: 'polish',
      label: 'Polishing…',
      disabled: true,
      onTrigger,
    });
    expect(getPluginComposerActions()).toHaveLength(1);
    expect(getPluginComposerActions()[0].label).toBe('Polishing…');
    expect(getPluginComposerActions()[0].disabled).toBe(true);

    // Trigger forwards current draft text
    getPluginComposerActions()[0].onTrigger('fix this bug');
    expect(onTrigger).toHaveBeenCalledWith('fix this bug');

    // Unregister by view cleans up
    unregisterPluginComposerActionsForView('acme/prompt-polish', 'panel');
    expect(getPluginComposerActions()).toHaveLength(0);

    // Explicit unregister
    registerPluginComposerAction({
      pluginId: 'acme/prompt-polish',
      viewId: 'panel',
      id: 'translate',
      label: 'Translate',
      onTrigger,
    });
    expect(unregisterPluginComposerAction('acme/prompt-polish', 'translate')).toBe(true);
    expect(getPluginComposerActions()).toHaveLength(0);
  });
});

describe('Declarative ToolResult.cards extraction', () => {
  it('extracts file_card items with open_side_panel action and params', () => {
    const cards = extractToolResultCards([
      {
        item_id: 'itm_1',
        kind: 'tool_call',
        status: 'completed',
        tool_name: 'univer_export',
        arguments: {},
        result: {
          ok: true,
          output: 'exported',
          cards: [
            {
              kind: 'file_card',
              title: '销售数据_univer.xlsx',
              subtitle: '6.8 KB · Sheet1',
              path: 'univer-demo/销售数据_univer.xlsx',
              action: {
                type: 'open_side_panel',
                plugin_id: 'tobi-official/dsh-compat',
                view_id: 'sidebar',
                params: { tab: 'dsh-univer-office', contentId: 'u-123' },
              },
            },
            { kind: 'file_card', title: '' }, // invalid empty title skipped
          ],
        },
      },
    ]);
    expect(cards).toHaveLength(1);
    expect(cards[0]).toEqual({
      key: 'itm_1:card:0',
      kind: 'file_card',
      title: '销售数据_univer.xlsx',
      subtitle: '6.8 KB · Sheet1',
      path: 'univer-demo/销售数据_univer.xlsx',
      icon: undefined,
      badge: undefined,
      action: {
        type: 'open_side_panel',
        plugin_id: 'tobi-official/dsh-compat',
        view_id: 'sidebar',
        params: { tab: 'dsh-univer-office', contentId: 'u-123' },
      },
    });
  });
});

describe('Path-prefix plugin UI URL resolution (P0-2)', () => {
  it('does not append ?token= when token is already in the path prefix', () => {
    const resolved = resolveScopedPluginUrl(
      '/plugin-ui/pui_tok.sig/acme/demo/view1/index.html',
      'pui_tok.sig',
      'ws://127.0.0.1:43210/ws',
    );
    expect(resolved).toBe('http://127.0.0.1:43210/plugin-ui/pui_tok.sig/acme/demo/view1/index.html');
  });

  it('appends ?token= fallback only for legacy URLs without path-prefix token', () => {
    const resolved = resolveScopedPluginUrl(
      '/plugin-ui/acme/demo/view1/index.html',
      'pui_tok.sig',
      'ws://127.0.0.1:43210/ws',
    );
    expect(resolved).toBe(
      'http://127.0.0.1:43210/plugin-ui/acme/demo/view1/index.html?token=pui_tok.sig',
    );
  });
});

describe('PermissionDiff formatting (P1-2)', () => {
  it('formats backend dict[str, bool | string[]] and legacy string[] buckets', () => {
    expect(
      formatPermissionDiffEntries({
        fs_write: true,
        network_hosts: ['api.example.com', 'cdn.example.com'],
        fs_read: false,
      }),
    ).toEqual(['fs_write', 'network_hosts: api.example.com, cdn.example.com']);

    expect(formatPermissionDiffEntries(['fs_write', 'sandbox_exec'])).toEqual([
      'fs_write',
      'sandbox_exec',
    ]);

    expect(formatPermissionDiffEntries({})).toEqual([]);
    expect(formatPermissionDiffEntries(null)).toEqual([]);
  });
});

describe('theme.get contract (P1-1)', () => {
  it('applies nested { theme, overrides } response without throwing', async () => {
    const call = vi.fn().mockResolvedValue({
      theme: {
        id: 'acme/midnight:midnight',
        name: 'Midnight',
        appearance: 'dark',
        tokens: { '--primary': '#38bdf8' },
      },
      overrides: { '--secondary': '#818cf8' },
    });
    const fakeClient = { call } as unknown as TobiRpcClient;
    const onBaseThemeChange = vi.fn();

    const result = await applyPluginThemeById(fakeClient, 'acme/midnight:midnight', onBaseThemeChange);
    expect(call).toHaveBeenCalledWith('theme.get', { theme_id: 'acme/midnight:midnight' });
    expect(result.applied?.id).toBe('acme/midnight:midnight');
    expect(result.overrides['--secondary']).toBe('#818cf8');
    expect(onBaseThemeChange).toHaveBeenCalledWith('dark');
  });
});
