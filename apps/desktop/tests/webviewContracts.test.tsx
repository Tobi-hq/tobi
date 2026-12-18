import { describe, expect, it, vi } from 'vitest';
import {
  bindWebviewRpcParams,
  isAllowedWebviewRpcMethod,
  resolveScopedPluginUrl,
} from '../src/renderer/components/plugins/sandboxedWebviewHelpers';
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

    // Plugin-scoped RPC params pass through untouched
    const ext = bindWebviewRpcParams('ext.acme.demo.ping', { foo: 'bar' }, null);
    expect(ext).toEqual({ ok: true, params: { foo: 'bar' } });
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
