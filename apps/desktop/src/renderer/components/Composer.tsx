/**
 * Composer — floating prompt input card with inline mention/quote chips, model
 * selector popover, security tier & execution environment selector, live
 * KV/TPS badges, and slash command autocomplete.
 */
import { memo, useMemo, useState } from 'react';
import type {
  CommandDescriptor,
  PluginUiViewDescriptor,
  ProviderSummary,
  SandboxBackendInfo,
  SlotConflict,
} from '../../rpc/protocol';
import { PluginSlotHost } from './plugins/PluginSlotHost';
import { useI18n } from '../i18n';
import { InlineComposerEditor } from './InlineComposerEditor';
import { MentionPalette } from './MentionPalette';
import { resolveModelDisplayName } from './modelProfileStore';
import { Icon, Tooltip, cx } from './ui';
import { ENVS, TIERS } from './composer/composerMeta';
import type { ComposerProps } from './composer/composerTypes';
import { ComposerAddCtxPopover } from './composer/ComposerAddCtxPopover';
import { ComposerModelPopover } from './composer/ComposerModelPopover';
import { ComposerRightControls } from './composer/ComposerRightControls';
import { ComposerSlashPopover } from './composer/ComposerSlashPopover';
import { ImageLightbox, type LightboxImageItem } from './composer/ImageLightbox';
import { fileExtensionBadge, formatFileSize, splitDroppedFiles } from './composer/fileDrop';
import { useComposerActions } from './composer/useComposerActions';
import { useComposerModels } from './composer/useComposerModels';
import { useComposerState } from './composer/useComposerState';

export {
  AGENT_MODES,
  ENVS,
  agentModeToFlags,
  flagsToAgentMode,
  getAvailableEnvs,
  policiesToTier,
  tierToPolicies,
  type AgentMode,
  type ExecEnv,
  type SandboxEnforcementInfo,
  type SecurityTier,
} from './composer/composerMeta';

const EMPTY_PROVIDERS: ProviderSummary[] = [];
const EMPTY_COMMANDS: CommandDescriptor[] = [];
const EMPTY_SLOTS: PluginUiViewDescriptor[] = [];
const EMPTY_CONFLICTS: SlotConflict[] = [];
const EMPTY_BACKENDS: SandboxBackendInfo[] = [];

