/**
 * AutomationScheduleTab — Schedule & Definitions tab inside `AutomationsView`
 * rendering search/source/project filters, configured automation rows, and
 * starter template cards.
 */
import type { AutomationRecord, AutomationStarterTemplate } from '../../../rpc/protocol';
import { useI18n } from '../../i18n';
import {
  AutomationsWireframe,
  Button,
  DelayedSkeleton,
  Delta,
  EmptyState,
  Icon,
  IconButton,
  ScrollArea,
  SearchField,
  Segmented,
  Switch,
  Tag,
  staggerStyle,
} from '../ui';
import { AutomationRowMenu, ProjectFilter } from './AutomationSupportModals';
import {
  formatRunTimestamp,
  isRunActive,
  recordDef,
  sandboxPolicyLabel,
  templateDescription,
  templateTitle,
  triggerIcon,
  triggerLabel,
  triggerSummaryText,
  workspaceDisplayName,
  type SourceFilter,
} from './automationsHelpers';

// ---------------------------------------------------------------------------
// Types
// ---------------------------------------------------------------------------

export interface AutomationScheduleTabProps {
  query: string;
  onQueryChange: (q: string) => void;
  sourceFilter: SourceFilter;
  onSourceFilterChange: (s: SourceFilter) => void;
  workspaceFilter: string;
  onWorkspaceFilterChange: (w: string) => void;
  workspaceChoices: string[];
  loading: boolean;
  totalCount: number;
  visibleAutomations: AutomationRecord[];
  templates: AutomationStarterTemplate[];
  openMenuId: string | null;
  onToggleMenu: (id: string) => void;
  onCloseMenu: () => void;
  onCreateNew: () => void;
  onUseTemplate: (tpl: AutomationStarterTemplate) => void;
  onReviewTrust: (a: AutomationRecord) => void;
  onTriggerRun: (a: AutomationRecord) => void;
  onToggleEnabled: (a: AutomationRecord) => void;
  onEdit: (a: AutomationRecord) => void;
  onDelete: (a: AutomationRecord) => void;
}

// ---------------------------------------------------------------------------
// Subcomponents
// ---------------------------------------------------------------------------

