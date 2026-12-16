/**
 * Tailwind config — Harness Client Design System.
 *
 * Colour tokens are declared as CSS custom properties in `styles.css` so a
 * single semantic class (`bg-surface-container-low`) resolves correctly in both
 * light and dark themes. Tailwind only references the variables here.
 *
 * @type {import('tailwindcss').Config}
 */
const cssVar = (name) => ({ opacityValue }) => {
  if (opacityValue === undefined) return `var(${name})`;
  const n = Number(opacityValue);
  if (!Number.isFinite(n) || n >= 1) return `var(${name})`;
  return `color-mix(in srgb, var(${name}) ${Math.round(n * 10000) / 100}%, transparent)`;
};

export default {
  future: { hoverOnlyWhenSupported: true },
  content: ['./index.html', './src/renderer/**/*.{ts,tsx}', './src/**/*.{ts,tsx}'],
  darkMode: 'class',
  theme: {
    extend: {
      colors: {
        // Semantic surface + ink ramp (light/dark via CSS vars).
        primary: cssVar('--primary'),
        'on-primary': cssVar('--on-primary'),
        'primary-container': cssVar('--primary-container'),
        'on-primary-container': cssVar('--on-primary-container'),
        secondary: cssVar('--secondary'),
        'on-secondary': cssVar('--on-secondary'),
        'secondary-container': cssVar('--secondary-container'),
        'on-secondary-container': cssVar('--on-secondary-container'),
        tertiary: cssVar('--tertiary'),
        'on-tertiary': cssVar('--on-tertiary'),
        'tertiary-container': cssVar('--tertiary-container'),
        'on-tertiary-container': cssVar('--on-tertiary-container'),
        error: cssVar('--error'),
        'on-error': cssVar('--on-error'),
        'error-container': cssVar('--error-container'),
        'on-error-container': cssVar('--on-error-container'),
        background: cssVar('--background'),
        'on-background': cssVar('--on-background'),
        surface: cssVar('--surface'),
        'surface-dim': cssVar('--surface-dim'),
        'surface-bright': cssVar('--surface-bright'),
        'surface-container-lowest': cssVar('--surface-container-lowest'),
        'surface-container-low': cssVar('--surface-container-low'),
        'surface-container': cssVar('--surface-container'),
        'surface-container-high': cssVar('--surface-container-high'),
        'surface-container-highest': cssVar('--surface-container-highest'),
        'on-surface': cssVar('--on-surface'),
        'surface-variant': cssVar('--surface-variant'),
        'on-surface-variant': cssVar('--on-surface-variant'),
        outline: cssVar('--outline'),
        'outline-variant': cssVar('--outline-variant'),
        'inverse-surface': cssVar('--inverse-surface'),
        'inverse-on-surface': cssVar('--inverse-on-surface'),
        'inverse-primary': cssVar('--inverse-primary'),

        // Diff + status accents.
        'diff-add': cssVar('--diff-add'),
        'diff-add-bg': cssVar('--diff-add-bg'),
        'diff-add-hl': cssVar('--diff-add-hl'),
        'diff-del': cssVar('--diff-del'),
        'diff-del-bg': cssVar('--diff-del-bg'),
        'diff-del-hl': cssVar('--diff-del-hl'),
        'status-running': cssVar('--status-running'),

        // Structural hairline.
        hairline: cssVar('--hairline'),

        // macOS traffic lights (window chrome only).
        'traffic-red': '#FF5F57',
        'traffic-yellow': '#FEBC2E',
        'traffic-green': '#28C840',
      },
      borderRadius: {
        none: '0px',
        sm: 'var(--radius-sm)',
        DEFAULT: 'var(--radius-md)',
        md: 'var(--radius-md)',
        lg: 'var(--radius-lg)',
        xl: 'var(--radius-xl)',
        '2xl': 'var(--radius-2xl)',
        '3xl': 'var(--radius-2xl)',
        full: 'var(--radius-full)',
      },
      spacing: {
        // Primitive 4px scale (CSS-var backed)
        'space-0': 'var(--space-0)',
        'space-1': 'var(--space-1)',
        'space-2': 'var(--space-2)',
        'space-3': 'var(--space-3)',
        'space-4': 'var(--space-4)',
        'space-5': 'var(--space-5)',
        'space-6': 'var(--space-6)',
        'space-8': 'var(--space-8)',
        'space-10': 'var(--space-10)',
        'space-12': 'var(--space-12)',
        'space-16': 'var(--space-16)',

        // Gestalt Proximity (relationship gaps)
        'rel-tight': 'var(--space-rel-tight)',       //  4px
        'rel-related': 'var(--space-rel-related)',   //  8px
        'rel-sibling': 'var(--space-rel-sibling)',   // 12px
        'rel-group': 'var(--space-rel-group)',       // 16px
        'rel-section': 'var(--space-rel-section)',   // 24px
        'rel-region': 'var(--space-rel-region)',     // 32px

        // Gestalt Common Region (container insets)
        'inset-micro': 'var(--space-inset-micro)',   //  4px
        'inset-xs': 'var(--space-inset-xs)',         //  8px
        'inset-sm': 'var(--space-inset-sm)',         // 12px
        'inset-md': 'var(--space-inset-md)',         // 16px
        'inset-lg': 'var(--space-inset-lg)',         // 20px
        'inset-xl': 'var(--space-inset-xl)',         // 24px
        'inset-2xl': 'var(--space-inset-2xl)',       // 32px

        // Gestalt Figure-Ground (floating & chrome)
        'chrome-bar': 'var(--space-chrome-bar)',     // 48px
        'float-gap': 'var(--space-float-gap)',       //  8px
        'float-edge': 'var(--space-float-edge)',     // 16px

        // Legacy gutter aliases — now backed by 4px CSS tokens
        'gutter-2xs': 'var(--space-1)',
        'gutter-xs': 'var(--space-2)',
        'gutter-sm': 'var(--space-3)',
        'gutter-md': 'var(--space-4)',
        'gutter-lg': 'var(--space-6)',
        'gutter-xl': 'var(--space-8)',
        'gutter-2xl': 'var(--space-12)',
        'pane-pad': 'var(--space-inset-lg)',
        section: 'var(--space-rel-region)',
      },
      fontFamily: {
        headline: ['var(--ui-font-family)', '"Inter Variable"', '"Noto Sans SC Variable"', 'system-ui', 'sans-serif'],
        title: ['var(--ui-font-family)', '"Inter Variable"', '"Noto Sans SC Variable"', 'system-ui', 'sans-serif'],
        body: ['var(--ui-font-family)', '"Inter Variable"', '"Noto Sans SC Variable"', 'system-ui', 'sans-serif'],
        label: ['var(--ui-font-family)', '"Inter Variable"', '"Noto Sans SC Variable"', 'system-ui', 'sans-serif'],
        code: ['var(--ui-code-font)', '"JetBrains Mono Variable"', '"Noto Sans SC Variable"', 'ui-monospace', 'monospace'],
      },
      fontSize: {
        'headline-lg': ['calc(var(--ui-font-scale, 1) * 22px)', { lineHeight: 'calc(var(--ui-font-scale, 1) * 30px)', letterSpacing: '-0.02em', fontWeight: '600' }],
        'headline-md': ['calc(var(--ui-font-scale, 1) * 17px)', { lineHeight: 'calc(var(--ui-font-scale, 1) * 24px)', letterSpacing: '-0.015em', fontWeight: '600' }],
        'title-md': ['calc(var(--ui-font-scale, 1) * 15px)', { lineHeight: 'calc(var(--ui-font-scale, 1) * 22px)', letterSpacing: '-0.01em', fontWeight: '500' }],
        'title-sm': ['calc(var(--ui-font-scale, 1) * 13.5px)', { lineHeight: 'calc(var(--ui-font-scale, 1) * 20px)', letterSpacing: '0px', fontWeight: '500' }],
        'body-lg': ['calc(var(--ui-font-scale, 1) * 15px)', { lineHeight: 'calc(var(--ui-font-scale, 1) * 24px)', letterSpacing: '0px', fontWeight: '400' }],
        'body-md': ['calc(var(--ui-font-scale, 1) * 13.5px)', { lineHeight: 'calc(var(--ui-font-scale, 1) * 21px)', letterSpacing: '0px', fontWeight: '400' }],
        'body-sm': ['calc(var(--ui-font-scale, 1) * 12.5px)', { lineHeight: 'calc(var(--ui-font-scale, 1) * 18px)', letterSpacing: '0px', fontWeight: '400' }],
        'label-lg': ['calc(var(--ui-font-scale, 1) * 13.5px)', { lineHeight: 'calc(var(--ui-font-scale, 1) * 20px)', letterSpacing: '0px', fontWeight: '500' }],
        'label-md': ['calc(var(--ui-font-scale, 1) * 13px)', { lineHeight: 'calc(var(--ui-font-scale, 1) * 18px)', letterSpacing: '0px', fontWeight: '500' }],
        'label-sm': ['calc(var(--ui-font-scale, 1) * 11.5px)', { lineHeight: 'calc(var(--ui-font-scale, 1) * 16px)', letterSpacing: '0.01em', fontWeight: '500' }],
        'code-md': ['calc(var(--ui-font-scale, 1) * 13px)', { lineHeight: 'calc(var(--ui-font-scale, 1) * 21px)', letterSpacing: '0px', fontWeight: '400' }],
        'code-sm': ['calc(var(--ui-font-scale, 1) * 12px)', { lineHeight: 'calc(var(--ui-font-scale, 1) * 18px)', letterSpacing: '0px', fontWeight: '400' }],
      },
      transitionDuration: {
        'state-change': '100ms',
        'panel-toggle': '180ms',
        press: '120ms',
        enter: '190ms',
        exit: '140ms',
        move: '200ms',
      },
      transitionTimingFunction: {
        'state-change': 'ease-out',
        'panel-toggle': 'cubic-bezier(0.2, 0, 0, 1)',
        enter: 'var(--ease-enter)',
        'enter-spring': 'var(--ease-enter-spring)',
        exit: 'var(--ease-exit)',
        move: 'var(--ease-move)',
        press: 'var(--ease-press)',
      },
      boxShadow: {
        composer: '0 2px 10px rgba(0, 0, 0, 0.04), 0 1px 2px rgba(0, 0, 0, 0.04)',
        popover: '0 8px 28px rgba(0, 0, 0, 0.12), 0 1px 4px rgba(0, 0, 0, 0.06)',
      },
    },
  },
  plugins: [],
};
