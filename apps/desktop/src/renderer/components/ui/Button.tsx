/**
 * Button & Icon primitives — monochrome Kubai icon wrappers (`Icon`,
 * `ActionSpinIcon`) and interactive button components (`Button`, `IconButton`,
 * `IconTipButton`).
 */
import {
  useEffect,
  useRef,
  type ButtonHTMLAttributes,
  type MouseEvent as ReactMouseEvent,
  type ReactNode,
} from 'react';
import { resolveIconSpec } from './iconRegistry';
import { Tooltip } from './Tooltip';
import { useDelayedFlag } from './useDelayedFlag';
import { cx } from './utils';

// ---------------------------------------------------------------------------
// Types & Constants
// ---------------------------------------------------------------------------

type ButtonVariant = 'primary' | 'secondary' | 'ghost' | 'danger';
type ButtonSize = 'sm' | 'md';

/** Props for the primary `Button` component. */
export interface ButtonProps extends ButtonHTMLAttributes<HTMLButtonElement> {
  variant?: ButtonVariant;
  size?: ButtonSize;
  icon?: string;
  iconAfter?: string;
  /** Shows a delayed (300ms/500ms) spinner without changing label or width. */
  loading?: boolean;
  /** Rotates `icon` from the moment pressed, always finishing on a whole turn. */
  spinIcon?: boolean;
  children?: ReactNode;
}

/** Props for the 32x32 chrome `IconButton` component. */
export interface IconButtonProps extends ButtonHTMLAttributes<HTMLButtonElement> {
  icon: string;
  label: string;
  size?: number;
  active?: boolean;
  tone?: 'default' | 'muted';
  spinning?: boolean;
  tooltipSide?: 'top' | 'bottom';
}

const BUTTON_VARIANT: Record<ButtonVariant, string> = {
  primary: 'tobi-btn-primary bg-primary text-on-primary border border-transparent',
  secondary:
    'tobi-btn-secondary bg-surface-container-lowest text-on-surface border border-hairline',
  ghost:
    'tobi-btn-ghost bg-transparent text-on-surface-variant hover:text-on-surface hover:bg-surface-container border border-transparent',
  danger:
    'tobi-btn-danger bg-transparent text-error border border-hairline hover:bg-error-container/40',
};

const BUTTON_SIZE: Record<ButtonSize, string> = {
  sm: 'h-8 px-inset-sm gap-rel-related',
  md: 'h-9 px-inset-md gap-rel-related',
};

// ---------------------------------------------------------------------------
// Icons
// ---------------------------------------------------------------------------

/** Monochrome linear Kubai icon with subtle hover micro-animations. */
export function Icon({
  name,
  size = 16,
  className,
  spin = false,
  weight = 375,
  animated = true,
  trigger,
}: {
  name: string;
  size?: number;
  className?: string;
  spin?: boolean;
  /** Mapped to Kubai line strokeWidth; 375 matches clean desktop UI chrome (1.75). */
  weight?: number;
  /** Play subtle hover micro-animations inside interactive parents. */
  animated?: boolean;
  /** Override Kubai trigger mode ('auto' | 'hover' | 'parent' | 'none'). */
  trigger?: 'auto' | 'hover' | 'parent' | 'none';
}) {
  const { component: IconComp, variant } = resolveIconSpec(name);
  const strokeWidth = weight >= 500 ? 2.1 : weight <= 300 ? 1.5 : 1.75;
  const effectiveTrigger = trigger ?? (spin || !animated ? 'none' : 'auto');
  return (
    <IconComp
      size={size}
      color="currentColor"
      variant={variant ?? 'outline'}
      strokeWidth={strokeWidth}
      trigger={effectiveTrigger}
      className={cx('shrink-0 inline-block', spin && 'tobi-spinner-ring', className)}
      aria-hidden="true"
    />
  );
}

/**
 * Icon wrapper that starts spinning immediately on press, eases in/out,
 * guarantees at least 1 full turn (640ms), and always lands on a whole turn.
 */
