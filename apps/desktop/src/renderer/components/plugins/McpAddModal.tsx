/**
 * McpAddModal — modal form for registering a new stdio, HTTP, or SSE MCP
 * server with optional environment variables and user/project scope.
 */
import { useEffect, useState } from 'react';
import type { TobiRpcClient } from '../../../rpc/client';
import type { McpServerRecord } from '../../../rpc/protocol';
import { useI18n } from '../../i18n';
import { Button, Modal, ScrollableTextarea, Segmented, useFeedback } from '../ui';
import { parseEnvInput, splitCommandArgs } from './pluginsHelpers';

// ---------------------------------------------------------------------------
// Primary Export
// ---------------------------------------------------------------------------

/** Modal dialog for adding an MCP server via `mcp.add`. */
export function McpAddModal({
  client,
  open,
  workspaceRoot,
  onClose,
  onAdded,
}: {
  client: TobiRpcClient;
  open: boolean;
  workspaceRoot?: string | null;
  onClose: () => void;
  onAdded: (res: { name: string; requires_new_thread: boolean; servers: McpServerRecord[] }) => void;
}) {
  const { t } = useI18n();
  const { toast } = useFeedback();
  const [name, setName] = useState('');
  const [transport, setTransport] = useState<'stdio' | 'http' | 'sse'>('stdio');
  const [command, setCommand] = useState('');
  const [argsText, setArgsText] = useState('');
  const [url, setUrl] = useState('');
  const [envText, setEnvText] = useState('');
  const [scope, setScope] = useState<'user' | 'project'>('user');
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (open) {
      setError(null);
      if (!workspaceRoot && scope === 'project') setScope('user');
    }
  }, [open, scope, workspaceRoot]);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    const cleanName = name.trim();
    if (!/^[a-zA-Z0-9._-]+$/.test(cleanName)) {
      setError(t('plugins.mcpNameError'));
      return;
    }
    if (transport === 'stdio' && !command.trim()) {
      setError(t('plugins.mcpMissingCommand'));
      return;
    }
    if (transport !== 'stdio' && !url.trim()) {
      setError(t('plugins.mcpMissingUrl'));
      return;
    }
    const env = parseEnvInput(envText);
    if (!env) {
      setError(t('plugins.mcpEnvInvalid'));
      return;
    }

    setSaving(true);
    setError(null);
    try {
      const res = await client.call('mcp.add', {
        name: cleanName,
        transport,
        ...(transport === 'stdio'
          ? {
              command: command.trim(),
              args: splitCommandArgs(argsText),
            }
          : {
              url: url.trim(),
            }),
        ...(Object.keys(env).length > 0 ? { env } : {}),
        scope: workspaceRoot ? scope : 'user',
        ...(workspaceRoot ? { workspace_root: workspaceRoot } : {}),
        enabled: true,
      });
      setName('');
      setCommand('');
      setArgsText('');
      setUrl('');
      setEnvText('');
      toast(t('common.saved'));
      onAdded(res);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setSaving(false);
    }
  };

  return (
    <Modal
      open={open}
      onClose={onClose}
      title={t('plugins.mcpAddTitle')}
      subtitle={t('plugins.mcpAddSubtitle')}
      icon="dns"
      width="max-w-lg"
    >
      <form onSubmit={(e) => void handleSubmit(e)} className="flex flex-col gap-gutter-sm">
        <label className="flex flex-col gap-1">
          <span className="font-label text-label-sm text-on-surface-variant">{t('plugins.mcpName')}</span>
          <input
            type="text"
            value={name}
            onChange={(e) => setName(e.target.value)}
            placeholder={t('plugins.mcpNamePlaceholder')}
            className="rounded border border-hairline bg-surface-container-low px-gutter-sm py-1 font-code text-code-md text-on-surface focus:border-primary focus:outline-none"
          />
        </label>

        <div className="flex flex-col gap-1">
          <span className="font-label text-label-sm text-on-surface-variant">{t('plugins.mcpTransport')}</span>
          <Segmented
            label={t('plugins.mcpTransport')}
            value={transport}
            onChange={setTransport}
            options={[
              { value: 'stdio', label: 'stdio' },
              { value: 'http', label: 'http' },
              { value: 'sse', label: 'sse' },
            ]}
          />
        </div>

        {transport === 'stdio' ? (
          <>
            <label className="flex flex-col gap-1">
              <span className="font-label text-label-sm text-on-surface-variant">
                {t('plugins.mcpCommand')}
              </span>
              <input
                type="text"
                value={command}
                onChange={(e) => setCommand(e.target.value)}
                placeholder={t('plugins.mcpCommandPlaceholder')}
                className="rounded border border-hairline bg-surface-container-low px-gutter-sm py-1 font-code text-code-md text-on-surface focus:border-primary focus:outline-none"
              />
            </label>
            <label className="flex flex-col gap-1">
              <span className="font-label text-label-sm text-on-surface-variant">
                {t('plugins.mcpArgs')}
              </span>
              <input
                type="text"
                value={argsText}
                onChange={(e) => setArgsText(e.target.value)}
                placeholder={t('plugins.mcpArgsPlaceholder')}
                className="rounded border border-hairline bg-surface-container-low px-gutter-sm py-1 font-code text-code-md text-on-surface focus:border-primary focus:outline-none"
              />
            </label>
          </>
        ) : (
          <label className="flex flex-col gap-1">
            <span className="font-label text-label-sm text-on-surface-variant">
              {t('plugins.mcpUrl')}
            </span>
            <input
              type="url"
              value={url}
              onChange={(e) => setUrl(e.target.value)}
              placeholder={t('plugins.mcpUrlPlaceholder')}
              className="rounded border border-hairline bg-surface-container-low px-gutter-sm py-1 font-code text-code-md text-on-surface focus:border-primary focus:outline-none"
            />
          </label>
        )}

        <label className="flex flex-col gap-1">
          <span className="font-label text-label-sm text-on-surface-variant">{t('plugins.mcpEnv')}</span>
          <ScrollableTextarea
            rows={3}
            value={envText}
            onChange={(e) => setEnvText(e.target.value)}
            placeholder={t('plugins.mcpEnvPlaceholder')}
            className="w-full rounded border border-hairline bg-surface-container-low px-gutter-sm py-1 font-code text-code-sm text-on-surface focus:border-primary focus:outline-none"
          />
        </label>

        {workspaceRoot && (
          <div className="flex flex-col gap-1">
            <span className="font-label text-label-sm text-on-surface-variant">
              {t('plugins.mcpScope')}
            </span>
            <Segmented
              label={t('plugins.mcpScope')}
              value={scope}
              onChange={setScope}
              options={[
                { value: 'user', label: t('plugins.mcpScopeUser') },
                { value: 'project', label: t('plugins.mcpScopeProject') },
              ]}
            />
          </div>
        )}

        {error && <p className="font-body text-body-sm text-diff-del">{error}</p>}

        <div className="mt-gutter-xs flex items-center justify-end gap-gutter-xs">
          <Button type="button" variant="secondary" size="sm" onClick={onClose}>
            {t('plugins.mcpCancel')}
          </Button>
          <Button type="submit" variant="primary" size="sm" loading={saving}>
            {t('plugins.mcpSave')}
          </Button>
        </div>
      </form>
    </Modal>
  );
}

// ---------------------------------------------------------------------------