function AutomationListRow({
  record,
  index,
  menuOpen,
  onToggleMenu,
  onCloseMenu,
  onReviewTrust,
  onTriggerRun,
  onToggleEnabled,
  onEdit,
  onDelete,
}: {
  record: AutomationRecord;
  index: number;
  menuOpen: boolean;
  onToggleMenu: () => void;
  onCloseMenu: () => void;
  onReviewTrust: () => void;
  onTriggerRun: () => void;
  onToggleEnabled: () => void;
  onEdit: () => void;
  onDelete: () => void;
}) {
  const { t } = useI18n();
  const def = recordDef(record);
  const isRepo = record.source === 'repo';
  const trustState = record.trust_state ?? (isRepo ? 'untrusted' : 'trusted');
  const trustBlocked = isRepo && trustState !== 'trusted';
  const lastRun = record.last_run;

  const trustLabel =
    trustState === 'trusted'
      ? t('automations.trustTrusted')
      : trustState === 'stale'
        ? t('automations.trustStale')
        : t('automations.trustUntrusted');

  return (
    <div
      style={staggerStyle(index)}
      className="tobi-stagger-item flex items-start justify-between gap-gutter-md py-gutter-md"
    >
      <div className="flex min-w-0 flex-1 items-start gap-gutter-sm">
        <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded border border-hairline bg-surface-container">
          <Icon
            name={def.icon || triggerIcon(def.trigger.kind)}
            size={18}
            className="text-on-surface"
          />
        </div>
        <div className="flex min-w-0 flex-1 flex-col gap-1">
          <div className="flex flex-wrap items-center gap-1">
            <span className="font-title text-title-md text-on-surface">{def.name}</span>
            <Tag tone="neutral">
              {isRepo ? t('automations.repoSourceBadge') : t('automations.userSourceBadge')}
            </Tag>
            {isRepo && <Tag tone={trustState === 'trusted' ? 'add' : 'del'}>{trustLabel}</Tag>}
          </div>
          <span className="font-body text-body-sm text-on-surface-variant">
            {workspaceDisplayName(record.workspace_root)} · {triggerSummaryText(def.trigger, t)} ·{' '}
            {sandboxPolicyLabel(def.execution?.sandbox_policy, t)}
          </span>
          <div className="flex flex-wrap items-center gap-gutter-sm font-body text-body-sm text-on-surface-variant tabular-nums">
            {record.next_run_at && (
              <span>{t('automations.nextRunAt', { when: formatRunTimestamp(record.next_run_at) })}</span>
            )}
            {record.last_run_at && (
              <span>{t('automations.lastRunAt', { when: formatRunTimestamp(record.last_run_at) })}</span>
            )}
            {typeof record.daily_cost_usd === 'number' && record.daily_cost_usd > 0 && (
              <span>{t('automations.dailyCost', { usd: record.daily_cost_usd.toFixed(4) })}</span>
            )}
          </div>
        </div>
      </div>

      <div className="flex shrink-0 items-center gap-gutter-xs">
        {lastRun?.status === 'needs_review' && (
          <Tag tone="running">{t('automations.needsReviewTag')}</Tag>
        )}
        {lastRun?.status === 'awaiting_approval' && (
          <Tag tone="running">{t('automations.awaitingApprovalTag')}</Tag>
        )}
        {lastRun && isRunActive(lastRun.status) && lastRun.status !== 'awaiting_approval' && (
          <Tag tone="running">{t('automations.runningTag')}</Tag>
        )}
        {lastRun && (lastRun.diff_add || lastRun.diff_del) ? (
          <Delta add={lastRun.diff_add ?? 0} del={lastRun.diff_del ?? 0} />
        ) : null}
        {trustBlocked && (
          <Button variant="primary" size="sm" icon="verified_user" onClick={onReviewTrust}>
            {t('automations.reviewTrustBtn')}
          </Button>
        )}
        <IconButton
          icon="play_arrow"
          label={t('automations.runNow')}
          size={16}
          onClick={onTriggerRun}
        />
        <Switch
          checked={Boolean(record.enabled)}
          onChange={onToggleEnabled}
          label={t('automations.toggleLabel', { name: def.name })}
        />
        <AutomationRowMenu
          open={menuOpen}
          label={t('automations.optionsLabel', { name: def.name })}
          canEdit={!isRepo}
          onToggle={onToggleMenu}
          onClose={onCloseMenu}
          onRun={onTriggerRun}
          onEdit={onEdit}
          onDelete={onDelete}
        />
      </div>
    </div>
  );
}

// ---------------------------------------------------------------------------
// Primary Export
// ---------------------------------------------------------------------------

