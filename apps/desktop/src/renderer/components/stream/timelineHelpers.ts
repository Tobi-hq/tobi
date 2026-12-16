/**
 * Date-grouping, turn-extraction, and scroll-spy helpers for `ConversationTimeline`.
 *
 * Uses per-row `WeakMap` caching and prefix-stable turn array reuse so
 * streaming assistant/tool deltas perform zero redundant date/preview parsing.
 */
import type { Locale } from '../../i18n';
import type { StreamRow } from '../../state/stream';

// ---------------------------------------------------------------------------
// Types & Constants
// ---------------------------------------------------------------------------

export interface TimelineTurn {
  blockId: string;
  turnId: string;
  preview: string;
  timestampMs: number | null;
  timeLabel: string;
  dayKey: string;
}

export interface TimelineDayGroup {
  id: string;
  dayKey: string;
  title: string;
  relativeBadge: string | null;
  turns: TimelineTurn[];
  firstMs: number | null;
  lastMs: number | null;
}

const QUOTE_TAG_RE = /@\[Quote:\s*([^\]]+)\]/g;
const MULTI_WS_RE = /\s+/g;

const promptTurnCache = new WeakMap<StreamRow, { label: string; blockId: string; turn: TimelineTurn }>();
let prevTurnsRows: StreamRow[] | null = null;
let prevTurnsLabel = '';
let prevTurnsResult: TimelineTurn[] = [];

// ---------------------------------------------------------------------------
// Date & Formatting Helpers
// ---------------------------------------------------------------------------

function parseTimestampMs(raw?: string): number | null {
  if (!raw) return null;
  const ms = Date.parse(raw);
  return Number.isFinite(ms) ? ms : null;
}

function formatTimeHm(ms: number | null): string {
  if (ms === null) return '';
  const d = new Date(ms);
  const hh = String(d.getHours()).padStart(2, '0');
  const mm = String(d.getMinutes()).padStart(2, '0');
  return `${hh}:${mm}`;
}

function getLocalDayKey(ms: number | null): string {
  if (ms === null) return 'undated';
  const d = new Date(ms);
  const yyyy = d.getFullYear();
  const mm = String(d.getMonth() + 1).padStart(2, '0');
  const dd = String(d.getDate()).padStart(2, '0');
  return `${yyyy}-${mm}-${dd}`;
}

function formatDayHeading(
  ms: number | null,
  locale: Locale,
  fallbackTitle: string,
  todayLabel: string,
  yesterdayLabel: string,
): { title: string; relativeBadge: string | null } {
  if (ms === null) {
    return { title: fallbackTitle, relativeBadge: null };
  }
  const d = new Date(ms);
  const now = new Date();
  const todayStart = new Date(now.getFullYear(), now.getMonth(), now.getDate()).getTime();
  const dateStart = new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime();
  const diffDays = Math.round((todayStart - dateStart) / (24 * 60 * 60 * 1000));

  const relativeBadge =
    diffDays === 0 ? todayLabel : diffDays === 1 ? yesterdayLabel : null;
  const includeYear = d.getFullYear() !== now.getFullYear();

  if (locale === 'zh') {
    const weekdays = ['周日', '周一', '周二', '周三', '周四', '周五', '周六'];
    const base = `${d.getMonth() + 1}月${d.getDate()}日 ${weekdays[d.getDay()]}`;
    return {
      title: includeYear ? `${d.getFullYear()}年${base}` : base,
      relativeBadge,
    };
  }

  const months = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
  const weekdays = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'];
  const base = `${weekdays[d.getDay()]}, ${months[d.getMonth()]} ${d.getDate()}`;
  return {
    title: includeYear ? `${base}, ${d.getFullYear()}` : base,
    relativeBadge,
  };
}

/** Formats a start/end timestamp range as `HH:mm` or `HH:mm – HH:mm`. */
export function formatTimeRange(firstMs: number | null, lastMs: number | null): string {
  if (firstMs === null) return '';
  const t1 = formatTimeHm(firstMs);
  const t2 = formatTimeHm(lastMs ?? firstMs);
  if (!t1) return '';
  return t1 === t2 ? t1 : `${t1} – ${t2}`;
}

