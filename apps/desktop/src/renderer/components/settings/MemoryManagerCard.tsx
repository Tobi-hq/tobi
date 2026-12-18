/**
 * MemoryManagerCard — Pure-RPC visual manager for persistent project and
 * global Markdown memory files (`memory.list` / `read` / `write` / `delete`).
 */
import { useCallback, useEffect, useMemo, useState } from 'react';
import type { TobiRpcClient } from '../../../rpc/client';
import { useI18n } from '../../i18n';
import { Button, EmptyState, Icon, Select, Tag, cx, useFeedback } from '../ui';

interface MemoryFileItem {
  scope: 'project' | 'global';
  name: string;
  path: string;
  lines: number;
  size_bytes: number;
  updated_at: number;
}

interface Props {
  client: TobiRpcClient;
  workspaceFolders?: string[];
  onNotice?: (msg: string | null) => void;
}

function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  return `${(bytes / 1024).toFixed(1)} KB`;
}

function folderLabel(p: string): string {
  const clean = p.replace(/[\\/]+$/, '');
  const parts = clean.split(/[\\/]/).filter(Boolean);
  return parts[parts.length - 1] || p;
}

/** Displays, edits, creates, and deletes persistent agent memory files via RPC. */
export function MemoryManagerCard({ client, workspaceFolders = [], onNotice }: Props) {
  const { t } = useI18n();
  const { toast } = useFeedback();
  const [scopeFilter, setScopeFilter] = useState<'all' | 'project' | 'global'>('all');
  const [selectedWorkspace, setSelectedWorkspace] = useState<string>(workspaceFolders[0] ?? '');
  const [files, setFiles] = useState<MemoryFileItem[]>([]);
  const [loading, setLoading] = useState(false);
  const [confirmDeleteKey, setConfirmDeleteKey] = useState<string | null>(null);

  // Editor state (either editing an existing file or creating a new one)
  const [editing, setEditing] = useState<{
    mode: 'edit' | 'create';
    scope: 'project' | 'global';
    name: string;
    content: string;
  } | null>(null);
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    if (!selectedWorkspace && workspaceFolders.length > 0) {
      setSelectedWorkspace(workspaceFolders[0]);
    }
  }, [selectedWorkspace, workspaceFolders]);

  const loadFiles = useCallback(async () => {
    setLoading(true);
    try {
      const res = await client.call('memory.list', {
        scope: scopeFilter,
        workspace_root: selectedWorkspace || undefined,
      });
      setFiles(res.files ?? []);
    } catch (e) {
      onNotice?.(e instanceof Error ? e.message : String(e));
    } finally {
      setLoading(false);
    }
  }, [client, onNotice, scopeFilter, selectedWorkspace]);

  useEffect(() => {
    void loadFiles();
  }, [loadFiles]);

  const workspaceOptions = useMemo(
    () =>
      workspaceFolders.map((ws) => ({
        value: ws,
        label: folderLabel(ws),
      })),
    [workspaceFolders],
  );

  async function handleEdit(item: MemoryFileItem) {
    try {
      const res = await client.call('memory.read', {
        scope: item.scope,
        name: item.name,
        workspace_root: selectedWorkspace || undefined,
      });
      setEditing({
        mode: 'edit',
        scope: item.scope,
        name: res.name,
        content: res.content,
      });
    } catch (e) {
      onNotice?.(e instanceof Error ? e.message : String(e));
    }
  }

  function handleNew() {
    setEditing({
      mode: 'create',
      scope: scopeFilter === 'global' ? 'global' : 'project',
      name: 'MEMORY.md',
      content: '',
    });
  }

  async function handleSave() {
    if (!editing) return;
    const trimmedName = editing.name.trim();
    if (!trimmedName) return;
    setSaving(true);
    try {
      const res = await client.call('memory.write', {
        scope: editing.scope,
        name: trimmedName,
        content: editing.content,
        workspace_root: selectedWorkspace || undefined,
      });
      toast(t('settings.memory.savedToast', { name: res.name }), { tone: 'success' });
      setEditing(null);
      await loadFiles();
    } catch (e) {
      onNotice?.(e instanceof Error ? e.message : String(e));
    } finally {
      setSaving(false);
    }
  }

  async function handleDelete(item: MemoryFileItem) {
    const key = `${item.scope}:${item.name}`;
    if (confirmDeleteKey !== key) {
      setConfirmDeleteKey(key);
      return;
    }
    setConfirmDeleteKey(null);
    try {
      await client.call('memory.delete', {
        scope: item.scope,
        name: item.name,
        workspace_root: selectedWorkspace || undefined,
      });
      toast(t('settings.memory.deletedToast', { name: item.name }), { tone: 'success' });
      if (editing && editing.scope === item.scope && editing.name === item.name) {
        setEditing(null);
      }
      await loadFiles();
    } catch (e) {
      onNotice?.(e instanceof Error ? e.message : String(e));
    }
  }

  return (
    <section className="flex flex-col gap-gutter-sm">
      <div className="flex flex-wrap items-center justify-between gap-gutter-xs">
        <div className="flex flex-col gap-gutter-2xs">
          <h2 className="font-label text-label-md text-on-surface">
            {t('settings.memory.title')}
          </h2>
          <p className="font-body text-body-sm text-on-surface-variant">
            {t('settings.memory.subtitle')}
          </p>
        </div>
        <div className="flex items-center gap-gutter-xs">
          <Button
            variant="ghost"
            size="sm"
            onClick={() => void loadFiles()}
            disabled={loading}
          >
            <Icon name="refresh" size={14} />
            {t('settings.memory.refresh')}
          </Button>
          <Button variant="primary" size="sm" onClick={handleNew}>
            <Icon name="add" size={14} />
            {t('settings.memory.newFile')}
          </Button>
        </div>
      </div>

      <div className="flex flex-wrap items-center gap-gutter-xs">
        <div className="inline-flex rounded-lg border border-hairline bg-surface-container-low p-gutter-2xs">
          {(['all', 'project', 'global'] as const).map((sc) => (
            <button
              key={sc}
              type="button"
              onClick={() => setScopeFilter(sc)}
              className={cx(
                'rounded-md px-gutter-sm py-gutter-2xs font-label text-label-sm transition-colors',
                scopeFilter === sc
                  ? 'bg-surface text-on-surface shadow-xs'
                  : 'text-on-surface-variant hover:text-on-surface',
              )}
            >
              {sc === 'all'
                ? t('settings.memory.scopeAll')
                : sc === 'project'
                  ? t('settings.memory.scopeProject')
                  : t('settings.memory.scopeGlobal')}
            </button>
          ))}
        </div>

        {workspaceOptions.length > 0 && scopeFilter !== 'global' && (
          <div className="min-w-44">
            <Select
              label={t('settings.memory.scopeProject')}
              value={selectedWorkspace}
              options={workspaceOptions}
              onChange={(v) => setSelectedWorkspace(v)}
            />
          </div>
        )}
      </div>

      {editing && (
        <div className="flex flex-col gap-gutter-xs rounded-xl border border-hairline bg-surface-container-low p-gutter-sm">
          <div className="flex flex-wrap items-center gap-gutter-xs">
            <div className="w-32">
              <Select
                label={t('settings.memory.scopeAll')}
                value={editing.scope}
                disabled={editing.mode === 'edit'}
                options={[
                  { value: 'project', label: t('settings.memory.scopeProject') },
                  { value: 'global', label: t('settings.memory.scopeGlobal') },
                ]}
                onChange={(v) =>
                  setEditing((prev) =>
                    prev ? { ...prev, scope: v as 'project' | 'global' } : prev,
                  )
                }
              />
            </div>
            <div className="min-w-48 flex-1">
              <input
                type="text"
                value={editing.name}
                disabled={editing.mode === 'edit'}
                placeholder={t('settings.memory.fileNamePlaceholder')}
                onChange={(e) =>
                  setEditing((prev) => (prev ? { ...prev, name: e.target.value } : prev))
                }
                className="w-full rounded-lg border border-hairline bg-surface px-gutter-sm py-gutter-xs font-code text-code-sm text-on-surface outline-none focus:border-primary disabled:opacity-60"
              />
            </div>
          </div>
          <textarea
            value={editing.content}
            onChange={(e) =>
              setEditing((prev) => (prev ? { ...prev, content: e.target.value } : prev))
            }
            placeholder={t('settings.memory.contentPlaceholder')}
            rows={10}
            className="w-full rounded-lg border border-hairline bg-surface p-gutter-sm font-code text-code-sm text-on-surface outline-none focus:border-primary"
          />
          <div className="flex items-center justify-end gap-gutter-xs">
            <Button variant="ghost" size="sm" onClick={() => setEditing(null)} disabled={saving}>
              {t('settings.memory.cancel')}
            </Button>
            <Button
              variant="primary"
              size="sm"
              onClick={() => void handleSave()}
              disabled={saving || !editing.name.trim()}
            >
              {saving ? t('settings.memory.saving') : t('settings.memory.save')}
            </Button>
          </div>
        </div>
      )}

      {files.length === 0 ? (
        <EmptyState
          size="card"
          icon="description"
          title={t('settings.memory.emptyTitle')}
          description={t('settings.memory.emptyDesc')}
          action={
            <Button variant="ghost" size="sm" onClick={handleNew}>
              {t('settings.memory.newFile')}
            </Button>
          }
        />
      ) : (
        <div className="divide-y divide-hairline overflow-hidden rounded-xl border border-hairline bg-surface-container-low">
          {files.map((item) => {
            const itemKey = `${item.scope}:${item.name}`;
            const confirming = confirmDeleteKey === itemKey;
            return (
              <div
                key={itemKey}
                className="flex items-center gap-gutter-sm px-gutter-sm py-gutter-xs"
              >
                <Icon name="description" size={16} className="shrink-0 text-on-surface-variant" />
                <div className="min-w-0 flex-1">
                  <div className="flex items-center gap-gutter-xs">
                    <span className="truncate font-code text-code-sm text-on-surface">
                      {item.name}
                    </span>
                    <Tag tone={item.scope === 'project' ? 'add' : 'neutral'}>
                      {item.scope === 'project'
                        ? t('settings.memory.scopeProject')
                        : t('settings.memory.scopeGlobal')}
                    </Tag>
                  </div>
                  <div className="font-body text-body-xs text-on-surface-variant">
                    {t('settings.memory.meta', {
                      lines: item.lines,
                      size: formatBytes(item.size_bytes),
                    })}
                  </div>
                </div>
                <div className="flex shrink-0 items-center gap-gutter-2xs">
                  <Button variant="ghost" size="sm" onClick={() => void handleEdit(item)}>
                    <Icon name="edit" size={14} />
                    {t('settings.memory.edit')}
                  </Button>
                  {confirming ? (
                    <>
                      <Button variant="danger" size="sm" onClick={() => void handleDelete(item)}>
                        {t('settings.memory.delete')}
                      </Button>
                      <Button
                        variant="ghost"
                        size="sm"
                        onClick={() => setConfirmDeleteKey(null)}
                      >
                        {t('settings.memory.cancel')}
                      </Button>
                    </>
                  ) : (
                    <Button variant="ghost" size="sm" onClick={() => void handleDelete(item)}>
                      <Icon name="delete" size={14} />
                      {t('settings.memory.delete')}
                    </Button>
                  )}
                </div>
              </div>
            );
          })}
        </div>
      )}
    </section>
  );
}