/** Renders configured automations and starter templates for the Schedule tab. */
export function AutomationScheduleTab({
  query,
  onQueryChange,
  sourceFilter,
  onSourceFilterChange,
  workspaceFilter,
  onWorkspaceFilterChange,
  workspaceChoices,
  loading,
  totalCount,
  visibleAutomations,
  templates,
  openMenuId,
  onToggleMenu,
  onCloseMenu,
  onCreateNew,
  onUseTemplate,
  onReviewTrust,
  onTriggerRun,
  onToggleEnabled,
  onEdit,
  onDelete,
}: AutomationScheduleTabProps) {
  const { t } = useI18n();

  return (
    <ScrollArea
      key="tab:schedule"
      axis="y"
      noEndClearance
      className="tobi-view-in flex min-h-0 flex-1 flex-col"
      viewportClassName="min-h-0 flex-1"
    >
      <div className="mx-auto flex w-full max-w-5xl flex-col gap-gutter-xl px-gutter-xl py-gutter-lg">
        <div className="flex flex-wrap items-center justify-between gap-gutter-sm">
          <div className="min-w-[240px] flex-1">
            <SearchField
              label={t('automations.search')}
              placeholder={t('automations.searchPlaceholder')}
              value={query}
              onChange={(e) => onQueryChange(e.target.value)}
            />
          </div>
          <div className="flex shrink-0 items-center gap-gutter-xs">
            <Segmented<SourceFilter>
              label={t('automations.allSources')}
              value={sourceFilter}
              onChange={onSourceFilterChange}
              options={[
                { value: 'all', label: t('automations.allSources') },
                { value: 'user', label: t('automations.sourceUser') },
                { value: 'repo', label: t('automations.sourceRepo') },
              ]}
            />
            <ProjectFilter
              value={workspaceFilter}
              workspaces={workspaceChoices}
              onChange={onWorkspaceFilterChange}
              allLabel={t('automations.allProjects')}
            />
          </div>
        </div>

        <section className="flex flex-col gap-gutter-sm">
          <h2 className="font-title text-title-sm text-on-surface">
            {t('automations.configuredTitle')}
          </h2>
          {loading && totalCount === 0 ? (
            <DelayedSkeleton loading rows={5} variant="list" />
          ) : visibleAutomations.length === 0 ? (
            <EmptyState
              illustration={<AutomationsWireframe />}
              title={t('automations.emptyTitle')}
              description={t('automations.emptyDesc')}
              action={
                <Button variant="primary" icon="add" onClick={onCreateNew}>
                  {t('automations.newAutomation')}
                </Button>
              }
            />
          ) : (
            <div className="divide-y divide-hairline border-b border-t border-hairline">
              {visibleAutomations.map((a, idx) => (
                <AutomationListRow
                  key={`${a.source}:${a.workspace_root}:${a.id}`}
                  record={a}
                  index={idx}
                  menuOpen={openMenuId === a.id}
                  onToggleMenu={() => onToggleMenu(a.id)}
                  onCloseMenu={onCloseMenu}
                  onReviewTrust={() => onReviewTrust(a)}
                  onTriggerRun={() => onTriggerRun(a)}
                  onToggleEnabled={() => onToggleEnabled(a)}
                  onEdit={() => onEdit(a)}
                  onDelete={() => onDelete(a)}
                />
              ))}
            </div>
          )}
        </section>

        {templates.length > 0 && (
          <section className="flex flex-col gap-gutter-sm">
            <h2 className="font-title text-title-sm text-on-surface">
              {t('automations.starterTemplates')}
            </h2>
            <div className="grid grid-cols-1 items-stretch gap-gutter-md md:grid-cols-3">
              {templates.map((tpl, idx) => (
                <article
                  key={tpl.template_id}
                  style={staggerStyle(idx)}
                  className="tobi-stagger-item flex h-full flex-col justify-between gap-gutter-md rounded-xl border border-hairline bg-surface-container-low p-gutter-md"
                >
                  <div className="flex flex-col gap-gutter-sm">
                    <div className="flex items-center justify-between">
                      <div className="flex h-9 w-9 items-center justify-center rounded border border-hairline bg-surface-container-lowest">
                        <Icon
                          name={tpl.icon || triggerIcon(tpl.trigger.kind)}
                          size={18}
                          className="text-on-surface"
                        />
                      </div>
                      <Tag>{triggerLabel(tpl.trigger.kind, t)}</Tag>
                    </div>
                    <div className="flex flex-col gap-gutter-2xs">
                      <h3 className="font-title text-title-md text-on-surface">
                        {templateTitle(tpl, t)}
                      </h3>
                      <p className="font-body text-body-sm text-on-surface-variant">
                        {templateDescription(tpl, t)}
                      </p>
                    </div>
                  </div>
                  <Button variant="secondary" icon="add" onClick={() => onUseTemplate(tpl)}>
                    {t('automations.useTemplate')}
                  </Button>
                </article>
              ))}
            </div>
          </section>
        )}
      </div>
    </ScrollArea>
  );
}
