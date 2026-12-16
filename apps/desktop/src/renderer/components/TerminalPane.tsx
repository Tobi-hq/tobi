/**
 * TerminalPane — interactive PTY terminal lazily powered by `@xterm/xterm` and
 * `tobi-app-server` `terminal.*` JSON-RPC methods (ConPTY on Windows, PTY on POSIX).
 *
 * `@xterm/xterm`, `@xterm/addon-fit`, and `xterm.css` are dynamically imported
 * only when a terminal tab becomes active, keeping them out of the initial boot bundle.
 * Pure-RPC component: communicates strictly via `TobiRpcClient` (no Electron/fs).
 */
import { memo, useCallback, useEffect, useRef, useState } from 'react';
import type { Terminal } from '@xterm/xterm';
import type { FitAddon } from '@xterm/addon-fit';
import type { TobiRpcClient } from '../../rpc/client';
import type { TerminalShellOption } from '../../rpc/protocol';
import { useI18n } from '../i18n';
import { cx } from './ui';
import { TerminalMenu } from './terminal/TerminalMenu';
import { currentTerminalTheme } from './terminal/terminalTheme';

interface Props {
  client: TobiRpcClient;
  threadId?: string;
  workspaceRoot?: string;
  active: boolean;
  onTitleChange?: (title: string) => void;
}

