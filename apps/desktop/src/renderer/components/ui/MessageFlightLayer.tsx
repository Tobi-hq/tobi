/**
 * Root portal overlay rendering GPU-composited FLIP message flights from
 * `Composer` to `PromptBubble`.
 *
 * Mounted outside `#tobi-app-stage` so flying messages glide cleanly over
 * scrolling panes and across `NewConversationView` -> `ThreadView` mounts.
 */
import { memo, useLayoutEffect, useRef, useSyncExternalStore } from 'react';
import {
  completeMessageFlight,
  getFlightsSnapshot,
  subscribeFlights,
  type MessageFlight,
} from './messageFlight';
import { cx } from './primitives';

const EASING_FLIGHT = 'cubic-bezier(0.22, 1, 0.36, 1)';

const FlyingMessageGhost = memo(function FlyingMessageGhost({
  flight,
}: {
  flight: MessageFlight;
}) {
  const elRef = useRef<HTMLDivElement>(null);
  const animRef = useRef<Animation | null>(null);
  const landedCalledRef = useRef(false);

  useLayoutEffect(() => {
    const el = elRef.current;
    if (!el) return undefined;

    if (flight.phase === 'takeoff') {
      animRef.current?.cancel();
      const maxWidth = Math.min(Math.max(flight.fromRect.width, 140), 560);
      el.style.left = `${flight.fromRect.left}px`;
      el.style.top = `${flight.fromRect.top}px`;
      el.style.width = 'auto';
      el.style.maxWidth = `${maxWidth}px`;
      el.style.transformOrigin = 'left top';

      const anim = el.animate(
        [
          {
            transform: 'translate3d(0, 0, 0) scale(1)',
            opacity: 0.96,
            backgroundColor: 'transparent',
            borderColor: 'transparent',
          },
          {
            transform: 'translate3d(0, -26px, 0) scale(1.01)',
            opacity: 1,
            backgroundColor: 'var(--surface-container)',
            borderColor: 'var(--hairline)',
          },
        ],
        {
          duration: 240,
          easing: EASING_FLIGHT,
          fill: 'forwards',
        },
      );
      animRef.current = anim;

      return () => {
        anim.cancel();
      };
    }

    if (flight.phase === 'landing' && flight.targetRect) {
      const currentRect = el.getBoundingClientRect();
      animRef.current?.cancel();

      const target = flight.targetRect;
      el.style.left = `${target.left}px`;
      el.style.top = `${target.top}px`;
      el.style.width = `${target.width}px`;
      el.style.maxWidth = `${target.width}px`;
      el.style.transformOrigin = 'left top';

      const dx = currentRect.left - target.left;
      const dy = currentRect.top - target.top;
      const rawSx = currentRect.width > 0 ? currentRect.width / Math.max(target.width, 1) : 1;
      const sx = Math.min(Math.max(rawSx, 0.78), 1.2);
      const dist = Math.hypot(dx, dy);
      const duration = Math.round(Math.min(380, Math.max(250, 220 + dist * 0.28)));
      const midX = dx * 0.42;
      const midY = dy * 0.42 - Math.min(18, Math.max(6, dist * 0.04));
      const midScale = sx + (1.015 - sx) * 0.55;

      const anim = el.animate(
        [
          {
            transform: `translate3d(${dx}px, ${dy}px, 0) scale(${sx})`,
            opacity: 1,
            boxShadow: '0 8px 24px -6px rgba(0, 0, 0, 0.14)',
          },
          {
            offset: 0.45,
            transform: `translate3d(${midX}px, ${midY}px, 0) scale(${midScale})`,
            opacity: 1,
            boxShadow: '0 12px 28px -8px rgba(0, 0, 0, 0.18)',
          },
          {
            transform: 'translate3d(0, 0, 0) scale(1)',
            opacity: 1,
            boxShadow: 'none',
          },
        ],
        {
          duration,
          easing: EASING_FLIGHT,
          fill: 'forwards',
        },
      );
      animRef.current = anim;

      let fadeAnim: Animation | null = null;
      const revealDelay = Math.max(0, duration - 75);
      const revealTimer = setTimeout(() => {
        if (!landedCalledRef.current) {
          landedCalledRef.current = true;
          flight.onLanded?.();
        }
        fadeAnim = el.animate(
          [{ opacity: 1 }, { opacity: 0 }],
          {
            duration: 95,
            easing: 'ease-out',
            fill: 'forwards',
          },
        );
        fadeAnim.onfinish = () => {
          completeMessageFlight(flight.id);
        };
      }, revealDelay);

      return () => {
        clearTimeout(revealTimer);
        anim.cancel();
        fadeAnim?.cancel();
      };
    }

    if (flight.phase === 'cancelling') {
      const currentRect = el.getBoundingClientRect();
      animRef.current?.cancel();
      el.style.left = `${currentRect.left}px`;
      el.style.top = `${currentRect.top}px`;
      if (currentRect.width > 0) {
        el.style.width = `${currentRect.width}px`;
        el.style.maxWidth = `${currentRect.width}px`;
      }
      const anim = el.animate(
        [
          { transform: 'translate3d(0, 0, 0)', opacity: 0.9 },
          { transform: 'translate3d(0, -10px, 0)', opacity: 0 },
        ],
        {
          duration: 150,
          easing: 'ease-out',
          fill: 'forwards',
        },
      );
      animRef.current = anim;
      return () => {
        anim.cancel();
      };
    }

    return undefined;
  }, [flight]);

  const isTakeoff = flight.phase === 'takeoff';

  return (
    <div
      ref={elRef}
      style={{ position: 'fixed', willChange: 'transform, opacity' }}
      className={cx(
        'pointer-events-none select-none overflow-hidden rounded-xl border',
        isTakeoff
          ? 'border-transparent bg-transparent px-3 py-2 font-body text-body-md text-on-surface leading-relaxed'
          : 'border-hairline/70 bg-surface-container px-4 py-3 font-body text-body-lg text-on-surface leading-relaxed',
      )}
    >
      <p className="line-clamp-5 whitespace-pre-wrap [overflow-wrap:anywhere]">{flight.text}</p>
    </div>
  );
});

/** Renders active composer-to-bubble message flight overlays in a fixed root layer. */
export function MessageFlightLayer() {
  const flights = useSyncExternalStore(
    subscribeFlights,
    getFlightsSnapshot,
    getFlightsSnapshot,
  );
  if (flights.length === 0) return null;

  return (
    <div
      aria-hidden="true"
      className="pointer-events-none fixed inset-0 z-[9990] overflow-hidden"
    >
      {flights.map((flight) => (
        <FlyingMessageGhost key={flight.id} flight={flight} />
      ))}
    </div>
  );
}
