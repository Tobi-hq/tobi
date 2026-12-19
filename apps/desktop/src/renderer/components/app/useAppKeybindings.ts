/**
 * Global window keyboard shortcut listener for `App.tsx`.
 *
 * Dispatches user-customizable keybindings (palette, rail, inspector,
 * settings, new thread, zoom) and fixed thread navigation chords.
 */
import { useEffect, type Dispatch, type SetStateAction } from 'react';
import type { Thread } from '../../../rpc/protocol';
import { matchesChord, matchPluginKeybinding, type KeybindingMap } from '../../state/keybindings';
import type { PaletteScope } from '../CommandPalette';
import type { InspectorTabRequest } from '../Inspector';
import type { NavView } from '../LeftRail';
import type { SettingsCategory, SettingsScope } from '../settings/model';

export interface UseAppKeybindingsParams {
  keybindings: KeybindingMap;
  openPalette: (scope?: PaletteScope) => void;
  setRailCollapsed: Dispatch<SetStateAction<boolean>>;
  setInspectorOpen: Dispatch<SetStateAction<boolean>>;
  view: NavView;
  setView: Dispatch<SetStateAction<NavView>>;
  setSettingsScope: Dispatch<SetStateAction<SettingsScope>>;
  setSettingsProjectKey: Dispatch<SetStateAction<string | null>>;
  setSettingsInitialCategory: Dispatch<SetStateAction<SettingsCategory | null>>;
  goNewConversation: (recordHistory?: boolean, targetWorkspaceRoot?: string, projectId?: string) => void;
  goBack: () => void;
  goForward: () => void;
  selectRelativeThread: (delta: 1 | -1) => void;
  thread: Thread | null;
  paletteOpen: boolean;
  openInspectorTab: (kind: InspectorTabRequest['kind'], prefill?: string, filePath?: string, autoSubmit?: boolean) => void;
  togglePinThread: (threadId: string) => void;
  archiveThread: (threadId: string) => void;
  handleZoom: (action: 'in' | 'out' | 'reset') => void;
  onSplitRight?: () => void;
  onSplitDown?: () => void;
}

