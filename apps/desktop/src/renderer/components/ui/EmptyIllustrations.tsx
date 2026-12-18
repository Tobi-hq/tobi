/**
 * EmptyIllustrations — self-contained inline SVG wireframes (reading CSS design
 * tokens for automatic light/dark mode) and human-friendly error mapping for
 * `EmptyState`.
 */

/** Miniature wireframe for empty Plugins / Extensions screens (120x90). */
export function PluginsWireframe() {
  return (
    <svg
      viewBox="0 0 120 90"
      width="120"
      height="90"
      fill="none"
      aria-hidden="true"
      className="shrink-0"
    >
      <defs>
        <filter id="tobi-ew-plug-sh" x="-10%" y="-10%" width="120%" height="130%">
          <feGaussianBlur in="SourceAlpha" stdDeviation="1.5" />
          <feOffset dx="0" dy="2" />
          <feComponentTransfer>
            <feFuncA type="linear" slope="0.06" />
          </feComponentTransfer>
          <feMerge>
            <feMergeNode />
            <feMergeNode in="SourceGraphic" />
          </feMerge>
        </filter>
      </defs>
      <g filter="url(#tobi-ew-plug-sh)">
        <rect
          x="16"
          y="16"
          width="88"
          height="26"
          rx="10"
          fill="var(--surface-container-lowest)"
          stroke="var(--hairline)"
          strokeWidth="1"
        />
        <rect x="24" y="23" width="12" height="12" rx="4" fill="var(--on-surface-variant)" fillOpacity="0.16" />
        <rect x="42" y="24" width="32" height="5" rx="2.5" fill="var(--on-surface-variant)" fillOpacity="0.48" />
        <rect x="42" y="32" width="46" height="4" rx="2" fill="var(--on-surface-variant)" fillOpacity="0.24" />
      </g>
      <g filter="url(#tobi-ew-plug-sh)">
        <rect
          x="16"
          y="48"
          width="88"
          height="26"
          rx="10"
          fill="var(--surface-container-lowest)"
          stroke="var(--hairline)"
          strokeWidth="1"
        />
        <rect x="24" y="55" width="12" height="12" rx="4" fill="var(--on-surface-variant)" fillOpacity="0.14" />
        <rect x="42" y="56" width="26" height="5" rx="2.5" fill="var(--on-surface-variant)" fillOpacity="0.42" />
        <rect x="42" y="64" width="38" height="4" rx="2" fill="var(--on-surface-variant)" fillOpacity="0.22" />
        <circle cx="92" cy="61" r="7" fill="#7a869d" />
        <path d="M92 58v6M89 61h6" stroke="#ffffff" strokeWidth="1.5" strokeLinecap="round" />
      </g>
    </svg>
  );
}

/** Miniature wireframe for empty Automations / Schedule screens (120x90). */
export function AutomationsWireframe() {
  return (
    <svg
      viewBox="0 0 120 90"
      width="120"
      height="90"
      fill="none"
      aria-hidden="true"
      className="shrink-0"
    >
      <defs>
        <filter id="tobi-ew-auto-sh" x="-10%" y="-10%" width="120%" height="130%">
          <feGaussianBlur in="SourceAlpha" stdDeviation="1.5" />
          <feOffset dx="0" dy="2" />
          <feComponentTransfer>
            <feFuncA type="linear" slope="0.06" />
          </feComponentTransfer>
          <feMerge>
            <feMergeNode />
            <feMergeNode in="SourceGraphic" />
          </feMerge>
        </filter>
      </defs>
      <g filter="url(#tobi-ew-auto-sh)">
        <rect
          x="16"
          y="18"
          width="88"
          height="54"
          rx="10"
          fill="var(--surface-container-lowest)"
          stroke="var(--hairline)"
          strokeWidth="1"
        />
        <circle cx="30" cy="34" r="5" stroke="var(--on-surface-variant)" strokeOpacity="0.45" strokeWidth="1.5" />
        <path d="M30 31.5v2.5l1.8 1.2" stroke="var(--on-surface-variant)" strokeOpacity="0.45" strokeWidth="1.5" strokeLinecap="round" />
        <rect x="42" y="30" width="38" height="5" rx="2.5" fill="var(--on-surface-variant)" fillOpacity="0.48" />
        <rect x="42" y="38" width="28" height="4" rx="2" fill="var(--on-surface-variant)" fillOpacity="0.24" />
        <line x1="24" y1="49" x2="96" y2="49" stroke="var(--hairline)" strokeWidth="1" />
        <rect x="24" y="56" width="52" height="4" rx="2" fill="var(--on-surface-variant)" fillOpacity="0.22" />
        <circle cx="92" cy="58" r="7" fill="#7a869d" />
        <path d="M92 55v6M89 58h6" stroke="#ffffff" strokeWidth="1.5" strokeLinecap="round" />
      </g>
    </svg>
  );
}

/** Compact wireframe for No Results search/filter states (80x60, no accent). */
export function SearchNoResultsWireframe() {
  return (
    <svg
      viewBox="0 0 80 60"
      width="80"
      height="60"
      fill="none"
      aria-hidden="true"
      className="shrink-0"
    >
      <rect
        x="14"
        y="14"
        width="52"
        height="32"
        rx="8"
        fill="var(--surface-container-lowest)"
        stroke="var(--hairline)"
        strokeWidth="1"
      />
      <circle cx="30" cy="30" r="6" stroke="var(--on-surface-variant)" strokeOpacity="0.45" strokeWidth="1.5" />
      <path d="M34.5 34.5l3.5 3.5" stroke="var(--on-surface-variant)" strokeOpacity="0.45" strokeWidth="1.5" strokeLinecap="round" />
      <rect x="42" y="25" width="16" height="4" rx="2" fill="var(--on-surface-variant)" fillOpacity="0.34" />
      <rect x="42" y="32" width="12" height="3.5" rx="1.75" fill="var(--on-surface-variant)" fillOpacity="0.18" />
    </svg>
  );
}

/** Map raw technical/network error messages into calm, human-readable copy. */
export function friendlyErrorMessage(
  rawError: string,
  labels: {
    loadFailedTitle: string;
    connectionLostDesc: string;
    timeoutDesc: string;
    genericDesc: string;
  },
): { title: string; description: string; details: string } {
  const low = (rawError || '').toLowerCase();
  if (
    low.includes('econnreset') ||
    low.includes('econnrefused') ||
    low.includes('failed to fetch') ||
    low.includes('network') ||
    low.includes('offline')
  ) {
    return {
      title: labels.loadFailedTitle,
      description: labels.connectionLostDesc,
      details: rawError,
    };
  }
  if (low.includes('timeout') || low.includes('timed out') || low.includes('aborted')) {
    return {
      title: labels.loadFailedTitle,
      description: labels.timeoutDesc,
      details: rawError,
    };
  }
  return {
    title: labels.loadFailedTitle,
    description: labels.genericDesc,
    details: rawError,
  };
}
