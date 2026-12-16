/**
 * Pure data normalization, avatar palette assignment, and timeline graph
 * projection helpers for the Agent Swarm Workbench.
 */
import type { SubagentRunRecord, SwarmMessageRecord } from '../../../../rpc/protocol';

export type SwarmTab = 'overview' | 'board' | 'members' | 'graph';
export type SwarmGraphMode = 'hive' | 'mentions';

export interface SwarmAvatarTheme {
  bg: string;
  fg: string;
  accent: string;
  border: string;
}

export interface SwarmMemberNode {
  handle: string;
  displayName: string;
  isCoordinator: boolean;
  runId?: string;
  threadId: string;
  profile: string;
  role: string;
  goal: string;
  status: string;
  model?: string;
  currentTool?: string | null;
  toolCallsCount: number;
  durationS?: number;
  pendingApprovalsCount: number;
  lastSeq: number | null;
  lastPostPreview: string;
  lastPostAt: number | null;
  resultText?: string;
  error?: string | null;
}

export interface SwarmDirectedEdge {
  from: string;
  to: string;
  count: number;
  isAll: boolean;
  isCurrent: boolean;
}

export interface SwarmGraphSnapshot {
  visibleMessages: SwarmMessageRecord[];
  latestMessage: SwarmMessageRecord | null;
  elapsedLabel: string;
  edges: SwarmDirectedEdge[];
  allBroadcastCount: number;
  noMentionSpeakers: Set<string>;
  workingHandles: string[];
  waitingHandles: string[];
  doneHandles: string[];
  workerTotal: number;
  workerDone: number;
}

const WORKER_THEMES: readonly SwarmAvatarTheme[] = [
  { bg: '#e6f4ea', fg: '#137333', accent: '#34a853', border: '#a8dab5' },
  { bg: '#e8f0fe', fg: '#1967d2', accent: '#4285f4', border: '#aecbfa' },
  { bg: '#f3e8fd', fg: '#7627bb', accent: '#a142f4', border: '#d7aefb' },
  { bg: '#fce8e6', fg: '#c5221f', accent: '#ea4335', border: '#f6aea9' },
  { bg: '#fef7e0', fg: '#b06000', accent: '#fbbc04', border: '#fde293' },
  { bg: '#e4f7fb', fg: '#007b83', accent: '#24c1e0', border: '#a1e4f2' },
];

const COORDINATOR_THEME: SwarmAvatarTheme = {
  bg: '#1c1917',
  fg: '#fef3c7',
  accent: '#f59e0b',
  border: '#d97706',
};

function hashString(input: string): number {
  let h = 2166136261;
  for (let i = 0; i < input.length; i += 1) {
    h ^= input.charCodeAt(i);
    h = Math.imul(h, 16777619);
  }
  return h >>> 0;
}

/** Deterministic avatar color theme for a Swarm member handle. */
export function getSwarmAvatarTheme(
  handle: string,
  isCoordinator = false,
): SwarmAvatarTheme {
  if (isCoordinator || handle === 'coordinator') {
    return COORDINATOR_THEME;
  }
  const idx = hashString(handle.toLowerCase()) % WORKER_THEMES.length;
  return WORKER_THEMES[idx];
}

/** Format an elapsed seconds value cleanly (e.g. `42s`, `12m 08s`, `1h 05m`). */
export function formatSwarmDuration(seconds: number): string {
  const safe = Math.max(0, Math.round(seconds));
  if (safe < 60) return `${safe}s`;
  const mins = Math.floor(safe / 60);
  const secs = safe % 60;
  if (mins < 60) {
    return `${mins}m ${String(secs).padStart(2, '0')}s`;
  }
  const hours = Math.floor(mins / 60);
  const remMins = mins % 60;
  return `${hours}h ${String(remMins).padStart(2, '0')}m`;
}

