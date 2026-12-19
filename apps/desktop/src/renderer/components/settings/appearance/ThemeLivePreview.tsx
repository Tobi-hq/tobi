/**
 * ThemeLivePreview — renders both crisp Appearance gallery card covers
 * (`compact`) and a scoped, real Tobi Desktop conversation view (`full`,
 * reusing Tobi's real `Markdown`, `KiteMark`, `Icon`, and CSS design tokens)
 * with live wallpaper, glass, color, and typography injection.
 */
import type { CSSProperties } from 'react';
import type { ThemeAppearance } from '../../../../rpc/protocol';
import { useI18n } from '../../../i18n';
import { Markdown } from '../../stream/MarkdownView';
import { Icon, TobiLogoMark } from '../../ui';

export interface ThemePreviewWallpaper {
  url: string;
  kind: 'image' | 'video';
  opacity: number;
  blur: number;
  glass?: boolean;
}

export interface ThemeLivePreviewProps {
  name: string;
  appearance: ThemeAppearance;
  tokens: Record<string, string>;
  wallpaper?: ThemePreviewWallpaper | null;
  compact?: boolean;
}

const DEFAULT_LIGHT: Record<string, string> = {
  '--primary': '#2563eb',
  '--on-primary': '#ffffff',
  '--background': '#ffffff',
  '--surface': '#ffffff',
  '--surface-container-low': '#f7f7f8',
  '--surface-container': '#f1f2f4',
  '--surface-container-high': '#e8eaee',
  '--on-surface': '#18181b',
  '--on-surface-variant': '#6b7280',
  '--hairline': 'rgba(24, 24, 27, 0.08)',
};

const DEFAULT_DARK: Record<string, string> = {
  '--primary': '#60a5fa',
  '--on-primary': '#0b1120',
  '--background': '#111215',
  '--surface': '#16181d',
  '--surface-container-low': '#1d2026',
  '--surface-container': '#252932',
  '--surface-container-high': '#2d323d',
  '--on-surface': '#f3f4f6',
  '--on-surface-variant': '#9ca3af',
  '--hairline': 'rgba(255, 255, 255, 0.09)',
};

export function resolvePreviewPalette(
  appearance: ThemeAppearance,
  tokens?: Record<string, string> | null,
): Record<string, string> {
  const base = appearance === 'light' ? DEFAULT_LIGHT : DEFAULT_DARK;
  return { ...base, ...(tokens ?? {}) };
}

const PREVIEW_MARKDOWN_ZH = `已根据当前主题配置实时注入 **CSS Design Tokens** 与壁纸层：

- 表面透明度随可见度线性联动，正文与代码块保持清晰可读
- 零第三方脚本执行，切换后首屏同步生效

\`\`\`ts
const theme = {
  kvCacheHit: 0.964,
  zeroJs: true,
};
\`\`\``;

const PREVIEW_MARKDOWN_EN = `Injected live **CSS Design Tokens** and wallpaper layer for this theme:

- Surface translucency scales smoothly with wallpaper visibility
- Zero third-party JS execution with synchronous first-paint restore

\`\`\`ts
const theme = {
  kvCacheHit: 0.964,
  zeroJs: true,
};
\`\`\``;