/** Render an interactive ConPTY/PTY terminal panel with lazy xterm initialization. */
export const TerminalPane = memo(function TerminalPane({
  client,
  threadId,
  workspaceRoot,
  active,
  onTitleChange,
}: Props) {
  const { t } = useI18n();
  const hostRef = useRef<HTMLDivElement>(null);
  const termRef = useRef<Terminal | null>(null);
  const fitRef = useRef<FitAddon | null>(null);
  const terminalIdRef = useRef<string | null>(null);
  const initializedRef = useRef(false);
  const creatingRef = useRef(false);
  const disposedRef = useRef(false);
  const writeChainRef = useRef<Promise<void>>(Promise.resolve());
  const earlyBufferRef = useRef<Map<string, string[]>>(new Map());
  const lastSizeRef = useRef<{ cols: number; rows: number }>({ cols: 80, rows: 24 });
  const onTitleChangeRef = useRef(onTitleChange);
  onTitleChangeRef.current = onTitleChange;

  const [shellPath, setShellPath] = useState<string>('');
  const [availableShells, setAvailableShells] = useState<TerminalShellOption[]>([]);
  const [exitedCode, setExitedCode] = useState<number | null>(null);
  const [spawnError, setSpawnError] = useState<string | null>(null);
  const [starting, setStarting] = useState(true);

  const enqueueWrite = useCallback(
    (data: string) => {
      const tid = terminalIdRef.current;
      if (!tid || !data) return;
      writeChainRef.current = writeChainRef.current
        .then(() => client.call('terminal.write', { terminal_id: tid, data }))
        .then(() => undefined)
        .catch(() => undefined);
    },
    [client],
  );

  const syncSize = useCallback(() => {
    const term = termRef.current;
    const fit = fitRef.current;
    const host = hostRef.current;
    if (!term || !fit || !host) return;
    if (host.clientWidth === 0 || host.clientHeight === 0) return;
    try {
      fit.fit();
    } catch {
      return;
    }
    const cols = term.cols;
    const rows = term.rows;
    const tid = terminalIdRef.current;
    if (tid && (lastSizeRef.current.cols !== cols || lastSizeRef.current.rows !== rows)) {
      lastSizeRef.current = { cols, rows };
      void client.call('terminal.resize', { terminal_id: tid, cols, rows }).catch(() => undefined);
    } else {
      lastSizeRef.current = { cols, rows };
    }
  }, [client]);

  const spawnSession = useCallback(
    async (requestedShell?: string) => {
      const prevId = terminalIdRef.current;
      terminalIdRef.current = null;
      if (prevId) {
        void client.call('terminal.close', { terminal_id: prevId }).catch(() => undefined);
      }

      termRef.current?.reset();
      setExitedCode(null);
      setSpawnError(null);
      setStarting(true);
      creatingRef.current = true;
      earlyBufferRef.current.clear();

      try {
        syncSize();
        const cols = termRef.current?.cols ?? lastSizeRef.current.cols ?? 80;
        const rows = termRef.current?.rows ?? lastSizeRef.current.rows ?? 24;
        const res = await client.call('terminal.create', {
          ...(threadId ? { thread_id: threadId } : {}),
          ...(workspaceRoot ? { cwd: workspaceRoot } : {}),
          ...(requestedShell ? { shell: requestedShell } : {}),
          cols,
          rows,
        });
        if (disposedRef.current) {
          void client.call('terminal.close', { terminal_id: res.terminal_id }).catch(() => undefined);
          return;
        }
        terminalIdRef.current = res.terminal_id;
        creatingRef.current = false;
        lastSizeRef.current = { cols: res.cols, rows: res.rows };
        setShellPath(res.shell);
        setAvailableShells(Array.isArray(res.available_shells) ? res.available_shells : []);
        onTitleChangeRef.current?.(res.shell);

        const buffered = earlyBufferRef.current.get(res.terminal_id);
        earlyBufferRef.current.clear();
        if (buffered && buffered.length > 0 && termRef.current) {
          for (const chunk of buffered) {
            termRef.current.write(chunk);
          }
        }
        requestAnimationFrame(() => {
          syncSize();
          if (active) termRef.current?.focus();
        });
      } catch (e) {
        creatingRef.current = false;
        earlyBufferRef.current.clear();
        const msg = e instanceof Error ? e.message : String(e);
        setSpawnError(msg);
      } finally {
        if (!disposedRef.current) setStarting(false);
      }
    },
    [active, client, syncSize, threadId, workspaceRoot],
  );

  // Lazily load & initialize xterm once this terminal tab first becomes active.
  useEffect(() => {
    if (!active && !initializedRef.current) return undefined;
    if (initializedRef.current) return undefined;
    const host = hostRef.current;
    if (!host) return undefined;

    initializedRef.current = true;
    disposedRef.current = false;

    let cleanup: (() => void) | undefined;

    void Promise.all([
      import('@xterm/xterm'),
      import('@xterm/addon-fit'),
      import('@xterm/xterm/css/xterm.css'),
    ]).then(([xtermMod, fitMod]) => {
      if (disposedRef.current || !hostRef.current) return;

      const term = new xtermMod.Terminal({
        cursorBlink: true,
        cursorStyle: 'block',
        fontSize: 13,
        lineHeight: 1.35,
        fontFamily:
          'var(--ui-code-font), "JetBrains Mono Variable", "Cascadia Code", "Consolas", ui-monospace, monospace',
        scrollback: 5000,
        theme: currentTerminalTheme(),
        convertEol: false,
        allowProposedApi: false,
      });
      const fit = new fitMod.FitAddon();
      term.loadAddon(fit);
      term.open(host);
      termRef.current = term;
      fitRef.current = fit;

      term.attachCustomKeyEventHandler((ev) => {
        if (ev.type !== 'keydown') return true;
        const key = ev.key.toLowerCase();
        if ((ev.ctrlKey || ev.metaKey) && !ev.altKey && !ev.shiftKey && key === 'c') {
          if (term.hasSelection()) {
            const sel = term.getSelection();
            if (sel) void navigator.clipboard?.writeText(sel);
            term.clearSelection();
            return false;
          }
          return true;
        }
        if ((ev.ctrlKey || ev.metaKey) && !ev.altKey && ev.shiftKey && key === 'c') {
          const sel = term.getSelection();
          if (sel) void navigator.clipboard?.writeText(sel);
          return false;
        }
        if ((ev.ctrlKey || ev.metaKey) && !ev.altKey && ev.shiftKey && key === 'v') {
          void navigator.clipboard
            ?.readText()
            .then((txt) => {
              if (txt) enqueueWrite(txt);
            })
            .catch(() => undefined);
          return false;
        }
        return true;
      });

      const dataSub = term.onData((data) => {
        enqueueWrite(data);
      });

      const unsubNotif = client.onNotification((msg) => {
        const params = (msg.params ?? {}) as Record<string, unknown>;
        if (msg.method === 'terminal.output') {
          const tid = typeof params.terminal_id === 'string' ? params.terminal_id : '';
          const data = typeof params.data === 'string' ? params.data : '';
          if (!tid || !data) return;
          if (terminalIdRef.current === tid) {
            term.write(data);
            return;
          }
          if (creatingRef.current && !terminalIdRef.current) {
            const list = earlyBufferRef.current.get(tid) ?? [];
            if (list.length < 200) {
              list.push(data);
              earlyBufferRef.current.set(tid, list);
            }
          }
        } else if (msg.method === 'terminal.exit') {
          const tid = typeof params.terminal_id === 'string' ? params.terminal_id : '';
          const code = typeof params.exit_code === 'number' ? params.exit_code : 0;
          if (terminalIdRef.current === tid) {
            setExitedCode(code);
          }
        }
      });

      const observer = new ResizeObserver(() => {
        syncSize();
      });
      observer.observe(host);

      const themeObs = new MutationObserver(() => {
        term.options.theme = currentTerminalTheme();
      });
      if (typeof document !== 'undefined') {
        themeObs.observe(document.documentElement, {
          attributes: true,
          attributeFilter: ['class'],
        });
      }

      void spawnSession();

      cleanup = () => {
        themeObs.disconnect();
        observer.disconnect();
        unsubNotif();
        dataSub.dispose();
        const tid = terminalIdRef.current;
        terminalIdRef.current = null;
        if (tid) {
          void client.call('terminal.close', { terminal_id: tid }).catch(() => undefined);
        }
        term.dispose();
        termRef.current = null;
        fitRef.current = null;
      };
    });

    return () => {
      disposedRef.current = true;
      initializedRef.current = false;
      cleanup?.();
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [active, client, threadId, workspaceRoot]);

  // Refit and focus whenever this terminal tab becomes active.
  useEffect(() => {
    if (!active) return;
    const raf = requestAnimationFrame(() => {
      syncSize();
      termRef.current?.focus();
    });
    return () => cancelAnimationFrame(raf);
  }, [active, syncSize]);

  return (
    <div
      role="tabpanel"
      aria-label="Terminal"
      className={cx(
        'min-h-0 flex-1 flex-col bg-surface-container-lowest',
        active ? 'flex' : 'hidden',
      )}
    >
      <div className="flex h-9 shrink-0 items-center justify-between gap-2 border-b border-hairline px-3">
        <span
          title={shellPath || t('terminal.starting')}
          className="min-w-0 flex-1 truncate font-label text-label-md text-on-surface"
        >
          {shellPath || (starting ? t('terminal.starting') : t('workbench.terminal'))}
        </span>

        <TerminalMenu
          shellPath={shellPath}
          availableShells={availableShells}
          onClear={() => {
            termRef.current?.clear();
            termRef.current?.focus();
          }}
          onCopy={() => {
            const sel = termRef.current?.getSelection();
            if (sel) void navigator.clipboard?.writeText(sel);
            termRef.current?.focus();
          }}
          onPaste={() => {
            void navigator.clipboard
              ?.readText()
              .then((txt) => {
                if (txt) enqueueWrite(txt);
              })
              .catch(() => undefined);
            termRef.current?.focus();
          }}
          onRestart={() => void spawnSession(shellPath || undefined)}
          onSwitchShell={(executable) => void spawnSession(executable)}
        />
      </div>

      {spawnError && (
        <div className="flex items-center justify-between gap-2 border-b border-hairline bg-error-container/50 px-3 py-1 font-body text-body-sm text-on-error-container">
          <span className="truncate">{t('terminal.newShellError', { error: spawnError })}</span>
          <button
            type="button"
            onClick={() => void spawnSession()}
            className="shrink-0 rounded px-2 py-0 font-label text-label-sm underline"
          >
            {t('terminal.restart')}
          </button>
        </div>
      )}

      <div
        ref={hostRef}
        onClick={() => termRef.current?.focus()}
        className="min-h-0 flex-1 overflow-hidden px-3 py-2"
      />

      {exitedCode !== null && (
        <div className="flex shrink-0 items-center justify-between gap-2 border-t border-hairline bg-surface-container-low px-3 py-1">
          <span className="font-body text-body-sm text-on-surface-variant">
            {t('terminal.exited', { code: exitedCode })}
          </span>
          <button
            type="button"
            onClick={() => void spawnSession(shellPath || undefined)}
            className="rounded-md border border-hairline bg-surface-container-lowest px-2 py-1 font-label text-label-sm text-on-surface hover:bg-surface-container"
          >
            {t('terminal.restart')}
          </button>
        </div>
      )}
    </div>
  );
});