/** Collapse whitespace/markdown noise into a concise single-line preview. */
export function normalizePreviewText(text: string, maxLen = 110): string {
  const clean = text
    .replace(/`([^`]+)`/g, '$1')
    .replace(/\*\*([^*]+)\*\*/g, '$1')
    .replace(/\s+/g, ' ')
    .trim();
  if (clean.length <= maxLen) return clean;
  return `${clean.slice(0, Math.max(1, maxLen - 1)).trimEnd()}…`;
}

/** Normalize `@coordinator` + subagent runs + board posts into unified member nodes. */
export function buildSwarmMembers(
  members: readonly SubagentRunRecord[],
  messages: readonly SwarmMessageRecord[],
  rootThreadId: string,
  coordinatorModel?: string,
): SwarmMemberNode[] {
  const latestBySender = new Map<string, SwarmMessageRecord>();
  for (const msg of messages) {
    latestBySender.set(msg.sender, msg);
  }

  const anyWorkerRunning = members.some((m) => m.status === 'running');
  const coordLast = latestBySender.get('coordinator');

  const coordinatorNode: SwarmMemberNode = {
    handle: 'coordinator',
    displayName: '@coordinator',
    isCoordinator: true,
    threadId: rootThreadId,
    profile: 'coordinator',
    role: 'Coordinator',
    goal: '',
    status: anyWorkerRunning ? 'running' : 'completed',
    model: coordinatorModel,
    currentTool: null,
    toolCallsCount: 0,
    pendingApprovalsCount: 0,
    lastSeq: coordLast?.seq ?? null,
    lastPostPreview: coordLast ? normalizePreviewText(coordLast.text) : '',
    lastPostAt: coordLast?.created_at ?? null,
  };

  const workerNodes: SwarmMemberNode[] = members.map((m) => {
    const handle = m.name || m.role || m.profile || m.run_id;
    const lastPost = latestBySender.get(handle);
    const fallbackPreview = m.error
      ? `[error] ${normalizePreviewText(m.error)}`
      : m.result_text
        ? normalizePreviewText(m.result_text)
        : normalizePreviewText(m.goal);
    return {
      handle,
      displayName: `@${handle}`,
      isCoordinator: false,
      runId: m.run_id,
      threadId: m.child_thread_id || rootThreadId,
      profile: m.profile,
      role: m.role || m.profile,
      goal: m.goal,
      status: m.status,
      model: m.model,
      currentTool: m.current_tool,
      toolCallsCount: m.tool_calls_count ?? 0,
      durationS: m.duration_s,
      pendingApprovalsCount: m.pending_approvals_count ?? 0,
      lastSeq: lastPost?.seq ?? null,
      lastPostPreview: lastPost ? normalizePreviewText(lastPost.text) : fallbackPreview,
      lastPostAt: lastPost?.created_at ?? m.ended_at ?? m.started_at ?? null,
      resultText: m.result_text,
      error: m.error,
    };
  });

  return [coordinatorNode, ...workerNodes];
}

/** Project Swarm messages up to `upToSeq` into hive clusters and directed mention edges. */
export function computeSwarmGraphSnapshot(
  memberNodes: readonly SwarmMemberNode[],
  messages: readonly SwarmMessageRecord[],
  upToSeq: number,
  isLive: boolean,
  expandAll: boolean,
): SwarmGraphSnapshot {
  const visibleMessages =
    upToSeq > 0 ? messages.filter((m) => m.seq <= upToSeq) : [...messages];
  const latestMessage =
    visibleMessages.length > 0 ? visibleMessages[visibleMessages.length - 1] : null;

  const firstTs = visibleMessages[0]?.created_at ?? 0;
  const lastTs = latestMessage?.created_at ?? firstTs;
  const elapsedLabel = formatSwarmDuration(Math.max(0, lastTs - firstTs));

  const workerHandles = memberNodes.filter((n) => !n.isCoordinator).map((n) => n.handle);
  const knownHandles = new Set(memberNodes.map((n) => n.handle));
  const edgeMap = new Map<string, SwarmDirectedEdge>();
  const noMentionSpeakers = new Set<string>();
  let allBroadcastCount = 0;

  for (const msg of visibleMessages) {
    const isLatest = latestMessage !== null && msg.seq === latestMessage.seq;
    const mentions = Array.isArray(msg.mentions) ? msg.mentions : [];
    const hasAll = mentions.includes('all');
    if (hasAll) allBroadcastCount += 1;

    const targets = new Set<string>();
    for (const target of mentions) {
      if (target === 'all') continue;
      if (target !== msg.sender && knownHandles.has(target)) {
        targets.add(target);
      }
    }

    if (targets.size === 0 && !hasAll) {
      noMentionSpeakers.add(msg.sender);
    }

    for (const target of targets) {
      const key = `${msg.sender}=>${target}:direct`;
      const prev = edgeMap.get(key);
      if (prev) {
        prev.count += 1;
        if (isLatest) prev.isCurrent = true;
      } else {
        edgeMap.set(key, {
          from: msg.sender,
          to: target,
          count: 1,
          isAll: false,
          isCurrent: isLatest,
        });
      }
    }

    if (hasAll && expandAll) {
      for (const target of workerHandles) {
        if (target === msg.sender || targets.has(target)) continue;
        const key = `${msg.sender}=>${target}:all`;
        const prev = edgeMap.get(key);
        if (prev) {
          prev.count += 1;
          if (isLatest) prev.isCurrent = true;
        } else {
          edgeMap.set(key, {
            from: msg.sender,
            to: target,
            count: 1,
            isAll: true,
            isCurrent: isLatest,
          });
        }
      }
    }
  }

  const workingHandles: string[] = [];
  const waitingHandles: string[] = [];
  const doneHandles: string[] = [];

  if (isLive) {
    for (const m of memberNodes) {
      if (m.isCoordinator) continue;
      if (m.status === 'running') {
        if (m.currentTool) workingHandles.push(m.handle);
        else waitingHandles.push(m.handle);
      } else {
        doneHandles.push(m.handle);
      }
    }
  } else {
    const firstMentionSeq = new Map<string, number>();
    const doneSeq = new Map<string, number>();
    const spokenSeq = new Map<string, number>();
    for (const msg of visibleMessages) {
      spokenSeq.set(msg.sender, msg.seq);
      if (/^\s*\[done\]/i.test(msg.text)) {
        doneSeq.set(msg.sender, msg.seq);
      }
      for (const target of msg.mentions) {
        if (target === 'all') {
          for (const wh of workerHandles) {
            if (!firstMentionSeq.has(wh)) firstMentionSeq.set(wh, msg.seq);
          }
        } else if (!firstMentionSeq.has(target)) {
          firstMentionSeq.set(target, msg.seq);
        }
      }
    }

    for (const h of workerHandles) {
      if (doneSeq.has(h)) {
        doneHandles.push(h);
      } else if (spokenSeq.has(h) || firstMentionSeq.has(h)) {
        workingHandles.push(h);
      } else {
        waitingHandles.push(h);
      }
    }
  }

  return {
    visibleMessages,
    latestMessage,
    elapsedLabel,
    edges: Array.from(edgeMap.values()),
    allBroadcastCount,
    noMentionSpeakers,
    workingHandles,
    waitingHandles,
    doneHandles,
    workerTotal: workerHandles.length,
    workerDone: doneHandles.length,
  };
}
