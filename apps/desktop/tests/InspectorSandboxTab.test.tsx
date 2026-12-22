import { act, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';
import type { TobiRpcClient } from '../src/rpc/client';
import type { SandboxEnvStatus, SandboxSessionStatus } from '../src/rpc/protocol';
import { InspectorSandboxTab } from '../src/renderer/components/inspector/InspectorSandboxTab';
import { renderWithI18n } from './testUtils';

const SHA = 'a'.repeat(64);

const FULL_CAPS = {
  env_build: true,
  snapshots: true,
  fork: true,
  artifact_relay: true,
  persistent_root: '/data',
};

function makeStatus(overrides: Partial<SandboxEnvStatus> = {}): SandboxEnvStatus {
  return {
    workspace_root: '/ws/demo',
    backend_id: 'oci-local',
    env_file: '/ws/demo/.tobi/env.yaml',
    present: true,
    trusted: true,
    trust_state: 'trusted',
    sha256: SHA,
    recorded_sha256: SHA,
    changed: false,
    validation_error: null,
    env_hash: 'abc123def456',
    base_image: 'python:3.12-slim',
    dockerfile: null,
    deps_dir: '/data/tobi-deps',
    lockfiles: ['uv.lock'],
    artifacts: ['dist', 'build'],
    full_vars: {},
    secret_keys: { build: [], runtime: [] },
    ports: [3000],
    keep_previous_bases: 1,
    capabilities: { ...FULL_CAPS },
    runtime: { available: true, engine: 'docker', version: '27.0' },
    base: { up_to_date: true, image_ref: 'tobi-env/demo:abc123def456' },
    stale: false,
    gc_candidates: ['tobi-env/demo:oldhash'],
    ...overrides,
  };
}

const METRICS = {
  thread_id: 'thr_1',
  backend_id: 'oci-local',
  fs_mode: 'proxied',
  state: 'ready',
  sampled_at: '2026-01-01T00:00:00Z',
  probe_latency_ms: 4,
  cpu_percent: 12.5,
  cpu_count: 4,
  load_avg: [0.5],
  mem_used_bytes: 1024,
  mem_total_bytes: 4096,
  mem_percent: 25,
  disk_used_bytes: 2048,
  disk_total_bytes: 8192,
  disk_percent: 25,
  uptime_s: 60,
  process_count: 3,
};

const SANDBOX_STATUS: SandboxSessionStatus = {
  thread_id: 'thr_1',
  backend_id: 'oci-local',
  session_id: 'sess_1',
  state: 'ready',
  fs_mode: 'proxied',
  supports_port_forward: false,
  supports_file_sync: false,
};

type CallImpl = (method: string, params?: Record<string, unknown>) => unknown;

function createSandboxClient(impl: CallImpl) {
  const listeners = new Set<(msg: { jsonrpc: '2.0'; method: string; params: unknown }) => void>();
  const call = vi.fn(async (method: string, params?: Record<string, unknown>) => impl(method, params));
  const client = {
    call,
    onNotification: vi.fn(
      (listener: (msg: { jsonrpc: '2.0'; method: string; params: unknown }) => void) => {
        listeners.add(listener);
        return () => listeners.delete(listener);
      },
    ),
    onStatus: vi.fn(() => () => {}),
  } as unknown as TobiRpcClient;
  const emit = (method: string, params: Record<string, unknown>) => {
    for (const listener of [...listeners]) {
      listener({ jsonrpc: '2.0', method, params });
    }
  };
  return { call, client, emit };
}

function renderTab(
  client: TobiRpcClient,
  sandboxStatus: SandboxSessionStatus | null = SANDBOX_STATUS,
) {
  return renderWithI18n(
    <InspectorSandboxTab
      client={client}
      threadId="thr_1"
      workspaceRoot="/ws/demo"
      sandboxStatus={sandboxStatus}
      sandboxBusy={false}
      onSetSandboxBusy={vi.fn()}
      onSetSandboxStatus={vi.fn()}
    />,
  );
}

function baseImpl(extra?: CallImpl): CallImpl {
  return (method, params) => {
    if (extra) {
      const res = extra(method, params);
      if (res !== undefined) return res;
    }
    switch (method) {
      case 'sandbox.metrics':
        return METRICS;
      case 'sandbox.env.status':
        return makeStatus();
      case 'sandbox.snapshot.list':
        return { backend_id: 'oci-local', snapshots: [] };
      case 'sandbox.env.packages.list':
        return {
          workspace_root: '/ws/demo',
          backend_id: 'oci-local',
          managers: [{ manager: 'uv', packages: [{ name: 'pytest', version: '8.0' }] }],
        };
      default:
        return {};
    }
  };
}

describe('InspectorSandboxTab — Scale API GUI', () => {
  it('keeps live metrics/controls and trusts an untrusted env.yaml via RPC', async () => {
    const user = userEvent.setup();
    let trusted = false;
    const { call, client } = createSandboxClient(
      baseImpl((method, params) => {
        if (method === 'sandbox.env.status') {
          return makeStatus({
            trusted,
            trust_state: trusted ? 'trusted' : 'untrusted',
            recorded_sha256: trusted ? SHA : null,
          });
        }
        if (method === 'sandbox.env.trust') {
          trusted = true;
          return {
            workspace_root: params?.workspace_root,
            sha256: params?.sha256,
            trusted: true,
            trusted_at: '2026-01-01T00:00:00Z',
          };
        }
        return undefined;
      }),
    );

    renderTab(client);

    await waitFor(() => {
      expect(call).toHaveBeenCalledWith(
        'sandbox.env.status',
        expect.objectContaining({ workspace_root: '/ws/demo' }),
      );
    });

    // Existing live monitoring and controls remain intact.
    expect(screen.getByText('Performance Metrics')).toBeInTheDocument();
    expect((await screen.findAllByText('docker 27.0')).length).toBeGreaterThan(0);
    expect(screen.getByText('python:3.12-slim')).toBeInTheDocument();
    expect(screen.getByText('Untrusted')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Suspend' })).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'Trust env.yaml' }));
    await waitFor(() => {
      expect(call).toHaveBeenCalledWith('sandbox.env.trust', {
        workspace_root: '/ws/demo',
        sha256: SHA,
      });
    });
    expect(await screen.findByText('Trusted')).toBeInTheDocument();
  });

  it('streams build logs from notifications and runs GC through RPC', async () => {
    const user = userEvent.setup();
    let resolveBuild: ((value: unknown) => void) | null = null;
    const { call, client, emit } = createSandboxClient(
      baseImpl((method) => {
        if (method === 'sandbox.env.build') {
          return new Promise((resolve) => {
            resolveBuild = resolve;
          });
        }
        if (method === 'sandbox.env.gc') {
          return {
            removed_images: ['tobi-env/demo:oldhash'],
            removed_containers: ['ctr-1'],
            removed_volumes: [],
            skipped: ['in-use'],
          };
        }
        return undefined;
      }),
    );

    renderTab(client);
    expect(await screen.findByText('Environment & Base Image')).toBeInTheDocument();
    expect(await screen.findByText('python:3.12-slim')).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'Build base' }));
    await waitFor(() => {
      expect(call).toHaveBeenCalledWith(
        'sandbox.env.build',
        expect.objectContaining({
          workspace_root: '/ws/demo',
          backend_id: 'oci-local',
          force: false,
          gc_old: true,
        }),
      );
    });

    act(() => {
      emit('sandbox.env.build.started', {
        workspace_root: '/ws/demo',
        backend_id: 'oci-local',
        env_hash: 'abc123def456',
        force: false,
      });
      emit('sandbox.env.build.log', {
        workspace_root: '/ws/demo',
        backend_id: 'oci-local',
        env_hash: 'abc123def456',
        line: 'step 1/2: base image',
        seq: 1,
      });
      emit('sandbox.env.build.log', {
        workspace_root: '/ws/demo',
        backend_id: 'oci-local',
        env_hash: 'abc123def456',
        line: 'step 2/2: setup done',
        seq: 2,
      });
    });

    const logBox = await screen.findByTestId('sandbox-build-logs');
    expect(logBox).toHaveTextContent('step 1/2: base image');
    expect(logBox).toHaveTextContent('step 2/2: setup done');

    await act(async () => {
      resolveBuild?.({
        workspace_root: '/ws/demo',
        backend_id: 'oci-local',
        env_hash: 'abc123def456',
        ok: true,
        image_ref: 'tobi-env/demo:abc123def456',
        logs: 'step 1/2: base image\nstep 2/2: setup done',
        gc_removed: ['tobi-env/demo:oldhash'],
      });
    });

    expect(
      await screen.findByText('Built tobi-env/demo:abc123def456'),
    ).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'Clean old images (GC)' }));
    await waitFor(() => {
      expect(call).toHaveBeenCalledWith('sandbox.env.gc', {
        workspace_root: '/ws/demo',
        backend_id: 'oci-local',
        prune_orphans: true,
      });
    });
    expect(await screen.findByText('ctr-1')).toBeInTheDocument();
  });

  it('disables capability-gated actions and reports missing capabilities honestly', async () => {
    const { call, client } = createSandboxClient(
      baseImpl((method) => {
        if (method === 'sandbox.env.status') {
          return makeStatus({
            capabilities: {
              env_build: false,
              snapshots: false,
              fork: false,
              artifact_relay: false,
              persistent_root: '/data',
            },
            runtime: { available: false, engine: null, version: null },
            stale: true,
          });
        }
        return undefined;
      }),
    );

    renderTab(client);

    expect((await screen.findAllByText('Runtime unavailable')).length).toBeGreaterThan(0);
    expect(screen.getByText('Out of sync')).toBeInTheDocument();
    expect(
      screen.getByText('This sandbox backend does not support env builds.'),
    ).toBeInTheDocument();
    expect(
      screen.getByText('This sandbox backend does not support snapshots.'),
    ).toBeInTheDocument();
    expect(
      screen.getByText('This sandbox backend does not support fork/scale.'),
    ).toBeInTheDocument();
    expect(
      screen.getByText('This sandbox backend does not support artifact export.'),
    ).toBeInTheDocument();

    expect(screen.getByRole('button', { name: 'Build base' })).toBeDisabled();
    expect(screen.getByRole('button', { name: 'Rebuild base' })).toBeDisabled();
    expect(screen.getByRole('button', { name: 'Clean old images (GC)' })).toBeDisabled();
    expect(screen.getByRole('button', { name: 'Save snapshot' })).toBeDisabled();
    expect(screen.getByRole('button', { name: 'Fork instances' })).toBeDisabled();
    expect(screen.getByRole('button', { name: 'Export artifacts' })).toBeDisabled();
    expect(screen.getByLabelText('Snapshot name')).toBeDisabled();
    expect(screen.getByLabelText('Packages (comma or space separated)')).toBeDisabled();
    expect(call).not.toHaveBeenCalledWith('sandbox.snapshot.list', expect.anything());
    expect(call).not.toHaveBeenCalledWith('sandbox.env.packages.list', expect.anything());
    expect(call).not.toHaveBeenCalledWith('sandbox.env.build', expect.anything());
    expect(call).not.toHaveBeenCalledWith('sandbox.fork', expect.anything());
    expect(call).not.toHaveBeenCalledWith('sandbox.artifact.export', expect.anything());
  });

  it('drives snapshots, fork/scale, package mutation, and artifact export via RPC', async () => {
    const user = userEvent.setup();
    const { call, client } = createSandboxClient(
      baseImpl((method) => {
        if (method === 'sandbox.snapshot.list') {
          return {
            backend_id: 'oci-local',
            snapshots: [
              { snapshot_id: 'snap-1', name: 'base', env_hash: 'abc123def456', includes_tier2: true },
            ],
          };
        }
        if (method === 'sandbox.snapshot.save') {
          return {
            snapshot_id: 'snap-2',
            name: 'test-snap',
            backend_id: 'oci-local',
            thread_id: 'thr_1',
            includes_tier2: true,
          };
        }
        if (method === 'sandbox.snapshot.delete') {
          return { backend_id: 'oci-local', snapshot_id: 'snap-1', deleted: true };
        }
        if (method === 'sandbox.fork') {
          return {
            backend_id: 'oci-local',
            count: 2,
            workspace_mode: 'worktree',
            instances: [
              { instance_id: 'inst-1', workspace_mode: 'worktree' },
              { instance_id: 'inst-2', workspace_mode: 'worktree' },
            ],
            relay_id: 'relay-1',
          };
        }
        if (method === 'sandbox.env.packages.mutate') {
          return {
            workspace_root: '/ws/demo',
            manager: 'uv',
            action: 'add',
            ok: true,
            changed: ['add:rich'],
            lockfiles: ['uv.lock'],
            logs: 'uv ok',
          };
        }
        if (method === 'sandbox.artifact.export') {
          return {
            thread_id: 'thr_1',
            backend_id: 'oci-local',
            destination: 'host',
            files: [{ path: 'dist/app.js', size_bytes: 1024 }],
            total_bytes: 1024,
          };
        }
        return undefined;
      }),
    );

    renderTab(client);

    expect(await screen.findByText(/snap-1/)).toBeInTheDocument();
    expect(await screen.findByText('pytest 8.0')).toBeInTheDocument();

    // Save snapshot → RPC → refresh list.
    await user.type(screen.getByLabelText('Snapshot name'), 'test-snap');
    await user.click(screen.getByRole('button', { name: 'Save snapshot' }));
    await waitFor(() => {
      expect(call).toHaveBeenCalledWith('sandbox.snapshot.save', {
        thread_id: 'thr_1',
        name: 'test-snap',
        include_tier2: true,
      });
    });
    expect(await screen.findByText('Saved snapshot snap-2')).toBeInTheDocument();

    // Fork / Scale with count + relay artifacts.
    const countInput = screen.getByLabelText('Instances');
    await user.clear(countInput);
    await user.type(countInput, '2');
    await user.click(screen.getByLabelText('Relay tier-2 artifacts'));
    await user.click(screen.getByRole('button', { name: 'Fork instances' }));
    await waitFor(() => {
      expect(call).toHaveBeenCalledWith('sandbox.fork', {
        source_thread_id: 'thr_1',
        count: 2,
        workspace_mode: 'worktree',
        relay_artifacts: true,
      });
    });
    expect(await screen.findByText(/inst-1/)).toBeInTheDocument();
    expect(screen.getByText(/inst-2/)).toBeInTheDocument();
    expect(screen.getByText(/relay-1/)).toBeInTheDocument();

    // Package mutation.
    await user.type(
      screen.getByLabelText('Packages (comma or space separated)'),
      'rich, httpx',
    );
    await user.click(screen.getByRole('button', { name: 'Apply change' }));
    await waitFor(() => {
      expect(call).toHaveBeenCalledWith('sandbox.env.packages.mutate', {
        workspace_root: '/ws/demo',
        backend_id: 'oci-local',
        manager: 'uv',
        action: 'add',
        packages: ['rich', 'httpx'],
        dev: false,
        rebuild_base: true,
      });
    });
    expect(await screen.findByText('add:rich')).toBeInTheDocument();
    expect(screen.getByText('uv ok')).toBeInTheDocument();

    // Artifact export.
    await user.click(screen.getByRole('button', { name: 'Export artifacts' }));
    await waitFor(() => {
      expect(call).toHaveBeenCalledWith('sandbox.artifact.export', {
        thread_id: 'thr_1',
        paths: undefined,
        destination: 'host',
      });
    });
    expect(await screen.findByText('dist/app.js')).toBeInTheDocument();
    expect(screen.getByText('Exported 1 file(s), 1 KB')).toBeInTheDocument();
  });
});