export function ActionSpinIcon({
  name,
  spinning = false,
  size = 16,
  className,
}: {
  name: string;
  spinning?: boolean;
  size?: number;
  className?: string;
}) {
  const wrapRef = useRef<HTMLSpanElement>(null);
  const spinningRef = useRef(spinning);
  spinningRef.current = spinning;
  const activeRunRef = useRef(false);
  const angleRef = useRef(0);
  const rafRef = useRef<number | null>(null);

  useEffect(() => {
    const reduced =
      typeof window !== 'undefined' &&
      window.matchMedia?.('(prefers-reduced-motion: reduce)').matches;
    if (reduced || !spinning || activeRunRef.current) return undefined;
    activeRunRef.current = true;

    const startTime = performance.now();
    const minTurnMs = 640;
    const speedDegPerMs = 0.6;
    let lastTime = startTime;
    let finishing: { fromAngle: number; targetAngle: number; start: number; dur: number } | null =
      null;

    const step = (now: number) => {
      const dt = Math.min(48, Math.max(0, now - lastTime));
      lastTime = now;
      const elapsed = now - startTime;

      if (!finishing) {
        const rampIn = Math.min(1, elapsed / (minTurnMs * 0.18));
        const easedSpeed = speedDegPerMs * (0.25 + 0.75 * rampIn);
        angleRef.current += dt * easedSpeed;

        const minTurnsDone = elapsed >= minTurnMs && angleRef.current >= 360;
        if (!spinningRef.current && minTurnsDone) {
          const cur = angleRef.current;
          const target = Math.ceil((cur + 48) / 360) * 360;
          const remain = target - cur;
          const dur = Math.max(120, Math.min(340, (remain / speedDegPerMs) * 1.35));
          finishing = { fromAngle: cur, targetAngle: target, start: now, dur };
        }
      } else {
        const p = Math.min(1, (now - finishing.start) / finishing.dur);
        const eased = 1 - Math.pow(1 - p, 2.2);
        angleRef.current =
          finishing.fromAngle + (finishing.targetAngle - finishing.fromAngle) * eased;
        if (p >= 1) {
          angleRef.current = 0;
          if (wrapRef.current) wrapRef.current.style.transform = '';
          activeRunRef.current = false;
          rafRef.current = null;
          return;
        }
      }

      if (wrapRef.current) {
        wrapRef.current.style.transform = `rotate(${angleRef.current.toFixed(1)}deg)`;
      }
      rafRef.current = window.requestAnimationFrame(step);
    };

    rafRef.current = window.requestAnimationFrame(step);
    return undefined;
  }, [spinning]);

  useEffect(() => {
    return () => {
      if (rafRef.current !== null) window.cancelAnimationFrame(rafRef.current);
      activeRunRef.current = false;
    };
  }, []);

  return (
    <span
      ref={wrapRef}
      className={cx(
        'inline-flex shrink-0 items-center justify-center will-change-transform',
        spinning && 'motion-reduce:animate-pulse',
        className,
      )}
    >
      <Icon name={name} size={size} animated={false} />
    </span>
  );
}

// ---------------------------------------------------------------------------
// Buttons
// ---------------------------------------------------------------------------

