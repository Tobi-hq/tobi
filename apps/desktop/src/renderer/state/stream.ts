/**
 * Stream state model barrel for Tobi Desktop.
 *
 * Pure renderer logic — no fs, no node builtins. Re-exports types, item
 * normalizers, copy-on-write single/batch reducers (`applyEvent`, `applyEvents`),
 * and `StreamStore` (`useSyncExternalStore` hooks).
 */
export {
  initialState,
  type StreamRow,
  type StreamShellState,
  type StreamState,
  type TerminalLine,
} from './stream/types';
export { computeActiveToolKind, extractTerminalLines } from './stream/normalize';
export {
  appendOptimisticPrompt,
  applyEvent,
  applyEvents,
  rollbackOptimisticPrompt,
  type OptimisticPromptInput,
} from './stream/reducer';
export {
  createStreamStore,
  StreamStore,
  useStreamRows,
  useStreamRowsThrottled,
  useStreamShell,
  useStreamTerminalLines,
} from './stream/store';
