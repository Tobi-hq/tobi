/**
 * ProjectContextBudgetCard — displays real-time static-prefix token budget
 * bars and expandable breakdowns for rules, skills, and MCP tools.
 */
import type { ContextBudgetItem, ProjectContextBudgetResult } from '../../../rpc/protocol';
import { useI18n } from '../../i18n';
import { Expandable, IconTipButton, Tag, cx } from '../ui';
import { calcBudgetPercent } from './projectSettingsHelpers';

// ---------------------------------------------------------------------------
// Types
// ---------------------------------------------------------------------------

export type BudgetSectionId = 'rules' | 'skills' | 'mcp';

export interface ProjectContextBudgetCardProps {
  budget: ProjectContextBudgetResult | null;
  budgetBusy: boolean;
  openSection: BudgetSectionId | null;
  onToggleSection: (id: BudgetSectionId) => void;
  onRefresh: () => void;
}

// ---------------------------------------------------------------------------
// Subcomponents
// ---------------------------------------------------------------------------

function BudgetDetailList({ items }: { items: ContextBudgetItem[] }) {
  const { t } = useI18n();
  if (items.length === 0) {
    return (
      <p className="px-gutter-sm py-gutter-xs font-body text-body-sm text-on-surface-variant">
        {t('projectSettings.noItems')}
      </p>
    );
  }
  return (
    <div className="mt-rel-related flex flex-col divide-y divide-hairline rounded-md border border-hairline bg-surface-container-low/50">
      {items.map((item) => (
        <div
          key={`${item.scope}:${item.path}:${item.name}`}
          className="flex items-center justify-between gap-gutter-sm px-gutter-sm py-1"
        >
          <div className="flex min-w-0 items-center gap-gutter-xs">
            <span className="truncate font-label text-label-md text-on-surface">{item.name}</span>
            <Tag>
              {item.scope === 'global'
                ? t('projectSettings.scopeGlobal')
                : t('projectSettings.scopeProject')}
            </Tag>
          </div>
          <span className="shrink-0 font-code text-code-sm text-on-surface-variant tabular-nums">
            {t('projectSettings.tokenSummary', { tokens: item.tokens.toLocaleString() })}
          </span>
        </div>
      ))}
    </div>
  );
}

function BudgetProgressBar({
  label,
  used,
  total,
  pct,
  fillClass,
}: {
  label: string;
  used: number;
  total: number;
  pct: number;
  fillClass: string;
}) {
  const { t } = useI18n();
  return (
    <div className="flex flex-col gap-1">
      <div className="flex items-center justify-between gap-gutter-sm">
        <span className="font-label text-label-md text-on-surface">{label}</span>
        <span className="font-code text-code-sm text-on-surface-variant tabular-nums">
          {t('projectSettings.tokenFraction', {
            used: used.toLocaleString(),
            total: total.toLocaleString(),
            pct,
          })}
        </span>
      </div>
      <div className="h-2 w-full overflow-hidden rounded-full bg-surface-container">
        <div
          className={cx('h-full rounded-full transition-all', fillClass)}
          style={{ width: `${Math.min(100, pct)}%` }}
        />
      </div>
    </div>
  );
}

// ---------------------------------------------------------------------------
// Primary Export
// ---------------------------------------------------------------------------

/** Card showing static-prefix context budget utilization and expandable item lists. */
export function ProjectContextBudgetCard({
  budget,
  budgetBusy,
  openSection,
  onToggleSection,
  onRefresh,
}: ProjectContextBudgetCardProps) {
  const { t } = useI18n();
  const rulesBudget = budget?.rules_budget ?? 20_000;
  const rulesTokens = budget?.rules_tokens ?? 0;
  const rulesPct = calcBudgetPercent(rulesTokens, rulesBudget);

  const extBudget = budget?.extensions_budget ?? 20_000;
  const extTokens = budget?.extensions_tokens ?? 0;
  const extPct = calcBudgetPercent(extTokens, extBudget);

  const rows: {
    id: BudgetSectionId;
    dotClass: string;
    label: string;
    tokens: number;
    items: ContextBudgetItem[];
  }[] = [
    {
      id: 'rules',
      dotClass: 'bg-status-running',
      label: t('projectSettings.rulesLibrary'),
      tokens: rulesTokens,
      items: budget?.rules ?? [],
    },
    {
      id: 'skills',
      dotClass: 'bg-diff-add',
      label: t('projectSettings.skillsLibrary'),
      tokens: budget?.skills_tokens ?? 0,
      items: budget?.skills ?? [],
    },
    {
      id: 'mcp',
      dotClass: 'bg-tertiary',
      label: t('projectSettings.mcpTools'),
      tokens: budget?.mcp_tokens ?? 0,
      items: budget?.mcp ?? [],
    },
  ];

  return (
    <section className="flex flex-col gap-gutter-xs">
      <div className="flex items-center justify-between">
        <h2 className="font-label text-label-md text-on-surface-variant">
          {t('projectSettings.extensionsTitle')}
        </h2>
        <IconTipButton
          icon="refresh"
          label={t('automations.refresh')}
          size={15}
          disabled={budgetBusy}
          onClick={onRefresh}
        />
      </div>
      <div className="flex flex-col gap-gutter-md rounded-xl border border-hairline bg-surface-container-lowest p-gutter-md">
        <p className="font-body text-body-sm text-on-surface-variant">
          {t('projectSettings.extensionsDesc')}
        </p>

        <BudgetProgressBar
          label={t('projectSettings.rulesLibrary')}
          used={rulesTokens}
          total={rulesBudget}
          pct={rulesPct}
          fillClass="bg-status-running"
        />
        <BudgetProgressBar
          label={t('projectSettings.otherExtensions')}
          used={extTokens}
          total={extBudget}
          pct={extPct}
          fillClass="bg-diff-add"
        />

        <div className="flex flex-col gap-gutter-xs border-t border-hairline pt-gutter-sm">
          {rows.map((row) => {
            const expanded = openSection === row.id;
            return (
              <div key={row.id} className="flex flex-col">
                <div className="flex items-center justify-between gap-gutter-sm py-0">
                  <div className="flex items-center gap-gutter-xs">
                    <span className={cx('h-2 w-2 shrink-0 rounded-full', row.dotClass)} />
                    <span className="font-label text-label-md text-on-surface">{row.label}</span>
                    <span className="font-code text-code-sm text-on-surface-variant tabular-nums">
                      ({t('projectSettings.tokenSummary', { tokens: row.tokens.toLocaleString() })})
                    </span>
                  </div>
                  <button
                    type="button"
                    aria-expanded={expanded}
                    onClick={() => onToggleSection(row.id)}
                    className="font-label text-label-sm text-status-running hover:underline"
                  >
                    {expanded
                      ? t('projectSettings.hideDetails')
                      : t('projectSettings.showDetails', { count: row.items.length })}
                  </button>
                </div>
                <Expandable open={expanded}>
                  <BudgetDetailList items={row.items} />
                </Expandable>
              </div>
            );
          })}
        </div>
      </div>
    </section>
  );
}