/** Register global window keydown handlers for desktop shortcuts. */
export function useAppKeybindings({
  keybindings,
  openPalette,
  setRailCollapsed,
  setInspectorOpen,
  view,
  setView,
  setSettingsScope,
  setSettingsProjectKey,
  setSettingsInitialCategory,
  goNewConversation,
  goBack,
  goForward,
  selectRelativeThread,
  thread,
  paletteOpen,
  openInspectorTab,
  togglePinThread,
  archiveThread,
  handleZoom,
  onSplitRight,
  onSplitDown,
}: UseAppKeybindingsParams): void {
  useEffect(() => {
    let lastNavAt = 0;
    const triggerNav = (direction: 'back' | 'forward') => {
      const now = Date.now();
      if (now - lastNavAt < 80) return;
      lastNavAt = now;
      if (direction === 'back') goBack();
      else goForward();
    };
    const unsub = window.tobi?.onWindowNavigate?.((direction) => {
      triggerNav(direction);
    });
    const onMouseBtn = (e: MouseEvent) => {
      if (e.button === 3) {
        e.preventDefault();
        triggerNav('back');
      } else if (e.button === 4) {
        e.preventDefault();
        triggerNav('forward');
      }
    };
    window.addEventListener('mouseup', onMouseBtn, true);
    window.addEventListener('auxclick', onMouseBtn, true);
    return () => {
      unsub?.();
      window.removeEventListener('mouseup', onMouseBtn, true);
      window.removeEventListener('auxclick', onMouseBtn, true);
    };
  }, [goBack, goForward]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (document.body.dataset.recordingKeybinding === '1') return;

      const isBoundElsewhere = (chord: string) =>
        Object.entries(keybindings).some(
          ([id, bound]) => id !== 'command.palette' && bound.toLowerCase() === chord.toLowerCase(),
        );

      if (!isBoundElsewhere('Ctrl+Shift+P') && e.ctrlKey && e.shiftKey && e.key.toLowerCase() === 'p') {
        e.preventDefault();
        openPalette('commands');
        return;
      }
      if (matchesChord(e, keybindings['command.palette'])) {
        e.preventDefault();
        openPalette('threads');
        return;
      }
      if (matchesChord(e, keybindings['ui.sidebar.toggle'])) {
        e.preventDefault();
        setRailCollapsed((v) => !v);
        return;
      }
      if (matchesChord(e, keybindings['ui.drawer.toggle'])) {
        e.preventDefault();
        setInspectorOpen((v) => !v);
        return;
      }
      if (!isBoundElsewhere('Ctrl+Shift+B') && e.ctrlKey && e.shiftKey && e.key.toLowerCase() === 'b') {
        e.preventDefault();
        if (view !== 'conversation') setView('conversation');
        setInspectorOpen((v) => !v);
        return;
      }
      if (matchesChord(e, keybindings['ui.settings'])) {
        e.preventDefault();
        setSettingsScope('user');
        setSettingsInitialCategory(null);
        setView((v) => (v === 'settings' ? 'conversation' : 'settings'));
        return;
      }
      if (e.ctrlKey && e.shiftKey && (e.key === '/' || e.key === '?')) {
        e.preventDefault();
        setSettingsScope('user');
        setSettingsProjectKey(null);
        setSettingsInitialCategory('keyboard');
        setView('settings');
        return;
      }
      if (matchesChord(e, keybindings['thread.new'])) {
        e.preventDefault();
        goNewConversation();
        return;
      }
      if (e.ctrlKey && !e.shiftKey && !e.altKey && e.key === '[') {
        e.preventDefault();
        goBack();
        return;
      }
      if (e.ctrlKey && !e.shiftKey && !e.altKey && e.key === ']') {
        e.preventDefault();
        goForward();
        return;
      }
      if (e.altKey && !e.ctrlKey && !e.shiftKey && e.key === 'ArrowDown') {
        e.preventDefault();
        selectRelativeThread(1);
        return;
      }
      if (e.altKey && !e.ctrlKey && !e.shiftKey && e.key === 'ArrowUp') {
        e.preventDefault();
        selectRelativeThread(-1);
        return;
      }
      if (thread && !paletteOpen && e.ctrlKey && !e.shiftKey && !e.altKey && e.key.toLowerCase() === 't') {
        e.preventDefault();
        openInspectorTab('launcher');
        return;
      }
      if (thread && !paletteOpen && e.altKey && e.shiftKey && e.key.toLowerCase() === 'p') {
        e.preventDefault();
        togglePinThread(thread.thread_id);
        return;
      }
      if (thread && !paletteOpen && e.ctrlKey && e.altKey && !e.shiftKey && e.key.toLowerCase() === 'a') {
        e.preventDefault();
        archiveThread(thread.thread_id);
        return;
      }
      if (matchesChord(e, keybindings['ui.zoom.in'])) {
        e.preventDefault();
        handleZoom('in');
        return;
      }
      if (matchesChord(e, keybindings['ui.zoom.out'])) {
        e.preventDefault();
        handleZoom('out');
        return;
      }
      if (matchesChord(e, keybindings['ui.zoom.reset'])) {
        e.preventDefault();
        handleZoom('reset');
        return;
      }
      if (!paletteOpen && e.ctrlKey && !e.altKey && e.key.toLowerCase() === 'd') {
        e.preventDefault();
        if (e.shiftKey) onSplitDown?.();
        else onSplitRight?.();
        return;
      }

      // Controlled plugin shortcuts — strictly lower priority than all core keybindings above.
      const pluginMatch = matchPluginKeybinding(e, keybindings, {
        hasThread: Boolean(thread),
        paletteOpen,
      });
      if (pluginMatch) {
        e.preventDefault();
        pluginMatch.onTrigger();
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [
    archiveThread,
    goBack,
    goForward,
    goNewConversation,
    handleZoom,
    keybindings,
    onSplitDown,
    onSplitRight,
    openInspectorTab,
    openPalette,
    paletteOpen,
    selectRelativeThread,
    thread,
    togglePinThread,
    view,
  ]);
}