/** Standard interactive button with delayed loading spinner and optional icons. */
export function Button({
  variant = 'secondary',
  size = 'sm',
  icon,
  iconAfter,
  loading = false,
  spinIcon = false,
  className,
  children,
  type = 'button',
  onClick,
  disabled,
  ...rest
}: ButtonProps) {
  const showDelayedSpinner = useDelayedFlag(loading && !spinIcon, 300, 500);

  const handleClick = (e: ReactMouseEvent<HTMLButtonElement>) => {
    if (loading || disabled) {
      e.preventDefault();
      return;
    }
    onClick?.(e);
  };

  const renderLeadingIcon = () => {
    if (spinIcon && icon) {
      return <ActionSpinIcon name={icon} size={16} spinning={loading} />;
    }
    if (icon) {
      return (
        <span className="relative inline-flex h-4 w-4 shrink-0 items-center justify-center">
          <span
            className={cx(
              'inline-flex items-center justify-center transition-[opacity,transform,filter] duration-[180ms] ease-enter',
              showDelayedSpinner ? 'scale-75 opacity-0 blur-[1px]' : 'scale-100 opacity-100',
            )}
          >
            <Icon name={icon} size={16} />
          </span>
          <span
            className={cx(
              'absolute inset-0 inline-flex items-center justify-center transition-[opacity,transform,filter] duration-[180ms] ease-enter',
              showDelayedSpinner
                ? 'scale-100 opacity-100'
                : 'pointer-events-none scale-75 opacity-0 blur-[1px]',
            )}
          >
            <Icon name="progress_activity" size={14} spin />
          </span>
        </span>
      );
    }
    if (showDelayedSpinner) {
      return (
        <span className="tobi-text-morph-in inline-flex shrink-0 items-center justify-center">
          <Icon name="progress_activity" size={14} spin />
        </span>
      );
    }
    return null;
  };

  return (
    <button
      type={type}
      disabled={disabled}
      aria-busy={loading || undefined}
      onClick={handleClick}
      className={cx(
        'inline-flex shrink-0 whitespace-nowrap items-center justify-center rounded-md font-label text-label-md',
        'transition-[background-color,border-color,color,box-shadow,transform] duration-press ease-press',
        'focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary',
        'disabled:opacity-50 disabled:pointer-events-none',
        loading && 'cursor-wait opacity-90',
        BUTTON_VARIANT[variant],
        BUTTON_SIZE[size],
        className,
      )}
      {...rest}
    >
      {renderLeadingIcon()}
      {children}
      {iconAfter && <Icon name={iconAfter} size={14} className="text-on-surface-variant" />}
    </button>
  );
}

/** 32px square chrome button wired to the shared Tooltip Label layer. */
export function IconButton({
  icon,
  label,
  size = 18,
  active = false,
  tone = 'default',
  spinning = false,
  tooltipSide = 'top',
  className,
  type = 'button',
  ...rest
}: IconButtonProps) {
  return (
    <Tooltip label={label} side={tooltipSide}>
      <button
        type={type}
        aria-label={label}
        aria-busy={spinning || undefined}
        className={cx(
          'app-no-drag inline-flex items-center justify-center w-8 h-8 rounded-md',
          'transition-[background-color,color,transform] duration-press ease-press active:scale-[0.94]',
          'disabled:opacity-35 disabled:pointer-events-none',
          'focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary',
          active
            ? 'bg-surface-container text-on-surface'
            : tone === 'muted'
              ? 'text-on-surface-variant hover:text-on-surface hover:bg-surface-container'
              : 'text-on-surface-variant hover:text-on-surface hover:bg-surface-container',
          className,
        )}
        {...rest}
      >
        {spinning ? (
          <ActionSpinIcon name={icon} size={size} spinning={spinning} />
        ) : (
          <Icon name={icon} size={size} />
        )}
      </button>
    </Tooltip>
  );
}

/** Compact 28px icon button with hover tooltip instead of a native `title`. */
export function IconTipButton({
  icon,
  label,
  size = 16,
  active = false,
  tone = 'default',
  side = 'top',
  className,
  ...rest
}: Omit<IconButtonProps, 'size' | 'tone'> & {
  size?: number;
  side?: 'top' | 'bottom';
  tone?: 'default' | 'danger';
}) {
  return (
    <Tooltip label={label} side={side}>
      <button
        type="button"
        aria-label={label}
        className={cx(
          'app-no-drag inline-flex items-center justify-center w-7 h-7 rounded',
          'transition-[background-color,color,transform] duration-press ease-press active:scale-[0.94]',
          'focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary',
          tone === 'danger'
            ? 'text-error hover:bg-error-container/40 hover:text-error'
            : active
              ? 'bg-surface-container text-on-surface'
              : 'text-on-surface-variant hover:text-on-surface hover:bg-surface-container',
          className,
        )}
        {...rest}
      >
        <Icon name={icon} size={size} />
      </button>
    </Tooltip>
  );
}