export function ThemeLivePreview({
  name,
  appearance,
  tokens,
  wallpaper,
  compact = false,
}: ThemeLivePreviewProps) {
  const { locale } = useI18n();
  const isZh = locale === 'zh';
  const palette = resolvePreviewPalette(appearance, tokens);
  const hasWallpaper = Boolean(wallpaper?.url);
  const wpOpacity = wallpaper ? Math.max(0, Math.min(1, wallpaper.opacity)) : 0;
  const wpBlur = wallpaper ? Math.max(0, Math.min(40, wallpaper.blur)) : 0;
  const surfaceAlpha = hasWallpaper ? Math.round((1 - wpOpacity * 0.65) * 100) : 100;
  // Main pane stays transparent over the wallpaper (which already carries `wpOpacity` over `--background`)
  // so wallpaper opacity isn't double-attenuated; sidebar and cards keep subtle translucent glass tint.
  const surfaceBg = hasWallpaper ? 'transparent' : palette['--surface'];
  const sidebarBg = hasWallpaper
    ? `color-mix(in srgb, ${palette['--surface-container-low']} ${Math.max(35, Math.round(62 - wpOpacity * 25))}%, transparent)`
    : palette['--surface-container-low'];
  const cardBg = hasWallpaper
    ? `color-mix(in srgb, ${palette['--surface-container']} ${Math.max(45, Math.round(72 - wpOpacity * 22))}%, transparent)`
    : palette['--surface-container'];

  const scopedVars = {
    ...palette,
    '--tobi-wallpaper-opacity': String(wpOpacity),
    backgroundColor: palette['--background'],
    color: palette['--on-surface'],
    fontSize: palette['--ui-font-size'] || '13px',
  } as CSSProperties;

  // Compact gallery card cover — ALWAYS crisp (no blur/frosting on thumbnail cover)
  if (compact) {
    return (
      <div
        className="relative flex h-full w-full overflow-hidden select-none"
        style={{ backgroundColor: palette['--background'], color: palette['--on-surface'] }}
      >
        {hasWallpaper && wallpaper ? (
          <>
            {wallpaper.kind === 'video' ? (
              <video
                key={wallpaper.url}
                src={wallpaper.url}
                muted
                loop
                autoPlay
                playsInline
                preload="auto"
                onLoadedData={(e) => {
                  void e.currentTarget.play().catch(() => undefined);
                }}
                className="h-full w-full object-cover"
              />
            ) : (
              <img
                key={wallpaper.url}
                src={wallpaper.url}
                alt=""
                draggable={false}
                className="h-full w-full object-cover"
              />
            )}
            <div className="pointer-events-none absolute inset-x-0 bottom-0 flex items-center gap-2 bg-gradient-to-t from-black/45 to-transparent px-3 py-2">
              <span
                className="h-3 w-3 rounded-full ring-1 ring-white/70"
                style={{ backgroundColor: palette['--primary'] }}
              />
              <span
                className="h-3 w-3 rounded-full ring-1 ring-white/70"
                style={{ backgroundColor: palette['--surface'] }}
              />
              <span
                className="h-3 w-3 rounded-full ring-1 ring-white/70"
                style={{ backgroundColor: palette['--background'] }}
              />
            </div>
          </>
        ) : (
          <div className="relative z-10 flex h-full w-full">
            <div
              className="flex w-[28%] flex-col gap-2 border-r p-3"
              style={{ backgroundColor: palette['--surface-container-low'], borderColor: palette['--hairline'] }}
            >
              <div className="flex items-center gap-1">
                <span className="h-2 w-2 rounded-full bg-current opacity-30" />
                <span className="h-2 w-2 rounded-full bg-current opacity-20" />
                <span className="h-2 w-2 rounded-full bg-current opacity-15" />
              </div>
              <div
                className="h-3 w-full rounded"
                style={{ backgroundColor: palette['--primary'], opacity: 0.2 }}
              />
              <div className="h-2 w-4/5 rounded bg-current opacity-15" />
              <div className="h-2 w-3/5 rounded bg-current opacity-10" />
              <div className="mt-auto h-2 w-2/3 rounded bg-current opacity-10" />
            </div>
            <div
              className="flex flex-1 flex-col justify-between p-3"
              style={{ backgroundColor: palette['--surface'] }}
            >
              <div className="flex flex-col gap-2">
                <div className="flex justify-end">
                  <div
                    className="h-5 w-1/2 rounded-lg"
                    style={{ backgroundColor: palette['--surface-container'] }}
                  />
                </div>
                <div
                  className="flex flex-col gap-1 rounded-lg border p-2"
                  style={{ backgroundColor: palette['--surface-container-low'], borderColor: palette['--hairline'] }}
                >
                  <div className="h-2 w-3/4 rounded bg-current opacity-35" />
                  <div className="h-2 w-1/2 rounded bg-current opacity-20" />
                </div>
              </div>
              <div
                className="flex items-center justify-between rounded-lg border px-2 py-1"
                style={{ backgroundColor: palette['--surface'], borderColor: palette['--hairline'] }}
              >
                <div className="h-2 w-2/5 rounded bg-current opacity-20" />
                <div
                  className="h-4 w-4 rounded-full"
                  style={{ backgroundColor: palette['--primary'] }}
                />
              </div>
            </div>
          </div>
        )}
      </div>
    );
  }

  // Full live preview — reuses real Tobi Desktop chrome + real MarkdownView + scoped tokens
  const mediaStyle: CSSProperties = {
    opacity: wpOpacity,
    filter: wpBlur > 0 ? `blur(${wpBlur}px)` : undefined,
    transform: wpBlur > 0 ? 'scale(1.04)' : undefined,
  };

  return (
    <div
      className="relative flex h-full w-full overflow-hidden rounded-xl border shadow-sm"
      style={{ ...scopedVars, borderColor: palette['--hairline'] }}
    >
      {/* Live wallpaper layer matching ThemeWallpaperLayer */}
      {hasWallpaper && wallpaper && (
        <div className="pointer-events-none absolute inset-0 z-0 overflow-hidden select-none">
          {wallpaper.kind === 'video' ? (
            <video
              key={wallpaper.url}
              src={wallpaper.url}
              muted
              loop
              autoPlay
              playsInline
              style={mediaStyle}
              className="h-full w-full object-cover"
            />
          ) : (
            <img
              key={wallpaper.url}
              src={wallpaper.url}
              alt=""
              draggable={false}
              style={mediaStyle}
              className="h-full w-full object-cover"
            />
          )}
        </div>
      )}

      {/* Real Tobi Left Sidebar Chrome */}
      <aside
        className="relative z-10 hidden w-48 shrink-0 flex-col justify-between border-r p-3 sm:flex"
        style={{
          backgroundColor: sidebarBg,
          borderColor: palette['--hairline'],
          backdropFilter: wallpaper?.glass ? 'blur(12px)' : undefined,
        }}
      >
        <div className="flex flex-col gap-3">
          <div className="flex items-center justify-between px-1">
            <div className="flex items-center gap-2">
              <TobiLogoMark size={18} />
              <span className="font-title text-title-sm">Tobi</span>
            </div>
            <Icon name="dock_to_left" size={15} className="opacity-60" />
          </div>

          <div className="flex flex-col gap-1">
            {[
              { icon: 'edit_square', label: isZh ? '新建会话' : 'New thread', active: false },
              { icon: 'bolt', label: isZh ? '自动化' : 'Automations', active: false },
              { icon: 'extension', label: isZh ? '插件' : 'Plugins', active: false },
            ].map((nav) => (
              <div
                key={nav.label}
                className="flex items-center gap-2 rounded-lg px-2 py-1 font-body text-body-sm"
                style={{ color: palette['--on-surface'] }}
              >
                <Icon name={nav.icon} size={15} className="opacity-70" />
                <span>{nav.label}</span>
              </div>
            ))}
          </div>

          <div className="flex flex-col gap-1 pt-2">
            <span
              className="px-2 font-label text-[11px]"
              style={{ color: palette['--on-surface-variant'] }}
            >
              {isZh ? '项目列表' : 'Projects'}
            </span>
            <div
              className="flex items-center gap-2 rounded-lg px-2 py-1 font-body text-body-sm font-medium"
              style={{
                backgroundColor: cardBg,
                color: palette['--on-surface'],
              }}
            >
              <Icon name="folder_open" size={14} className="opacity-70" />
              <span className="truncate">{name || 'tobi'}</span>
            </div>
            <div
              className="truncate rounded-lg px-3 py-1 font-body text-body-sm"
              style={{ color: palette['--on-surface-variant'] }}
            >
              {isZh ? '主题外观实时预览' : 'Live theme preview'}
            </div>
          </div>
        </div>

        <div
          className="flex items-center gap-2 border-t pt-2 font-body text-body-sm"
          style={{ borderColor: palette['--hairline'], color: palette['--on-surface-variant'] }}
        >
          <Icon name="settings" size={15} />
          <span>{isZh ? '设置' : 'Settings'}</span>
        </div>
      </aside>

      {/* Real Tobi Conversation Pane */}
      <div
        className="relative z-10 flex min-w-0 flex-1 flex-col"
        style={{ backgroundColor: surfaceBg }}
      >
        {/* Thread Header */}
        <div
          className="flex h-11 shrink-0 items-center justify-between border-b px-4"
          style={{ borderColor: palette['--hairline'] }}
        >
          <div className="flex min-w-0 items-center gap-2 font-body text-body-sm">
            <span style={{ color: palette['--on-surface-variant'] }}>tobi</span>
            <span style={{ color: palette['--on-surface-variant'] }}>/</span>
            <span className="truncate font-medium">{name || (isZh ? '实时预览' : 'Preview')}</span>
          </div>
          <div className="flex items-center gap-2" style={{ color: palette['--on-surface-variant'] }}>
            <Icon name="notifications" size={15} />
          </div>
        </div>

        {/* Conversation Stream (real PromptBubble style + real Markdown component) */}
        <div className="flex min-h-0 flex-1 flex-col gap-4 overflow-y-auto px-4 py-4">
          <div className="flex justify-end">
            <div
              className="max-w-[82%] rounded-2xl px-4 py-2 font-body text-body-sm"
              style={{
                backgroundColor: cardBg,
                color: palette['--on-surface'],
                border: `1px solid ${palette['--hairline']}`,
              }}
            >
              {isZh
                ? '帮我预览一下这套主题的壁纸、代码块和对话气泡效果'
                : 'Preview how this theme renders wallpapers, code blocks, and chat bubbles'}
            </div>
          </div>

          <div className="min-w-0 font-body text-body-sm">
            <Markdown text={isZh ? PREVIEW_MARKDOWN_ZH : PREVIEW_MARKDOWN_EN} />
          </div>
        </div>

        {/* Real Tobi Composer Chrome */}
        <div className="shrink-0 p-3">
          <div
            className="flex flex-col gap-2 rounded-2xl border px-3 py-3 shadow-xs"
            style={{
              backgroundColor: hasWallpaper
                ? `color-mix(in srgb, ${palette['--surface']} ${Math.min(96, surfaceAlpha + 16)}%, transparent)`
                : palette['--surface'],
              borderColor: palette['--hairline'],
              backdropFilter: wallpaper?.glass ? 'blur(12px)' : undefined,
            }}
          >
            <span
              className="px-1 font-body text-body-sm"
              style={{ color: palette['--on-surface-variant'] }}
            >
              {isZh ? '输入任何指令…（Enter 发送，/ 打开命令）' : 'Ask anything… (Enter to send, / for commands)'}
            </span>
            <div className="flex items-center justify-between gap-2">
              <div className="flex items-center gap-2">
                <span
                  className="flex h-6 w-6 items-center justify-center rounded-full border"
                  style={{ borderColor: palette['--hairline'], color: palette['--on-surface-variant'] }}
                >
                  <Icon name="add" size={14} />
                </span>
                <span
                  className="flex items-center gap-1 font-label text-label-sm"
                  style={{ color: palette['--on-surface-variant'] }}
                >
                  <span>deepseek-v4.1-flash</span>
                </span>
              </div>
              <div className="flex items-center gap-2">
                <span
                  className="font-label text-label-sm"
                  style={{ color: palette['--on-surface-variant'] }}
                >
                  {isZh ? '常规' : 'Auto'}
                </span>
                <span
                  className="flex h-7 w-7 items-center justify-center rounded-full"
                  style={{
                    backgroundColor: palette['--primary'],
                    color: palette['--on-primary'],
                  }}
                >
                  <Icon name="arrow_upward" size={15} />
                </span>
              </div>
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}
