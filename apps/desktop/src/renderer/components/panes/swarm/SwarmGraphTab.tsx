/**
 * SwarmGraphTab — timeline replay scrubber + dual SVG visualization modes:
 * 1) Hive Cluster view (flat-top Working / Done / Coordinator hexagons with pixel kites)
 * 2) Radial Mention Graph view (curved directional `@mention` edges + pixel kites)
 */
import { memo, useEffect, useMemo, useState } from 'react';
import type { SwarmMessageRecord } from '../../../../rpc/protocol';
import { useI18n } from '../../../i18n';
import { EmptyState, Icon, ScrollArea, cx } from '../../ui';
import { PixelKiteSprite } from './SwarmAvatar';
import {
  computeSwarmGraphSnapshot,
  normalizePreviewText,
  type SwarmGraphMode,
  type SwarmMemberNode,
} from './swarmModel';

interface Props {
  members: SwarmMemberNode[];
  messages: SwarmMessageRecord[];
  onOpenThread: (threadId: string) => void;
  onJumpToSeq: (seq: number) => void;
}

const SPEEDS = [0.5, 1, 2, 4] as const;
const FLAT_HEX_APOTHEM = 0.8660254;

/** Flat-top hexagon vertices so top & bottom edges align cleanly with labels & lines. */
function hexPoints(cx: number, cy: number, r: number): string {
  const pts: string[] = [];
  for (let i = 0; i < 6; i += 1) {
    const angle = (Math.PI / 180) * (60 * i);
    pts.push(`${(cx + r * Math.cos(angle)).toFixed(1)},${(cy + r * Math.sin(angle)).toFixed(1)}`);
  }
  return pts.join(' ');
}

function clampLabel(text: string, maxLen = 11): string {
  return text.length <= maxLen ? text : `${text.slice(0, maxLen - 1)}…`;
}

function edgeEndpointOnPill(
  x1: number,
  y1: number,
  x2: number,
  y2: number,
  halfW: number,
  halfH: number,
): { x: number; y: number } {
  const dx = x1 - x2;
  const dy = y1 - y2;
  if (dx === 0 && dy === 0) return { x: x2, y: y2 };
  const scaleX = dx !== 0 ? halfW / Math.abs(dx) : Infinity;
  const scaleY = dy !== 0 ? halfH / Math.abs(dy) : Infinity;
  const t = Math.min(scaleX, scaleY);
  return {
    x: x2 + dx * t,
    y: y2 + dy * t,
  };
}