function buildPromptPreview(
  row: Extract<StreamRow, { type: 'prompt' }>,
  attachmentOnlyLabel: string,
): string {
  const raw = row.text
    .replace(QUOTE_TAG_RE, (_m, inner: string) => `@Quote ${inner.trim()}`)
    .replace(MULTI_WS_RE, ' ')
    .trim();
  if (raw) {
    return raw.length > 96 ? `${raw.slice(0, 95)}…` : raw;
  }
  const firstAtt = row.attachments?.[0];
  if (firstAtt) {
    const lbl = (firstAtt.label || firstAtt.ref || '').replace(MULTI_WS_RE, ' ').trim();
    if (lbl) {
      const tagged = firstAtt.prefix ? `@${firstAtt.prefix}:${lbl}` : `@${lbl}`;
      return tagged.length > 96 ? `${tagged.slice(0, 95)}…` : tagged;
    }
  }
  return attachmentOnlyLabel;
}

// ---------------------------------------------------------------------------
// Primary Exported Builders
// ---------------------------------------------------------------------------

/**
 * Extracts `TimelineTurn[]` from `rows` using per-row `WeakMap` memoization
 * and returns the previous array reference when no prompt rows changed.
 */
export function extractTimelineTurns(
  rows: StreamRow[],
  attachmentOnlyLabel: string,
): TimelineTurn[] {
  if (rows === prevTurnsRows && attachmentOnlyLabel === prevTurnsLabel) {
    return prevTurnsResult;
  }

  const list: TimelineTurn[] = [];
  let sameAsPrev = attachmentOnlyLabel === prevTurnsLabel;

  for (let i = 0; i < rows.length; i += 1) {
    const row = rows[i];
    if (row.type !== 'prompt') continue;
    const blockId = `p-${row.turnId}-${i}`;
    const cached = promptTurnCache.get(row);
    let turn: TimelineTurn;
    if (cached && cached.label === attachmentOnlyLabel && cached.blockId === blockId) {
      turn = cached.turn;
    } else {
      const ms = parseTimestampMs(row.timestamp);
      turn = {
        blockId,
        turnId: row.turnId,
        preview: buildPromptPreview(row, attachmentOnlyLabel),
        timestampMs: ms,
        timeLabel: formatTimeHm(ms),
        dayKey: getLocalDayKey(ms),
      };
      promptTurnCache.set(row, { label: attachmentOnlyLabel, blockId, turn });
    }
    if (sameAsPrev && prevTurnsResult[list.length] !== turn) {
      sameAsPrev = false;
    }
    list.push(turn);
  }

  if (sameAsPrev && list.length === prevTurnsResult.length) {
    prevTurnsRows = rows;
    return prevTurnsResult;
  }

  prevTurnsRows = rows;
  prevTurnsLabel = attachmentOnlyLabel;
  prevTurnsResult = list;
  return list;
}

/** Groups chronological timeline turns by local calendar date (`YYYY-MM-DD`). */
export function buildDateGroups(
  turns: TimelineTurn[],
  locale: Locale,
  fallbackTitle: string,
  todayLabel: string,
  yesterdayLabel: string,
): TimelineDayGroup[] {
  if (turns.length === 0) return [];

  const groups: TimelineDayGroup[] = [];
  for (const turn of turns) {
    const prev = groups[groups.length - 1];
    if (prev && prev.dayKey === turn.dayKey) {
      prev.turns.push(turn);
      if (turn.timestampMs !== null) {
        if (prev.firstMs === null || turn.timestampMs < prev.firstMs) {
          prev.firstMs = turn.timestampMs;
        }
        if (prev.lastMs === null || turn.timestampMs > prev.lastMs) {
          prev.lastMs = turn.timestampMs;
        }
      }
      continue;
    }

    const { title, relativeBadge } = formatDayHeading(
      turn.timestampMs,
      locale,
      fallbackTitle,
      todayLabel,
      yesterdayLabel,
    );
    groups.push({
      id: `${turn.dayKey}:${groups.length}`,
      dayKey: turn.dayKey,
      title,
      relativeBadge,
      turns: [turn],
      firstMs: turn.timestampMs,
      lastMs: turn.timestampMs,
    });
  }
  return groups;
}
