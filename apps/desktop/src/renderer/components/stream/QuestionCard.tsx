/**
 * Compact docked interactive question card anchored directly above the composer
 * (outside the scrolling message list) for `ask_user_question` prompts.
 */
import { memo, useCallback, useEffect, useMemo, useRef, useState } from 'react';
import type { TobiRpcClient } from '../../../rpc/client';
import type { PendingQuestion, QuestionAnswer, QuestionItem } from '../../../rpc/protocol';
import { useI18n } from '../../i18n';
import { Button, Icon, cx } from '../ui';

interface DraftAnswer {
  selected: string[];
  otherText: string;
}

function isQuestionAnswered(draft: DraftAnswer | undefined): boolean {
  if (!draft) return false;
  return draft.selected.length > 0 || draft.otherText.trim().length > 0;
}

/** Compact floating question prompt card wired to `question.resolve`. */
export const QuestionCard = memo(function QuestionCard({
  question,
  client,
  threadId,
  keyboardEnabled = true,
}: {
  question: PendingQuestion;
  client: TobiRpcClient;
  threadId: string;
  keyboardEnabled?: boolean;
}) {
  const { t } = useI18n();
  const questions = useMemo(() => question.questions ?? [], [question.questions]);
  const [stepIdx, setStepIdx] = useState(0);
  const [collapsed, setCollapsed] = useState(false);
  const [focusedRowIdx, setFocusedRowIdx] = useState<number>(0);
  const [drafts, setDrafts] = useState<Record<string, DraftAnswer>>({});
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const cardRef = useRef<HTMLDivElement>(null);
  const otherInputRef = useRef<HTMLInputElement>(null);

  const safeIdx = Math.min(Math.max(stepIdx, 0), Math.max(0, questions.length - 1));
  const activeQ = questions[safeIdx];
  const hasAnyAnswer = useMemo(
    () => questions.some((q) => isQuestionAnswered(drafts[q.id])),
    [drafts, questions],
  );

  const submit = useCallback(
    async (cancelled: boolean) => {
      setBusy(true);
      setError(null);
      try {
        const answers: QuestionAnswer[] = cancelled
          ? []
          : questions.map((q) => {
              const d = drafts[q.id];
              const ot = d ? d.otherText.trim() : '';
              return {
                id: q.id,
                question: q.question,
                selected: d ? [...d.selected] : [],
                ...(ot ? { other_text: ot } : {}),
              };
            });
        await client.call('question.resolve', {
          thread_id: threadId,
          question_id: question.question_id,
          answers,
          cancelled,
        });
      } catch (e) {
        setError(e instanceof Error ? e.message : String(e));
      } finally {
        setBusy(false);
      }
    },
    [client, drafts, question.question_id, questions, threadId],
  );

  const updateDraft = useCallback(
    (qid: string, updater: (prev: DraftAnswer, q: QuestionItem) => DraftAnswer) => {
      const qObj = questions.find((item) => item.id === qid);
      if (!qObj) return;
      setDrafts((prev) => {
        const curr = prev[qid] ?? { selected: [], otherText: '' };
        return { ...prev, [qid]: updater(curr, qObj) };
      });
    },
    [questions],
  );

  const toggleOption = useCallback(
    (label: string, rowIdx: number) => {
      if (!activeQ) return;
      setFocusedRowIdx(rowIdx);
      const isMulti = Boolean(activeQ.multi_select);
      updateDraft(activeQ.id, (curr) => {
        if (isMulti) {
          const exists = curr.selected.includes(label);
          const nextSel = exists
            ? curr.selected.filter((x) => x !== label)
            : [...curr.selected, label];
          return { ...curr, selected: nextSel };
        }
        return { selected: [label], otherText: '' };
      });
    },
    [activeQ, updateDraft],
  );

  const isLastStep = safeIdx >= questions.length - 1;

  const handlePrimaryAction = useCallback(() => {
    if (busy) return;
    if (!isLastStep) {
      setStepIdx((i) => Math.min(questions.length - 1, i + 1));
      setFocusedRowIdx(0);
      return;
    }
    if (!hasAnyAnswer) return;
    void submit(false);
  }, [busy, hasAnyAnswer, isLastStep, questions.length, submit]);

  const handleSkipAction = useCallback(() => {
    if (busy) return;
    if (!isLastStep) {
      setStepIdx((i) => Math.min(questions.length - 1, i + 1));
      setFocusedRowIdx(0);
      return;
    }
    if (hasAnyAnswer) {
      void submit(false);
    } else {
      void submit(true);
    }
  }, [busy, hasAnyAnswer, isLastStep, questions.length, submit]);

  useEffect(() => {
    if (!keyboardEnabled || collapsed || busy || !activeQ) return undefined;
    const allowOther = activeQ.allow_other !== false || activeQ.options.length === 0;
    const totalRows = activeQ.options.length + (allowOther ? 1 : 0);

    const onKeyDown = (e: KeyboardEvent) => {
      if (e.defaultPrevented || e.metaKey || e.ctrlKey || e.altKey) return;
      if (typeof document !== 'undefined' && document.querySelector('[role="dialog"], [aria-modal="true"]')) {
        return;
      }
      const target = e.target as HTMLElement | null;
      const myPane = cardRef.current?.closest('main') ?? null;
      if (myPane) {
        if (myPane.getAttribute('data-pane-focused') === 'false') return;
        const targetPane = target?.closest?.('main') ?? null;
        if (targetPane && targetPane !== myPane) return;
        const activeEl =
          typeof document !== 'undefined' && document.activeElement instanceof HTMLElement
            ? document.activeElement
            : null;
        const activePane = activeEl?.closest?.('main') ?? null;
        if (activePane && activePane !== myPane) return;
      }
      const inEditable =
        target != null &&
        (target.tagName === 'INPUT' ||
          target.tagName === 'TEXTAREA' ||
          target.isContentEditable);
      if (inEditable) return;

      if (e.key >= '1' && e.key <= '9') {
        const idx = Number(e.key) - 1;
        if (idx < activeQ.options.length) {
          e.preventDefault();
          toggleOption(activeQ.options[idx].label, idx);
        } else if (allowOther && idx === activeQ.options.length) {
          e.preventDefault();
          setFocusedRowIdx(idx);
          otherInputRef.current?.focus();
        }
        return;
      }

      if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
        if (totalRows <= 0) return;
        e.preventDefault();
        const delta = e.key === 'ArrowDown' ? 1 : -1;
        const nextIdx = (focusedRowIdx + delta + totalRows) % totalRows;
        setFocusedRowIdx(nextIdx);
        if (!activeQ.multi_select && nextIdx < activeQ.options.length) {
          toggleOption(activeQ.options[nextIdx].label, nextIdx);
        } else if (allowOther && nextIdx === activeQ.options.length) {
          otherInputRef.current?.focus();
        }
        return;
      }

      if (e.key === 'ArrowLeft' && questions.length > 1) {
        e.preventDefault();
        setStepIdx((i) => Math.max(0, i - 1));
        setFocusedRowIdx(0);
        return;
      }

      if (e.key === 'ArrowRight' && questions.length > 1) {
        e.preventDefault();
        setStepIdx((i) => Math.min(questions.length - 1, i + 1));
        setFocusedRowIdx(0);
        return;
      }

      if (e.key === 'Enter' && !e.shiftKey) {
        e.preventDefault();
        handlePrimaryAction();
        return;
      }

      if (e.key === 'Escape') {
        e.preventDefault();
        void submit(true);
      }
    };

    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [
    activeQ,
    busy,
    collapsed,
    focusedRowIdx,
    handlePrimaryAction,
    keyboardEnabled,
    questions.length,
    submit,
    toggleOption,
  ]);

  if (!activeQ) return null;

  const activeDraft: DraftAnswer = drafts[activeQ.id] ?? { selected: [], otherText: '' };
  const isMulti = Boolean(activeQ.multi_select);
  const allowOther = activeQ.allow_other !== false || activeQ.options.length === 0;
  const otherIndex = activeQ.options.length + 1;
  const otherActive = activeDraft.otherText.trim().length > 0;

  return (
    <div
      ref={cardRef}
      className="mb-3 overflow-hidden rounded-2xl border border-hairline bg-surface-container-lowest shadow-popover"
    >
      <div className="flex items-center justify-between gap-2 px-4 py-3">
        <div className="flex min-w-0 flex-1 items-center gap-2">
          <Icon name="help_outline" size={16} className="shrink-0 text-on-surface-variant" />
          <span className="truncate font-body text-body-md font-medium text-on-surface">
            {activeQ.question}
          </span>
          {isMulti && activeQ.options.length > 0 && (
            <span className="shrink-0 rounded-md border border-hairline bg-surface-container px-2 py-0 font-label text-label-sm text-on-surface-variant">
              {t('question.multiChoice')}
            </span>
          )}
        </div>

        <div className="flex shrink-0 items-center gap-1">
          {questions.length > 1 && (
            <>
              <button
                type="button"
                disabled={busy || safeIdx === 0}
                aria-label={t('question.previous')}
                title={t('question.previous')}
                onClick={() => {
                  setStepIdx((i) => Math.max(0, i - 1));
                  setFocusedRowIdx(0);
                }}
                className="inline-flex h-6 w-6 items-center justify-center rounded-md text-on-surface-variant transition-colors hover:bg-surface-container hover:text-on-surface disabled:opacity-40"
              >
                <Icon name="arrow_back" size={14} />
              </button>
              <span className="px-1 font-code text-label-sm tabular-nums text-on-surface-variant">
                {`${safeIdx + 1}/${questions.length}`}
              </span>
              <button
                type="button"
                disabled={busy || safeIdx >= questions.length - 1}
                aria-label={t('question.next')}
                title={t('question.next')}
                onClick={() => {
                  setStepIdx((i) => Math.min(questions.length - 1, i + 1));
                  setFocusedRowIdx(0);
                }}
                className="inline-flex h-6 w-6 items-center justify-center rounded-md text-on-surface-variant transition-colors hover:bg-surface-container hover:text-on-surface disabled:opacity-40"
              >
                <Icon name="arrow_forward" size={14} />
              </button>
            </>
          )}
          <button
            type="button"
            aria-label={collapsed ? t('question.expand') : t('question.collapse')}
            title={collapsed ? t('question.expand') : t('question.collapse')}
            onClick={() => setCollapsed((v) => !v)}
            className="inline-flex h-6 w-6 items-center justify-center rounded-md text-on-surface-variant transition-colors hover:bg-surface-container hover:text-on-surface"
          >
            <Icon name={collapsed ? 'expand_less' : 'expand_more'} size={15} />
          </button>
          <button
            type="button"
            disabled={busy}
            aria-label={t('question.dismiss')}
            title={t('question.dismiss')}
            onClick={() => void submit(true)}
            className="inline-flex h-6 w-6 items-center justify-center rounded-md text-on-surface-variant transition-colors hover:bg-surface-container hover:text-on-surface disabled:opacity-40"
          >
            <Icon name="close" size={14} />
          </button>
        </div>
      </div>

      {!collapsed && (
        <div className="flex flex-col gap-2 px-3 pb-3">
          <div className="flex flex-col gap-1">
            {activeQ.options.map((opt, idx) => {
              const selected = activeDraft.selected.includes(opt.label);
              const isFocused = focusedRowIdx === idx;
              return (
                <button
                  key={opt.label}
                  type="button"
                  disabled={busy}
                  onClick={() => toggleOption(opt.label, idx)}
                  className={cx(
                    'flex w-full items-center gap-3 rounded-lg border px-3 py-2 text-left transition-colors',
                    selected
                      ? 'border-primary bg-primary/10'
                      : isFocused
                        ? 'border-hairline bg-surface-container-low/80 hover:bg-surface-container-low'
                        : 'border-hairline/70 bg-surface-container-low/40 hover:bg-surface-container-low',
                  )}
                >
                  <span
                    className={cx(
                      'inline-flex h-5 w-5 shrink-0 items-center justify-center rounded font-code text-label-sm tabular-nums',
                      selected
                        ? 'bg-primary text-on-primary'
                        : 'bg-surface-container text-on-surface-variant',
                    )}
                  >
                    {idx + 1}
                  </span>
                  <span className="min-w-0 flex-1">
                    <span className="block font-body text-body-md text-on-surface">
                      {opt.label}
                    </span>
                    {opt.description && (
                      <span className="block font-body text-body-sm text-on-surface-variant">
                        {opt.description}
                      </span>
                    )}
                  </span>
                </button>
              );
            })}

            {allowOther && (
              <div
                onClick={() => otherInputRef.current?.focus()}
                className={cx(
                  'flex w-full cursor-text items-center gap-3 rounded-lg border px-3 py-2 transition-colors',
                  otherActive
                    ? 'border-primary bg-primary/10'
                    : 'border-hairline/70 bg-surface-container-low/40 focus-within:border-primary/60 focus-within:bg-surface-container-low',
                )}
              >
                <span
                  className={cx(
                    'inline-flex h-5 w-5 shrink-0 items-center justify-center rounded font-code text-label-sm tabular-nums',
                    otherActive
                      ? 'bg-primary text-on-primary'
                      : 'bg-surface-container text-on-surface-variant',
                  )}
                >
                  {otherIndex}
                </span>
                <input
                  ref={otherInputRef}
                  type="text"
                  value={activeDraft.otherText}
                  disabled={busy}
                  onFocus={() => setFocusedRowIdx(activeQ.options.length)}
                  onChange={(e) => {
                    const nextVal = e.target.value;
                    updateDraft(activeQ.id, (curr) => ({
                      selected: !isMulti && nextVal.trim() ? [] : curr.selected,
                      otherText: nextVal,
                    }));
                  }}
                  onKeyDown={(e) => {
                    if (e.key === 'Enter' && !e.shiftKey) {
                      e.preventDefault();
                      handlePrimaryAction();
                    } else if (e.key === 'Escape') {
                      e.preventDefault();
                      otherInputRef.current?.blur();
                    }
                  }}
                  placeholder={t('question.otherPlaceholder')}
                  className="min-w-0 flex-1 bg-transparent font-body text-body-md text-on-surface placeholder:text-on-surface-variant focus:outline-none"
                />
              </div>
            )}
          </div>

          <div className="flex items-center justify-between gap-2 pt-1">
            <div className="min-w-0 flex-1">
              {error && (
                <span className="truncate font-body text-body-sm text-error">{error}</span>
              )}
            </div>
            <div className="flex shrink-0 items-center gap-2">
              <Button variant="ghost" size="sm" disabled={busy} onClick={handleSkipAction}>
                {t('question.skip')}
              </Button>
              <Button
                variant="primary"
                size="sm"
                loading={busy}
                disabled={busy || (isLastStep && !hasAnyAnswer)}
                onClick={handlePrimaryAction}
              >
                {isLastStep ? t('question.submit') : t('question.continue')}
              </Button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
});