/** Interactive Swarm timeline scrubber with Hive Cluster & Mention Graph SVGs. */
export const SwarmGraphTab = memo(function SwarmGraphTab({
  members,
  messages,
  onOpenThread,
  onJumpToSeq,
}: Props) {
  const { t } = useI18n();
  const [mode, setMode] = useState<SwarmGraphMode>('hive');
  const [isLive, setIsLive] = useState(true);
  const [scrubIdx, setScrubIdx] = useState(() => Math.max(1, messages.length));
  const [playing, setPlaying] = useState(false);
  const [speed, setSpeed] = useState<(typeof SPEEDS)[number]>(1);
  const [hideInactive, setHideInactive] = useState(false);
  const [expandAll, setExpandAll] = useState(false);

  const totalMsgs = messages.length;
  const effectiveIdx = isLive ? totalMsgs : Math.min(Math.max(1, scrubIdx), Math.max(1, totalMsgs));
  const upToSeq = totalMsgs > 0 ? (messages[effectiveIdx - 1]?.seq ?? 0) : 0;

  useEffect(() => {
    if (isLive && totalMsgs > 0) {
      setScrubIdx(totalMsgs);
    }
  }, [isLive, totalMsgs]);

  useEffect(() => {
    if (!playing || totalMsgs === 0) return undefined;
    const intervalMs = Math.max(180, Math.round(700 / speed));
    const timer = window.setInterval(() => {
      setScrubIdx((cur) => {
        const next = cur + 1;
        if (next >= totalMsgs) {
          setPlaying(false);
          setIsLive(true);
          return totalMsgs;
        }
        return next;
      });
    }, intervalMs);
    return () => window.clearInterval(timer);
  }, [playing, speed, totalMsgs]);

  const memberByHandle = useMemo(() => {
    const map = new Map<string, SwarmMemberNode>();
    for (const m of members) map.set(m.handle, m);
    return map;
  }, [members]);

  const snap = useMemo(
    () => computeSwarmGraphSnapshot(members, messages, upToSeq, isLive, expandAll),
    [expandAll, isLive, members, messages, upToSeq],
  );

  const handleStep = (delta: number) => {
    if (totalMsgs === 0) return;
    setPlaying(false);
    const next = Math.min(totalMsgs, Math.max(1, effectiveIdx + delta));
    setScrubIdx(next);
    setIsLive(next >= totalMsgs);
  };

  const togglePlay = () => {
    if (totalMsgs === 0) return;
    if (!playing && effectiveIdx >= totalMsgs) {
      setIsLive(false);
      setScrubIdx(1);
    } else if (!playing) {
      setIsLive(false);
    }
    setPlaying((v) => !v);
  };

  const snapToLive = () => {
    setPlaying(false);
    setIsLive(true);
    setScrubIdx(Math.max(1, totalMsgs));
  };

  const activeWorkers = useMemo(
    () => [...snap.workingHandles, ...snap.waitingHandles],
    [snap.waitingHandles, snap.workingHandles],
  );

  const mentionLayout = useMemo(() => {
    const cx = 220;
    const cy = 208;
    const activeSet = new Set([...snap.workingHandles, ...snap.waitingHandles, 'coordinator']);
    let visible = members.filter((m) => {
      if (!hideInactive) return true;
      if (m.isCoordinator) return true;
      if (activeSet.has(m.handle)) return true;
      if (snap.latestMessage?.sender === m.handle) return true;
      return snap.edges.some((e) => e.from === m.handle || e.to === m.handle);
    });
    if (visible.length === 0) visible = members;

    const coord = visible.find((m) => m.isCoordinator) ?? visible[0];
    const others = visible.filter((m) => m !== coord);
    const pos = new Map<string, { x: number; y: number; node: SwarmMemberNode }>();
    if (coord) {
      pos.set(coord.handle, { x: cx, y: 42, node: coord });
    }
    const n = others.length;
    for (let i = 0; i < n; i += 1) {
      const m = others[i];
      if (n === 1) {
        pos.set(m.handle, { x: cx, y: 264, node: m });
      } else {
        const angle = -Math.PI / 2 + ((i + 1) / (n + 1)) * Math.PI * 2;
        const rx = Math.min(156, 118 + n * 5);
        const ry = 122;
        pos.set(m.handle, {
          x: cx + rx * Math.sin(angle),
          y: cy - ry * Math.cos(angle) * 0.85,
          node: m,
        });
      }
    }
    return { pos, activeSet };
  }, [hideInactive, members, snap.edges, snap.latestMessage?.sender, snap.waitingHandles, snap.workingHandles]);

  if (totalMsgs === 0 && members.length <= 1) {
    return (
      <div className="flex min-h-0 flex-1 items-center justify-center p-4">
        <EmptyState
          icon="hub"
          title={t('swarm.tabGraph')}
          description={t('swarm.graphEmpty')}
        />
      </div>
    );
  }

  const hasActiveHex = activeWorkers.length > 0;
  const hasDoneHex = snap.doneHandles.length > 0;
  const activeHexPos =
    hasActiveHex && hasDoneHex ? { x: 116, y: 92, r: 74 } : { x: 210, y: 94, r: 84 };
  const doneHexPos =
    hasActiveHex && hasDoneHex ? { x: 304, y: 92, r: 74 } : { x: 210, y: 94, r: 84 };
  const coordHexPos = { x: 210, y: 256, r: 74 };
  const latestSender = snap.latestMessage?.sender ?? '';
  const latestIsCoord = latestSender === 'coordinator';
  const coordinatorNode = memberByHandle.get('coordinator');

  const renderHexWorkers = (
    handles: string[],
    hex: { x: number; y: number; r: number },
    mutedWorkers: boolean,
  ) => {
    const shown = handles.slice(0, 5);
    const twoRows = shown.length > 3;
    const spacing = hasActiveHex && hasDoneHex ? 36 : 44;
    return (
      <>
        {shown.map((h, idx) => {
          const isTopRow = !twoRows || idx < 3;
          const col = isTopRow ? idx : idx - 3;
          const countInRow = isTopRow ? Math.min(3, shown.length) : Math.min(2, shown.length - 3);
          const bx = hex.x + (col - (countInRow - 1) / 2) * spacing;
          const by = twoRows ? (isTopRow ? hex.y - 6 : hex.y + 30) : hex.y + 6;
          const node = memberByHandle.get(h);
          return (
            <g
              key={h}
              onClick={() => node && onOpenThread(node.threadId)}
              className="cursor-pointer"
            >
              <title>{`@${h}`}</title>
              <PixelKiteSprite handle={h} muted={mutedWorkers} size={22} x={bx - 11} y={by - 12} />
              <text
                x={bx}
                y={by + 20}
                textAnchor="middle"
                className="fill-on-surface-variant text-[9px] font-medium"
              >
                {clampLabel(h, 8)}
              </text>
            </g>
          );
        })}
        {handles.length > 5 && (
          <text
            x={hex.x + 54}
            y={hex.y + 32}
            className="fill-on-surface-variant text-[10px] font-semibold"
          >
            +{handles.length - 5}
          </text>
        )}
      </>
    );
  };

  return (
    <div className="flex min-h-0 flex-1 flex-col">
      {/* Timeline Scrubber Bar */}
      <div className="flex flex-col gap-rel-related border-b border-hairline px-inset-md py-inset-sm">
        <div className="flex items-center gap-rel-tight">
          <button
            type="button"
            onClick={() => handleStep(-totalMsgs)}
            disabled={totalMsgs === 0 || effectiveIdx <= 1}
            className="inline-flex h-7 w-7 items-center justify-center rounded-md text-on-surface-variant hover:bg-surface-container disabled:opacity-35"
            aria-label="First message"
          >
            <Icon name="skip_previous" size={16} />
          </button>
          <button
            type="button"
            onClick={() => handleStep(-1)}
            disabled={totalMsgs === 0 || effectiveIdx <= 1}
            className="inline-flex h-7 w-7 items-center justify-center rounded-md text-on-surface-variant hover:bg-surface-container disabled:opacity-35"
            aria-label="Previous message"
          >
            <Icon name="chevron_left" size={16} />
          </button>
          <button
            type="button"
            onClick={togglePlay}
            disabled={totalMsgs === 0}
            className="inline-flex h-7 w-7 items-center justify-center rounded-lg border border-hairline bg-surface-container-low text-on-surface hover:bg-surface-container disabled:opacity-35"
            aria-label={playing ? 'Pause replay' : 'Play replay'}
          >
            <Icon name={playing ? 'pause' : 'play_arrow'} size={16} />
          </button>
          <button
            type="button"
            onClick={() => handleStep(1)}
            disabled={totalMsgs === 0 || effectiveIdx >= totalMsgs}
            className="inline-flex h-7 w-7 items-center justify-center rounded-md text-on-surface-variant hover:bg-surface-container disabled:opacity-35"
            aria-label="Next message"
          >
            <Icon name="chevron_right" size={16} />
          </button>

          <input
            type="range"
            min={1}
            max={Math.max(1, totalMsgs)}
            value={effectiveIdx}
            disabled={totalMsgs === 0}
            onChange={(e) => {
              const val = Number(e.target.value);
              setPlaying(false);
              setScrubIdx(val);
              setIsLive(val >= totalMsgs);
            }}
            className="mx-1 h-1.5 min-w-0 flex-1 cursor-pointer accent-primary"
          />

          <button
            type="button"
            onClick={snapToLive}
            className={cx(
              'inline-flex shrink-0 items-center gap-rel-tight rounded-full px-inset-xs py-0 leading-5 font-label text-label-sm transition-colors',
              isLive
                ? 'bg-diff-add-bg text-diff-add'
                : 'border border-hairline bg-surface-container-lowest text-on-surface-variant hover:text-on-surface',
            )}
          >
            <span
              className={cx(
                'h-1.5 w-1.5 rounded-full',
                isLive ? 'bg-diff-add' : 'bg-on-surface-variant',
              )}
            />
            <span>{t('swarm.jumpToLive')}</span>
          </button>
        </div>

        {/* Mode & Filter Controls */}
        <div className="flex flex-wrap items-center justify-between gap-2">
          <span className="font-code text-code-sm text-on-surface-variant tabular-nums">
            {t('swarm.graphMessagesElapsed', {
              count: snap.visibleMessages.length,
              elapsed: snap.elapsedLabel,
            })}
          </span>

          <div className="flex flex-wrap items-center gap-rel-related">
            <div className="flex items-center rounded-lg border border-hairline bg-surface-container-low p-inset-micro">
              {(['hive', 'mentions'] as const).map((m) => (
                <button
                  key={m}
                  type="button"
                  onClick={() => setMode(m)}
                  className={cx(
                    'rounded-md px-inset-xs py-0 leading-5 font-label text-label-sm transition-colors',
                    mode === m
                      ? 'bg-surface-container-lowest text-on-surface shadow-xs'
                      : 'text-on-surface-variant hover:text-on-surface',
                  )}
                >
                  {m === 'hive' ? t('swarm.graphHive') : t('swarm.graphMentions')}
                </button>
              ))}
            </div>

            <select
              value={speed}
              onChange={(e) => setSpeed(Number(e.target.value) as (typeof SPEEDS)[number])}
              className="rounded-md border border-hairline bg-surface-container-lowest px-inset-xs py-0 h-6 font-code text-code-sm text-on-surface-variant focus:border-primary focus:outline-none"
              aria-label="Playback speed"
            >
              {SPEEDS.map((sp) => (
                <option key={sp} value={sp}>
                  {sp}x
                </option>
              ))}
            </select>

            {mode === 'mentions' && (
              <>
                <button
                  type="button"
                  onClick={() => setHideInactive((v) => !v)}
                  className={cx(
                    'rounded-full border px-inset-xs py-0 leading-5 font-label text-label-sm transition-colors',
                    hideInactive
                      ? 'border-primary bg-surface-container text-primary'
                      : 'border-hairline bg-surface-container-lowest text-on-surface-variant hover:text-on-surface',
                  )}
                >
                  {t('swarm.graphHideInactive')}
                </button>
                <button
                  type="button"
                  onClick={() => setExpandAll((v) => !v)}
                  className={cx(
                    'rounded-full border px-inset-xs py-0 leading-5 font-label text-label-sm transition-colors',
                    expandAll
                      ? 'border-primary bg-surface-container text-primary'
                      : 'border-hairline bg-surface-container-lowest text-on-surface-variant hover:text-on-surface',
                  )}
                >
                  {t('swarm.graphExpandAll')}
                </button>
              </>
            )}
          </div>
        </div>
      </div>

      {/* SVG Canvas */}
      <ScrollArea
        axis="y"
        noEndClearance
        className="flex min-h-0 flex-1 flex-col"
        viewportClassName="flex min-h-0 flex-1 flex-col justify-between px-inset-md py-inset-sm"
      >
        {mode === 'hive' ? (
          <svg viewBox="0 0 420 338" className="mx-auto w-full max-w-[440px] select-none">
            {hasActiveHex && (
              <line
                x1={coordHexPos.x}
                y1={coordHexPos.y - coordHexPos.r * FLAT_HEX_APOTHEM}
                x2={activeHexPos.x}
                y2={activeHexPos.y + activeHexPos.r * FLAT_HEX_APOTHEM}
                stroke={latestSender ? '#3b82f6' : 'var(--hairline)'}
                strokeWidth={latestSender ? 1.8 : 1.2}
                strokeDasharray={snap.waitingHandles.length > 0 ? '4 3' : undefined}
              />
            )}
            {hasDoneHex && (
              <line
                x1={coordHexPos.x}
                y1={coordHexPos.y - coordHexPos.r * FLAT_HEX_APOTHEM}
                x2={doneHexPos.x}
                y2={doneHexPos.y + doneHexPos.r * FLAT_HEX_APOTHEM}
                stroke={latestIsCoord || !hasActiveHex ? '#16a34a' : 'var(--hairline)'}
                strokeWidth={1.6}
              />
            )}

            {hasActiveHex && (
              <g>
                <polygon
                  points={hexPoints(activeHexPos.x, activeHexPos.y, activeHexPos.r)}
                  fill="var(--surface-container-low)"
                  stroke="#3b82f6"
                  strokeWidth="1.75"
                />
                <text
                  x={activeHexPos.x}
                  y={activeHexPos.y - activeHexPos.r * FLAT_HEX_APOTHEM + 19}
                  textAnchor="middle"
                  className="fill-on-surface text-[11px] font-semibold"
                >
                  {t('swarm.workingStatus')}
                </text>
                <text
                  x={activeHexPos.x}
                  y={activeHexPos.y - activeHexPos.r * FLAT_HEX_APOTHEM + 32}
                  textAnchor="middle"
                  className="fill-on-surface-variant text-[10px] tabular-nums"
                >
                  {activeWorkers.length}
                </text>
                {renderHexWorkers(activeWorkers, activeHexPos, false)}
              </g>
            )}

            {hasDoneHex && (
              <g>
                <polygon
                  points={hexPoints(doneHexPos.x, doneHexPos.y, doneHexPos.r)}
                  fill="var(--diff-add-bg)"
                  fillOpacity="0.45"
                  stroke="#16a34a"
                  strokeWidth="1.75"
                />
                <text
                  x={doneHexPos.x}
                  y={doneHexPos.y - doneHexPos.r * FLAT_HEX_APOTHEM + 19}
                  textAnchor="middle"
                  className="fill-on-surface text-[11px] font-semibold"
                >
                  {t('swarm.doneStatus')}
                </text>
                <text
                  x={doneHexPos.x}
                  y={doneHexPos.y - doneHexPos.r * FLAT_HEX_APOTHEM + 32}
                  textAnchor="middle"
                  className="fill-on-surface-variant text-[10px] tabular-nums"
                >
                  {snap.doneHandles.length}
                </text>
                {renderHexWorkers(snap.doneHandles, doneHexPos, false)}
              </g>
            )}

            {/* Coordinator Hex */}
            <g
              onClick={() => coordinatorNode && onOpenThread(coordinatorNode.threadId)}
              className="cursor-pointer"
            >
              <polygon
                points={hexPoints(coordHexPos.x, coordHexPos.y, coordHexPos.r)}
                fill="var(--diff-add-bg)"
                fillOpacity="0.35"
                stroke="#16a34a"
                strokeWidth="1.75"
              />
              <rect
                x={coordHexPos.x - 18}
                y={coordHexPos.y - 36}
                width="36"
                height="36"
                rx="9"
                fill="#1c1917"
                stroke="#d97706"
                strokeWidth="1.4"
              />
              <PixelKiteSprite
                handle="coordinator"
                isCoordinator
                size={28}
                x={coordHexPos.x - 14}
                y={coordHexPos.y - 32}
              />
              <text
                x={coordHexPos.x}
                y={coordHexPos.y + 18}
                textAnchor="middle"
                className="fill-on-surface text-[11px] font-semibold"
              >
                {t('swarm.coordinatorLabel')}
              </text>
              <text
                x={coordHexPos.x}
                y={coordHexPos.y + 34}
                textAnchor="middle"
                className="fill-on-surface-variant text-[10px] tabular-nums"
              >
                {snap.workerDone}/{snap.workerTotal} {t('swarm.doneStatus')}
              </text>
            </g>
          </svg>
        ) : (
          <svg viewBox="0 0 440 360" className="mx-auto w-full max-w-[460px] select-none">
            <defs>
              <marker id="swarm-arrow-default" markerWidth="7" markerHeight="7" refX="6" refY="3.5" orient="auto">
                <polygon points="0 0.8, 6.5 3.5, 0 6.2" fill="#9ca3af" />
              </marker>
              <marker id="swarm-arrow-active" markerWidth="7" markerHeight="7" refX="6" refY="3.5" orient="auto">
                <polygon points="0 0.8, 6.5 3.5, 0 6.2" fill="#3b82f6" />
              </marker>
              <marker id="swarm-arrow-all" markerWidth="7" markerHeight="7" refX="6" refY="3.5" orient="auto">
                <polygon points="0 0.8, 6.5 3.5, 0 6.2" fill="#a855f7" />
              </marker>
            </defs>

            {/* Directed Curved Edges */}
            {snap.edges.map((edge) => {
              const p1 = mentionLayout.pos.get(edge.from);
              const p2 = mentionLayout.pos.get(edge.to);
              if (!p1 || !p2) return null;
              const mx = (p1.x + p2.x) / 2;
              const my = (p1.y + p2.y) / 2;
              const dx = p2.x - p1.x;
              const dy = p2.y - p1.y;
              const len = Math.max(1, Math.hypot(dx, dy));
              const curveOffset = 18;
              const ctrlX = mx - (dy / len) * curveOffset;
              const ctrlY = my + (dx / len) * curveOffset;
              const startPt = edgeEndpointOnPill(ctrlX, ctrlY, p1.x, p1.y, 58, 16);
              const endPt = edgeEndpointOnPill(ctrlX, ctrlY, p2.x, p2.y, 60, 17);
              const strokeW = Math.min(3.5, 1.1 + edge.count * 0.35);
              const labelX = 0.25 * startPt.x + 0.5 * ctrlX + 0.25 * endPt.x;
              const labelY = 0.25 * startPt.y + 0.5 * ctrlY + 0.25 * endPt.y;
              const marker = edge.isCurrent
                ? 'url(#swarm-arrow-active)'
                : edge.isAll
                  ? 'url(#swarm-arrow-all)'
                  : 'url(#swarm-arrow-default)';

              return (
                <g key={`${edge.from}=>${edge.to}:${edge.isAll ? 'all' : 'direct'}`}>
                  <path
                    d={`M ${startPt.x.toFixed(1)} ${startPt.y.toFixed(1)} Q ${ctrlX.toFixed(1)} ${ctrlY.toFixed(1)} ${endPt.x.toFixed(1)} ${endPt.y.toFixed(1)}`}
                    fill="none"
                    stroke={edge.isCurrent ? '#3b82f6' : edge.isAll ? '#a855f7' : '#9ca3af'}
                    strokeWidth={strokeW}
                    strokeDasharray={edge.isAll ? '4 3' : undefined}
                    markerEnd={marker}
                  />
                  {edge.count > 1 && (
                    <text
                      x={labelX}
                      y={labelY - 3}
                      textAnchor="middle"
                      className="fill-on-surface-variant text-[9.5px] font-medium tabular-nums"
                    >
                      {edge.count}
                    </text>
                  )}
                </g>
              );
            })}

            {/* Pill Nodes with Pixel Kite Sprites */}
            {Array.from(mentionLayout.pos.values()).map(({ x, y, node }) => {
              const active = mentionLayout.activeSet.has(node.handle);
              const noMentions = snap.noMentionSpeakers.has(node.handle);
              const pillW = 116;
              const pillH = 30;
              return (
                <g
                  key={node.handle}
                  onClick={() => onOpenThread(node.threadId)}
                  className="cursor-pointer"
                >
                  <title>{`${node.displayName} (${node.status})`}</title>
                  {noMentions && (
                    <rect
                      x={x - pillW / 2 - 4}
                      y={y - pillH / 2 - 4}
                      width={pillW + 8}
                      height={pillH + 8}
                      rx={19}
                      fill="none"
                      stroke="#9ca3af"
                      strokeWidth="1"
                      strokeDasharray="2 3"
                    />
                  )}
                  <rect
                    x={x - pillW / 2}
                    y={y - pillH / 2}
                    width={pillW}
                    height={pillH}
                    rx={15}
                    fill="var(--surface-container-lowest)"
                    stroke={active ? 'var(--outline-variant)' : 'var(--hairline)'}
                    strokeWidth="1.25"
                    strokeDasharray={active ? undefined : '4 3'}
                  />
                  <PixelKiteSprite
                    handle={node.handle}
                    isCoordinator={node.isCoordinator}
                    muted={!active}
                    size={18}
                    x={x - pillW / 2 + 8}
                    y={y - 9}
                  />
                  {active && (
                    <circle cx={x + pillW / 2 - 10} cy={y} r="3" fill="#16a34a" />
                  )}
                  <text
                    x={x - pillW / 2 + 30}
                    y={y + 3.5}
                    className="fill-on-surface text-[10.5px] font-medium"
                    style={!active ? { textDecoration: 'line-through', opacity: 0.65 } : undefined}
                  >
                    {clampLabel(node.handle, 11)}
                  </text>
                </g>
              );
            })}
          </svg>
        )}

        {/* Scrubbed Message Preview + Legend Footer */}
        <div className="flex flex-col gap-2 pt-2">
          {!isLive && snap.latestMessage && (
            <button
              type="button"
              onClick={() => onJumpToSeq(snap.latestMessage!.seq)}
              className="flex items-center gap-rel-related rounded-lg border border-hairline bg-surface-container-low/60 px-inset-sm py-inset-xs text-left hover:border-primary"
            >
              <span className="shrink-0 font-code text-code-sm text-primary tabular-nums">
                #{snap.latestMessage.seq}
              </span>
              <span className="shrink-0 font-code text-code-sm font-medium text-on-surface">
                @{snap.latestMessage.sender}
              </span>
              <span className="min-w-0 flex-1 truncate font-body text-body-sm text-on-surface-variant">
                {normalizePreviewText(snap.latestMessage.text, 90)}
              </span>
            </button>
          )}

          {mode === 'hive' ? (
            <div className="flex flex-wrap items-center gap-rel-group border-t border-hairline/70 pt-inset-xs font-label text-label-sm text-on-surface-variant">
              <span className="inline-flex items-center gap-rel-tight">
                <span className="h-0.5 w-3.5 bg-[#16a34a]" />
                {t('swarm.legendDone')}
              </span>
              <span className="inline-flex items-center gap-rel-tight">
                <span className="h-0.5 w-3.5 bg-[#3b82f6]" />
                {t('swarm.legendRecentMsg')}
              </span>
              <span className="inline-flex items-center gap-rel-tight">
                <span className="w-3.5 border-t-2 border-dashed border-[#eab308]" />
                {t('swarm.legendWaiting')}
              </span>
            </div>
          ) : (
            <div className="flex flex-wrap items-center gap-rel-sibling border-t border-hairline/70 pt-inset-xs font-label text-label-sm text-on-surface-variant">
              <span>{t('swarm.legendMentionEdge')}</span>
              <span>--&gt; {t('swarm.legendAllEdge')}</span>
              <span>◌ {t('swarm.legendNoMentions')}</span>
              {snap.allBroadcastCount > 0 && (
                <span className="inline-flex items-center gap-rel-tight">
                  <span className="rounded bg-surface-container px-inset-xs py-0 font-code text-code-sm text-on-surface">
                    @all {snap.allBroadcastCount}
                  </span>
                  <span>{t('swarm.allBroadcastHint')}</span>
                </span>
              )}
            </div>
          )}
        </div>
      </ScrollArea>
    </div>
  );
});
