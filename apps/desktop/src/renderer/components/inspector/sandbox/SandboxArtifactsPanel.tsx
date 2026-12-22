/**
 * SandboxArtifactsPanel — tier-2 artifact paths and one-click export
 * (`sandbox.artifact.export`) back to the host or into a relay volume.
 */
import { memo, useState } from 'react';
import type { TobiRpcClient } from '../../../../rpc/client';
import type {
  SandboxArtifactExportResult,
  SandboxEnvCapabilities,
} from '../../../../rpc/protocol';
import { useI18n } from '../../../i18n';
import { Button, Icon } from '../../ui';
import { formatBytes, sandboxErrorMessage, splitList } from './utils';

export interface SandboxArtifactsPanelProps {
  client: TobiRpcClient;
  threadId: string;
  capabilities: SandboxEnvCapabilities | null;
  artifacts: string[];
}

const SELECT_CLASS =
  'rounded-lg border border-hairline bg-surface-container-lowest px-2 py-1 font-code text-code-sm text-on-surface focus:border-primary focus:outline-none disabled:opacity-50';

export const SandboxArtifactsPanel = memo(function SandboxArtifactsPanel({
  client,
  threadId,
  capabilities,
  artifacts,
}: SandboxArtifactsPanelProps) {
  const { t } = useI18n();
  const [destination, setDestination] = useState<'host' | 'relay'>('host');
  const [pathsDraft, setPathsDraft] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [result, setResult] = useState<SandboxArtifactExportResult | null>(null);

  const canExport = Boolean(capabilities?.artifact_relay && threadId);

  const handleExport = async () => {
    if (!canExport) return;
    setBusy(true);
    setError(null);
    setResult(null);
    try {
      const paths = splitList(pathsDraft);
      const res = await client.call('sandbox.artifact.export', {
        thread_id: threadId,
        paths: paths.length > 0 ? paths : undefined,
        destination,
      });
      setResult(res);
    } catch (err) {
      setError(sandboxErrorMessage(err, t, 'workbench.sandboxArtifactsFailed'));
    } finally {
      setBusy(false);
    }
  };

  return (
    <section className="flex flex-col gap-3 rounded-xl border border-hairline/70 bg-surface-container-low/70 p-3">
      <div className="flex items-center gap-2">
        <Icon name="inventory_2" size={16} className="text-primary" />
        <span className="font-label text-label-md font-medium text-on-surface">
          {t('workbench.sandboxArtifactsTitle')}
        </span>
      </div>

      {!capabilities && (
        <span className="font-body text-body-sm text-on-surface-variant">
          {t('workbench.sandboxEnvLoadFirst')}
        </span>
      )}
      {capabilities && !capabilities.artifact_relay && (
        <span className="font-body text-body-sm text-on-surface-variant">
          {t('workbench.sandboxEnvCapabilityArtifacts')}
        </span>
      )}

      <div className="flex flex-col gap-1">
        <span className="font-label text-label-sm text-on-surface-variant">
          {t('workbench.sandboxArtifactsPaths')}
        </span>
        {artifacts.length === 0 ? (
          <span className="font-body text-body-sm text-on-surface-variant">
            {t('workbench.sandboxArtifactsEmpty')}
          </span>
        ) : (
          <div className="flex flex-wrap gap-1">
            {artifacts.map((path) => (
              <span
                key={path}
                className="rounded bg-surface-container px-2 py-0 font-code text-label-sm text-on-surface-variant"
              >
                {path}
              </span>
            ))}
          </div>
        )}
      </div>

      <div className="flex flex-wrap items-center gap-2">
        <select
          aria-label={t('workbench.sandboxArtifactsDestination')}
          className={SELECT_CLASS}
          value={destination}
          disabled={!canExport}
          onChange={(e) => setDestination(e.target.value as 'host' | 'relay')}
        >
          <option value="host">{t('workbench.sandboxArtifactsDestinationHost')}</option>
          <option value="relay">{t('workbench.sandboxArtifactsDestinationRelay')}</option>
        </select>
        <input
          type="text"
          value={pathsDraft}
          onChange={(e) => setPathsDraft(e.target.value)}
          placeholder={t('workbench.sandboxArtifactsPathsPlaceholder')}
          aria-label={t('workbench.sandboxArtifactsPaths')}
          disabled={!canExport}
          className="min-w-0 flex-1 rounded-lg border border-hairline bg-surface-container-lowest px-2 py-1 font-code text-code-sm text-on-surface focus:border-primary focus:outline-none disabled:opacity-50"
        />
        <Button
          variant="primary"
          size="sm"
          loading={busy}
          disabled={!canExport}
          onClick={() => void handleExport()}
        >
          {t('workbench.sandboxArtifactsExport')}
        </Button>
      </div>

      {error && <span className="font-body text-body-sm text-error">{error}</span>}
      {result && (
        <div className="flex flex-col gap-1 rounded-lg border border-hairline/60 bg-surface-container-lowest p-2">
          <span className="font-label text-label-sm text-success">
            {t('workbench.sandboxArtifactsExported', {
              count: result.files.length,
              size: formatBytes(result.total_bytes),
            })}
          </span>
          {result.relay_id && (
            <span className="font-code text-label-sm text-on-surface-variant">
              {t('workbench.sandboxForkRelayId')}: {result.relay_id}
            </span>
          )}
          {result.files.length > 0 && (
            <ul className="flex flex-col gap-1 font-code text-label-sm text-on-surface">
              {result.files.map((file, idx) => (
                <li key={file.path || idx} className="flex items-center justify-between gap-2">
                  <span className="truncate">{file.path || `#${idx + 1}`}</span>
                  <span className="shrink-0 text-on-surface-variant">
                    {formatBytes(file.size_bytes ?? null)}
                  </span>
                </li>
              ))}
            </ul>
          )}
        </div>
      )}
    </section>
  );
});