/** Render the floating prompt composer card. */
export const Composer = memo(function Composer({
  value,
  onChange,
  onSend,
  onQueueMessage,
  onCancel,
  running = false,
  disabled = false,
  tier,
  onTierChange,
  llmAutoApprove = false,
  onToggleLlmAutoApprove,
  approverModelLabel,
  env = 'local',
  onEnvChange,
  onConfigureRemote,
  sandboxEnforcement,
  model,
  provider,
  providers = EMPTY_PROVIDERS,
  onSelectModel,
  reasoningEffort,
  onSelectReasoningEffort,
  telemetry,
  tpsInfo,
  streamStore,
  placeholder,
  rows = 2,
  focusTrigger,
  pendingQuote,
  pendingDraft,
  onAttach,
  onOpenCommands: _onOpenCommands,
  onOpenTelemetry,
  telemetryOpen = false,
  onCloseTelemetry,
  error,
  vimMode = false,
  sendShortcut = 'enter',
  commands = EMPTY_COMMANDS,
  hasActiveThread = true,
  onRunSlashCommand,
  client,
  threadId,
  workspaceRoot,
  onOpenBrowser,
  onOpenContextDetails,
  onOpenPlugins,
  onOpenFile,
  statusHudViews,
  slotEntries = EMPTY_SLOTS,
  slotConflicts = EMPTY_CONFLICTS,
  activity,
  onPluginNotify,
  sandboxBackends = EMPTY_BACKENDS,
  agentMode = 'normal',
  onAgentModeChange,
  compact = false,
}: ComposerProps) {
  const { t } = useI18n();
  const [previewImageIdx, setPreviewImageIdx] = useState<number | null>(null);
  const st = useComposerState({
    value,
    focusTrigger,
    pendingQuote,
    pendingDraft,
    telemetryOpen,
    onCloseTelemetry,
  });

  const models = useComposerModels({
    client,
    providers,
    provider,
    model,
    modelOpen: st.modelOpen,
    panelProvider: st.panelProvider,
    modelQuery: st.modelQuery,
  });

  const actions = useComposerActions({
    client,
    threadId,
    workspaceRoot,
    value,
    disabled,
    running,
    commands,
    hasActiveThread,
    attachments: st.attachments,
    setAttachments: st.setAttachments,
    pendingImages: st.pendingImages,
    setPendingImages: st.setPendingImages,
    pendingFiles: st.pendingFiles,
    setPendingFiles: st.setPendingFiles,
    slashDismissed: st.slashDismissed,
    setSlashDismissed: st.setSlashDismissed,
    slashIndex: st.slashIndex,
    setSlashIndex: st.setSlashIndex,
    slashQuery: st.slashQuery,
    slashAtStart: st.slashAtStart,
    mentionDismissed: st.mentionDismissed,
    setMentionDismissed: st.setMentionDismissed,
    setMentionDrill: st.setMentionDrill,
    mentionMatch: st.mentionMatch,
    addCtxMode: st.addCtxMode,
    addCtxQuery: st.addCtxQuery,
    setAddCtxOpen: st.setAddCtxOpen,
    setAddCtxQuery: st.setAddCtxQuery,
    editorRef: st.editorRef,
    slashItemRefs: st.slashItemRefs,
    mentionPaletteRef: st.mentionPaletteRef,
    onChange,
    onSend,
    onQueueMessage,
    onRunSlashCommand,
  });

  const pendingLightboxItems = useMemo<LightboxImageItem[]>(
    () =>
      st.pendingImages.map((img, idx) => {
        const meta = img.metadata as Record<string, unknown> | undefined;
        const previewSrc =
          typeof meta?.preview_data_url === 'string' &&
          meta.preview_data_url.startsWith('data:image/')
            ? meta.preview_data_url
            : undefined;
        const dataUrl =
          typeof meta?.data_url === 'string' && meta.data_url.startsWith('data:image/')
            ? meta.data_url
            : typeof img.content === 'string' && img.content.startsWith('data:image/')
              ? img.content
              : undefined;
        return {
          id: img.ref || String(idx),
          label: img.label || 'image',
          previewSrc: previewSrc || dataUrl,
          fullSrc: dataUrl,
          mimeType: typeof meta?.mime_type === 'string' ? meta.mime_type : undefined,
        };
      }),
    [st.pendingImages],
  );

  const canSend =
    (value.trim().length > 0 ||
      st.attachments.length > 0 ||
      st.pendingImages.length > 0 ||
      st.pendingFiles.length > 0) &&
    !disabled;
  const activeTier = TIERS.find((item) => item.value === tier) ?? TIERS[1];
  const activeEnv = ENVS.find((item) => item.value === env) ?? ENVS[0];
  const activeModelLabel = models.activeModelId
    ? resolveModelDisplayName(models.activeProviderName, models.activeModelId, models.modelProfiles)
    : t('composer.autoModel');
  const useCtrlEnter = vimMode || sendShortcut === 'ctrl-enter';
  const resolvedPlaceholder =
    placeholder ??
    (running && onQueueMessage
      ? t(useCtrlEnter ? 'composer.placeholderRunningCtrlEnter' : 'composer.placeholderRunningEnter')
      : t(useCtrlEnter ? 'composer.placeholderCtrlEnter' : 'composer.placeholderEnter'));

  const ctxRatio =
    telemetry && telemetry.context_budget > 0
      ? Math.min(1, Math.max(0, telemetry.est_active_tokens / telemetry.context_budget))
      : 0;
  const ctxPct =
    telemetry && telemetry.context_budget > 0 ? `${Math.round(ctxRatio * 100)}%` : null;

  return (
    <div className="relative">
      {client && slotEntries.length > 0 && (
        <PluginSlotHost
          client={client}
          entries={slotEntries}
          conflicts={slotConflicts}
          slot="conversation.composer.above"
          mode="list"
          threadId={threadId}
          activity={activity}
          webviewMinHeight={68}
          onNotify={onPluginNotify}
          className="mb-2"
        />
      )}

      <MentionPalette
        ref={st.mentionPaletteRef}
        open={actions.mentionOpen}
        query={actions.mentionQuery}
        client={client}
        threadId={threadId}
        workspaceRoot={workspaceRoot}
        localFiles={actions.ctxEntries}
        drill={st.mentionDrill}
        onDrillChange={st.setMentionDrill}
        onSelectAttachment={actions.handleSelectMentionAttachment}
        onOpenPlugins={onOpenPlugins}
        onClose={() => {
          st.setMentionDrill(null);
          st.setMentionDismissed(true);
        }}
      />

      <ComposerSlashPopover
        slashOpen={actions.slashOpen}
        filteredCommands={actions.filteredCommands}
        clampedSlashIndex={actions.clampedSlashIndex}
        hasActiveThread={hasActiveThread}
        slashItemRefs={st.slashItemRefs}
        onHoverIndex={st.setSlashIndex}
        onSelectCommand={actions.selectSlashCommand}
      />

      <div
        onDragOver={(e) => {
          if (disabled) return;
          if (Array.from(e.dataTransfer?.types ?? []).includes('Files')) {
            e.preventDefault();
            st.setIsDragOverImages(true);
          }
        }}
        onDragLeave={(e) => {
          if (!e.currentTarget.contains(e.relatedTarget as Node | null)) {
            st.setIsDragOverImages(false);
          }
        }}
        onDrop={(e) => {
          st.setIsDragOverImages(false);
          if (disabled) return;
          const { images, files } = splitDroppedFiles(e.dataTransfer);
          if (images.length > 0 || files.length > 0) {
            e.preventDefault();
            if (images.length > 0) void actions.handleAddImages(images);
            if (files.length > 0) void actions.handleAddFiles(files);
          }
        }}
        className={cx(
          'relative rounded-xl border border-outline-variant bg-surface-container-lowest px-inset-md pt-inset-sm pb-inset-xs',
          'flex flex-col gap-rel-related shadow-composer transition-colors duration-state-change ease-state-change',
          st.isDragOverImages ? 'border-primary ring-2 ring-primary/20' : 'focus-within:border-outline',
        )}
      >
        {(st.pendingImages.length > 0 || st.pendingFiles.length > 0) && (
          <div className="flex flex-wrap items-center gap-2 pt-1">
            {st.pendingImages.map((img, idx) => {
              const item = pendingLightboxItems[idx];
              const previewSrc = item?.previewSrc || item?.fullSrc;
              const imgLabel = img.label || 'image';
              return (
                <div
                  key={img.ref}
                  className="group relative h-14 w-14 shrink-0 overflow-hidden rounded-lg border border-hairline bg-surface-container transition-colors hover:border-outline"
                >
                  <button
                    type="button"
                    aria-label={t('composer.imagePreview', { name: imgLabel })}
                    onClick={() => setPreviewImageIdx(idx)}
                    className="h-full w-full cursor-zoom-in focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary/40"
                  >
                    {previewSrc ? (
                      <img
                        src={previewSrc}
                        alt={imgLabel}
                        className="h-full w-full object-cover"
                      />
                    ) : (
                      <div className="flex h-full w-full items-center justify-center text-on-surface-variant">
                        <Icon name="image" size={18} />
                      </div>
                    )}
                  </button>
                  <button
                    type="button"
                    aria-label={t('composer.removeImage', { name: imgLabel })}
                    onClick={(e) => {
                      e.stopPropagation();
                      actions.handleRemoveImage(img.ref);
                    }}
                    className="absolute right-1 top-1 flex h-5 w-5 items-center justify-center rounded-full bg-surface-container-lowest/90 text-on-surface shadow-sm transition-opacity hover:bg-surface-container focus:opacity-100"
                  >
                    <Icon name="close" size={12} />
                  </button>
                </div>
              );
            })}
            {st.pendingFiles.map((fileAtt) => {
              const fileLabel = fileAtt.label || fileAtt.ref;
              const extBadge = fileExtensionBadge(fileLabel);
              const rawSize =
                typeof fileAtt.metadata?.size_bytes === 'number'
                  ? formatFileSize(fileAtt.metadata.size_bytes)
                  : '';
              const titleText = rawSize ? `${fileAtt.ref} (${rawSize})` : fileAtt.ref;
              return (
                <div
                  key={fileAtt.ref}
                  title={titleText}
                  className="inline-flex h-9 max-w-[220px] items-center gap-2 rounded-lg border border-hairline bg-surface-container-low px-2 py-1 text-on-surface"
                >
                  <span className="shrink-0 rounded bg-surface-container-highest px-1 font-code text-code-sm text-on-surface-variant">
                    {extBadge}
                  </span>
                  <span className="min-w-0 flex-1 truncate font-body text-body-sm">
                    {fileLabel}
                  </span>
                  <button
                    type="button"
                    aria-label={t('composer.removeFile', { name: fileLabel })}
                    onClick={() => actions.handleRemoveFile(fileAtt.ref)}
                    className="inline-flex h-5 w-5 shrink-0 items-center justify-center rounded-full text-on-surface-variant transition-colors hover:bg-surface-container hover:text-on-surface"
                  >
                    <Icon name="close" size={12} />
                  </button>
                </div>
              );
            })}
          </div>
        )}
        <InlineComposerEditor
          ref={st.editorRef}
          value={value}
          placeholder={resolvedPlaceholder}
          disabled={disabled}
          sendOnEnter={!useCtrlEnter}
          className={rows >= 3 ? '[&_.tobi-inline-editor]:min-h-[76px]' : undefined}
          onChange={onChange}
          onAttachmentsChange={st.setAttachments}
          onPasteImages={(files) => void actions.handleAddImages(files)}
          onMentionMatchChange={st.setMentionMatch}
          onSlashMatchChange={st.setSlashMatch}
          client={client}
          threadId={threadId}
          onOpenFile={onOpenFile}
          onSubmit={actions.submitComposer}
          onSpecialKeyDown={actions.handleSpecialKeyDown}
        />

        <div className="flex items-center justify-between gap-rel-related pt-0">
          <div className="flex min-w-0 flex-1 items-center gap-rel-tight">
            <Tooltip label={t('composer.addToContext')} disabled={st.addCtxOpen}>
              <button
                ref={st.addBtnRef}
                type="button"
                aria-label={t('composer.addToContext')}
                aria-expanded={st.addCtxOpen}
                aria-haspopup="menu"
                onClick={() => {
                  st.setModelOpen(false);
                  st.setTierOpen(false);
                  onCloseTelemetry?.();
                  const next = !st.addCtxOpen;
                  if (next) {
                    st.setAddCtxMode('root');
                    st.setAddCtxQuery('');
                  }
                  st.setAddCtxOpen(next);
                }}
                className={cx(
                  'inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-full transition-colors duration-state-change ease-state-change',
                  st.addCtxOpen
                    ? 'bg-surface-container text-on-surface'
                    : 'bg-surface-container-low text-on-surface-variant hover:text-on-surface hover:bg-surface-container',
                )}
              >
                <Icon name="add" size={18} />
              </button>
            </Tooltip>

            <ComposerAddCtxPopover
              addCtxOpen={st.addCtxOpen}
              addPopoverStyle={st.addPopoverStyle}
              addPopoverRef={st.addPopoverRef}
              addCtxMode={st.addCtxMode}
              setAddCtxMode={st.setAddCtxMode}
              addCtxQuery={st.addCtxQuery}
              setAddCtxQuery={st.setAddCtxQuery}
              loadCtxEntries={(force) => void actions.loadCtxEntries(force)}
              setAddCtxOpen={st.setAddCtxOpen}
              onOpenMention={() => {
                st.setAddCtxOpen(false);
                st.setMentionDismissed(false);
                requestAnimationFrame(() => {
                  st.editorRef.current?.insertText('@', { ensureLeadingSpace: true });
                  st.editorRef.current?.focus();
                });
              }}
              compact={compact}
              hasCommands={commands.length > 0}
              onOpenSlashMenu={() => {
                st.setAddCtxOpen(false);
                st.setSlashDismissed(false);
                st.editorRef.current?.setText('/');
                onChange('/');
                requestAnimationFrame(() => st.editorRef.current?.focus());
              }}
              onOpenBrowser={onOpenBrowser}
              ctxLoading={actions.ctxLoading}
              ctxError={actions.ctxError}
              filteredPickerEntries={actions.filteredPickerEntries}
              onInsertMention={actions.insertMention}
              onAttach={onAttach}
            />

            <ComposerModelPopover
              modelTriggerRef={st.modelTriggerRef}
              modelPopoverRef={st.modelPopoverRef}
              modelOpen={st.modelOpen}
              modelPopoverStyle={st.modelPopoverStyle}
              activeModelId={models.activeModelId}
              activeProviderName={models.activeProviderName}
              activeModelLabel={activeModelLabel}
              sortedProviders={models.sortedProviders}
              activePanelProv={models.activePanelProv}
              providerProfiles={models.providerProfiles}
              modelsByProvider={models.modelsByProvider}
              panelModels={models.panelModels}
              filteredPanelModels={models.filteredPanelModels}
              provider={provider}
              reasoningEffort={reasoningEffort}
              onSelectReasoningEffort={onSelectReasoningEffort}
              customModel={st.customModel}
              setCustomModel={st.setCustomModel}
              modelQuery={st.modelQuery}
              setModelQuery={st.setModelQuery}
              onToggleOpen={() => {
                st.setTierOpen(false);
                st.setModeOpen(false);
                onCloseTelemetry?.();
                const next = !st.modelOpen;
                if (next) {
                  st.setPanelProvider(
                    models.activeProviderName || models.sortedProviders[0]?.name || '',
                  );
                  st.setModelQuery('');
                  st.setCustomModel('');
                }
                st.setModelOpen(next);
              }}
              onClosePopover={() => st.setModelOpen(false)}
              onSelectPanelProvider={(name) => {
                st.setPanelProvider(name);
                st.setModelQuery('');
              }}
              onSelectModel={onSelectModel}
            />

            {client && slotEntries.length > 0 && (
              <PluginSlotHost
                client={client}
                entries={slotEntries}
                conflicts={slotConflicts}
                slot="conversation.composer.actions"
                mode="list"
                threadId={threadId}
                compact
                onNotify={onPluginNotify}
                className="flex-row items-center gap-1"
              />
            )}
          </div>

          <ComposerRightControls
            compact={compact}
            draftText={value}
            tierRef={st.tierRef}
            tierOpen={st.tierOpen}
            activeTier={activeTier}
            activeEnv={activeEnv}
            env={env}
            tier={tier}
            sandboxEnforcement={sandboxEnforcement}
            onToggleTier={() => {
              st.setModelOpen(false);
              st.setModeOpen(false);
              onCloseTelemetry?.();
              st.setTierOpen((v) => !v);
            }}
            onEnvChange={onEnvChange}
            onCloseTier={() => st.setTierOpen(false)}
            onConfigureRemote={onConfigureRemote}
            onTierChange={onTierChange}
            llmAutoApprove={llmAutoApprove}
            onToggleLlmAutoApprove={onToggleLlmAutoApprove}
            approverModelLabel={approverModelLabel}
            telemetryRef={st.telemetryRef}
            telemetryOpen={telemetryOpen}
            ctxPct={ctxPct}
            ctxRatio={ctxRatio}
            onToggleTelemetry={() => {
              st.setModelOpen(false);
              st.setTierOpen(false);
              st.setModeOpen(false);
              onOpenTelemetry?.();
            }}
            telemetry={telemetry}
            tpsInfo={tpsInfo}
            streamStore={streamStore}
            onCloseTelemetry={onCloseTelemetry}
            onOpenContextDetails={onOpenContextDetails}
            client={client}
            threadId={threadId}
            provider={models.activeProviderName || provider || undefined}
            statusHudViews={statusHudViews}
            sandboxBackends={sandboxBackends}
            modeRef={st.modeRef}
            modeOpen={st.modeOpen}
            onToggleMode={() => {
              st.setModelOpen(false);
              st.setTierOpen(false);
              onCloseTelemetry?.();
              st.setModeOpen((v) => !v);
            }}
            onCloseMode={() => st.setModeOpen(false)}
            agentMode={agentMode}
            onAgentModeChange={onAgentModeChange}
            running={running}
            onCancel={onCancel}
            canSend={canSend}
            canQueue={Boolean(running && onQueueMessage && canSend)}
            onSubmit={actions.submitComposer}
          />
        </div>
      </div>

      {error && <p className="mt-rel-tight font-body text-body-sm text-error">{error}</p>}

      <ImageLightbox
        images={pendingLightboxItems}
        activeIndex={previewImageIdx}
        onChangeIndex={setPreviewImageIdx}
        onClose={() => setPreviewImageIdx(null)}
        client={client}
        threadId={threadId ?? undefined}
      />
    </div>
  );
});
