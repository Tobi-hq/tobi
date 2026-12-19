/**
 * Docked zero-knowledge secret input card anchored above the composer for
 * `plugin(action="request_secrets")` prompts. Submitted values go straight to
 * `plugin.secret_prompt.resolve` -> `SecretStore` and never enter model context.
 */
import { memo, useCallback, useMemo, useState } from 'react';
import type { TobiRpcClient } from '../../../rpc/client';
import type { PendingSecretPrompt } from '../../../rpc/protocol';
import { useI18n, type MsgKey } from '../../i18n';
import { Button, Icon, Tag } from '../ui';

/** Zero-knowledge plugin secret form card wired to `plugin.secret_prompt.resolve`. */
export const SecretPromptCard = memo(function SecretPromptCard({
  prompt,
  client,
  threadId,
}: {
  prompt: PendingSecretPrompt;
  client: TobiRpcClient;
  threadId: string;
}) {
  const { t } = useI18n();
  const fields = useMemo(() => prompt.fields ?? [], [prompt.fields]);
  const [values, setValues] = useState<Record<string, string>>({});
  const [revealed, setRevealed] = useState<Record<string, boolean>>({});
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const hasRequiredMissing = useMemo(
    () =>
      fields.some(
        (f) => f.required && !f.configured && !(values[f.key] ?? '').trim(),
      ),
    [fields, values],
  );

  const hasAnyInput = useMemo(
    () => fields.some((f) => Boolean((values[f.key] ?? '').trim()) || f.configured),
    [fields, values],
  );

  const submit = useCallback(
    async (cancelled: boolean) => {
      setBusy(true);
      setError(null);
      try {
        const payloadSecrets: Record<string, string> = {};
        if (!cancelled) {
          for (const f of fields) {
            const val = (values[f.key] ?? '').trim();
            if (val) {
              payloadSecrets[f.key] = val;
            }
          }
        }
        await client.call('plugin.secret_prompt.resolve', {
          thread_id: threadId,
          prompt_id: prompt.prompt_id,
          plugin_id: prompt.plugin_id,
          secrets: cancelled ? undefined : payloadSecrets,
          cancelled,
          reload_plugin: true,
        });
        setValues({});
      } catch (e) {
        setError(e instanceof Error ? e.message : String(e));
      } finally {
        setBusy(false);
      }
    },
    [client, fields, prompt.plugin_id, prompt.prompt_id, threadId, values],
  );

  return (
    <section
      aria-label={t('stream.secretPrompt.title' as MsgKey)}
      className="mb-rel-group flex flex-col gap-rel-related rounded-xl border border-hairline bg-surface-container-lowest p-inset-md shadow-sm"
    >
      <div className="flex flex-wrap items-start justify-between gap-rel-related">
        <div className="flex min-w-0 items-start gap-rel-related">
          <div className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-primary/10 text-primary">
            <Icon name="lock" size={16} />
          </div>
          <div className="flex min-w-0 flex-col gap-rel-tight">
            <div className="flex flex-wrap items-center gap-rel-related">
              <span className="font-title text-title-sm text-on-surface">
                {t('stream.secretPrompt.heading' as MsgKey, {
                  plugin: prompt.plugin_name || prompt.plugin_id,
                })}
              </span>
              <span className="font-code text-code-sm text-on-surface-variant">
                {prompt.plugin_id}
              </span>
            </div>
            {prompt.reason && (
              <p className="font-body text-body-sm text-on-surface-variant">{prompt.reason}</p>
            )}
          </div>
        </div>
        <Tag tone="running">{t('stream.secretPrompt.zeroKnowledgeBadge' as MsgKey)}</Tag>
      </div>

      <p className="font-body text-body-xs text-on-surface-variant">
        {t('stream.secretPrompt.privacyHint' as MsgKey)}
      </p>

      <form
        className="flex flex-col gap-rel-related"
        onSubmit={(e) => {
          e.preventDefault();
          if (busy || hasRequiredMissing || !hasAnyInput) return;
          void submit(false);
        }}
      >
        {fields.map((field) => {
          const isShown = Boolean(revealed[field.key]);
          const val = values[field.key] ?? '';
          return (
            <div key={field.key} className="flex flex-col gap-rel-tight">
              <div className="flex flex-wrap items-center justify-between gap-rel-related">
                <label
                  htmlFor={`secret-prompt-${prompt.prompt_id}-${field.key}`}
                  className="flex flex-wrap items-center gap-rel-related font-label text-label-sm text-on-surface"
                >
                  <span>{field.title || field.key}</span>
                  <span className="font-code text-code-sm text-on-surface-variant">
                    {field.key}
                  </span>
                </label>
                <div className="flex items-center gap-rel-tight">
                  {field.configured && (
                    <Tag tone="add">{t('stream.secretPrompt.configured' as MsgKey)}</Tag>
                  )}
                  {field.required && (
                    <Tag tone="del">{t('stream.secretPrompt.required' as MsgKey)}</Tag>
                  )}
                </div>
              </div>
              {field.description && (
                <span className="font-body text-body-xs text-on-surface-variant">
                  {field.description}
                </span>
              )}
              <div className="flex items-center gap-rel-tight">
                <input
                  id={`secret-prompt-${prompt.prompt_id}-${field.key}`}
                  type={isShown ? 'text' : 'password'}
                  autoComplete="off"
                  spellCheck={false}
                  disabled={busy}
                  value={val}
                  onChange={(e) =>
                    setValues((prev) => ({ ...prev, [field.key]: e.target.value }))
                  }
                  placeholder={
                    field.configured
                      ? t('stream.secretPrompt.keepExistingPlaceholder' as MsgKey)
                      : t('stream.secretPrompt.enterValuePlaceholder' as MsgKey)
                  }
                  className="min-w-0 flex-1 rounded-lg border border-hairline bg-surface px-inset-sm py-inset-xs font-code text-code-sm text-on-surface placeholder:text-on-surface-variant/60 focus:border-primary focus:outline-none"
                />
                <Button
                  type="button"
                  variant="ghost"
                  size="sm"
                  disabled={busy}
                  aria-label={
                    isShown
                      ? t('stream.secretPrompt.hideValue' as MsgKey)
                      : t('stream.secretPrompt.showValue' as MsgKey)
                  }
                  onClick={() =>
                    setRevealed((prev) => ({ ...prev, [field.key]: !prev[field.key] }))
                  }
                >
                  <Icon name={isShown ? 'visibility_off' : 'visibility'} size={16} />
                </Button>
              </div>
            </div>
          );
        })}

        {error && (
          <div
            role="alert"
            className="flex items-center gap-rel-related rounded-lg border border-error/30 bg-error-container/70 px-inset-sm py-inset-xs font-body text-body-sm text-on-error-container"
          >
            <Icon name="error_outline" size={15} className="shrink-0 text-error" />
            <span className="min-w-0 flex-1">{error}</span>
          </div>
        )}

        <div className="flex items-center justify-end gap-rel-related pt-inset-xs">
          <Button
            type="button"
            variant="ghost"
            size="sm"
            disabled={busy}
            onClick={() => void submit(true)}
          >
            {t('common.cancel')}
          </Button>
          <Button
            type="submit"
            variant="primary"
            size="sm"
            loading={busy}
            disabled={busy || hasRequiredMissing || !hasAnyInput}
          >
            {t('stream.secretPrompt.saveAndContinue' as MsgKey)}
          </Button>
        </div>
      </form>
    </section>
  );
});
