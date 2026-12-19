/**
 * Vite configuration for the Tobi Desktop Electron renderer.
 *
 * Splits heavy non-boot domains (`xterm`, `icons`, `providers`, `inspector`,
 * `onboarding`, `plugins`, `automations`, `settings`, optional font packs) into
 * dedicated async chunks with `cssCodeSplit: true`, while keeping boot-shared
 * helpers decoupled so lazy screens are never modulepreloaded at startup.
 */
import { defineConfig, type Plugin } from 'vite';
import react from '@vitejs/plugin-react';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath, URL } from 'node:url';
import { tobiYamlI18n } from './scripts/vite-plugin-i18n-yaml.mjs';

function readBuildVersionInfo(): { version: string; channel: string } {
  const rootDir = fileURLToPath(new URL('.', import.meta.url));
  const versionJsonPath = path.join(rootDir, 'public', 'version.json');
  try {
    if (fs.existsSync(versionJsonPath)) {
      const parsed = JSON.parse(fs.readFileSync(versionJsonPath, 'utf8')) as {
        version?: unknown;
        channel?: unknown;
      };
      if (typeof parsed.version === 'string' && parsed.version.trim()) {
        const ch = typeof parsed.channel === 'string' && parsed.channel.trim() ? parsed.channel.trim() : 'stable';
        return { version: parsed.version.trim(), channel: ch };
      }
    }
  } catch {
    /* fall through to package.json */
  }
  try {
    const pkg = JSON.parse(fs.readFileSync(path.join(rootDir, 'package.json'), 'utf8')) as {
      version?: unknown;
    };
    if (typeof pkg.version === 'string' && pkg.version.trim()) {
      return { version: pkg.version.trim(), channel: 'dev' };
    }
  } catch {
    /* ignore */
  }
  return { version: '0.1.0', channel: 'dev' };
}

const BUILD_VERSION_INFO = readBuildVersionInfo();

function devCsp(): Plugin {
  return {
    name: 'tobi-dev-csp',
    apply: 'serve',
    transformIndexHtml(html) {
      return html.replace(
        /<meta\s+http-equiv="Content-Security-Policy"[\s\S]*?\/>/i,
        `<meta
      http-equiv="Content-Security-Policy"
      content="default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; img-src 'self' data: https: http:; media-src 'self' http://localhost:* http://127.0.0.1:* https://localhost:* blob: data:; connect-src 'self' ws: wss:; font-src 'self' data:; frame-src 'self' tobi-widget: http://localhost:* http://127.0.0.1:* https://localhost:*;"
    />`,
      );
    },
  };
}

function tobiRepoDocs(): Plugin {
  const virtualId = 'virtual:tobi-credits';
  const resolvedId = '\0virtual:tobi-credits';
  const repoRoot = fileURLToPath(new URL('../..', import.meta.url));
  const docFiles = ['CREDITS.md', 'NOTICE', 'LICENSE'] as const;

  const readDoc = (filename: string): string => {
    try {
      return fs.readFileSync(path.join(repoRoot, filename), 'utf8');
    } catch {
      return '';
    }
  };

  return {
    name: 'tobi-repo-docs',
    resolveId(id) {
      if (id === virtualId) return resolvedId;
      return undefined;
    },
    load(id) {
      if (id !== resolvedId) return undefined;
      return [
        `export const CREDITS_MD = ${JSON.stringify(readDoc('CREDITS.md'))};`,
        `export const NOTICE_TXT = ${JSON.stringify(readDoc('NOTICE'))};`,
        `export const LICENSE_TXT = ${JSON.stringify(readDoc('LICENSE'))};`,
      ].join('\n');
    },
    configureServer(server) {
      for (const file of docFiles) {
        server.watcher.add(path.join(repoRoot, file));
      }
      server.watcher.on('change', (changed) => {
        const resolved = path.resolve(changed);
        if (docFiles.some((f) => resolved === path.resolve(path.join(repoRoot, f)))) {
          const mod = server.moduleGraph.getModuleById(resolvedId);
          if (mod) server.moduleGraph.invalidateModule(mod);
          server.ws.send({ type: 'full-reload' });
        }
      });
    },
  };
}

function watchTailwindConfig(): Plugin {
  const twConfigPath = fileURLToPath(new URL('./tailwind.config.js', import.meta.url));
  return {
    name: 'tobi-watch-tailwind-config',
    apply: 'serve',
    configureServer(server) {
      server.watcher.add(twConfigPath);
      server.watcher.on('change', (file) => {
        if (path.resolve(file) === path.resolve(twConfigPath)) {
          void server.restart();
        }
      });
    },
  };
}

const SETTINGS_BOOT_FILES = [
  '/src/renderer/components/settings/model.ts',
  '/src/renderer/components/settings/settingsTypes.ts',
  '/src/renderer/components/settings/settingsDefaults.ts',
  '/src/renderer/components/settings/settingsDefinitionsGeneral.ts',
  '/src/renderer/components/settings/settingsDefinitionsRuntime.ts',
];

const INSPECTOR_LAZY_FILES = [
  '/src/renderer/components/Inspector',
  '/src/renderer/components/inspector/Inspector',
  '/src/renderer/components/inspector/inspectorTypes',
  '/src/renderer/components/inspector/FilesPanes',
  '/src/renderer/components/inspector/FileViewerPane',
  '/src/renderer/components/inspector/fileTreeHelpers',
  '/src/renderer/components/inspector/ReviewDiffPane',
  '/src/renderer/components/inspector/useInspector',
  '/src/renderer/components/inspector/markdownDocHelper',
  '/src/renderer/components/TerminalPane',
  '/src/renderer/components/terminal/',
  '/src/renderer/components/SideQuestionPane',
  '/src/renderer/components/TasksPane',
  '/src/renderer/components/panes/ShellTaskCard',
  '/src/renderer/components/panes/SubagentRunCard',
];

const PROVIDERS_LAZY_FILES = [
  '/src/renderer/components/ProviderManager',
  '/src/renderer/components/ModelEditModal',
  '/src/renderer/components/modals/',
  '/src/renderer/components/providers/ProviderModals',
  '/src/renderer/components/providers/ProviderApiSettingsModal',
  '/src/renderer/components/providers/ProviderDocsModal',
  '/src/renderer/components/providers/ProviderCredentialsSection',
  '/src/renderer/components/providers/useProviderManagerState',
  '/src/renderer/components/providers/useProviderActions',
  '/src/renderer/components/providers/useProviderModelActions',
  '/src/renderer/components/providers/providerConfigHydration',
];

function matchesAny(norm: string, patterns: string[]): boolean {
  for (let i = 0; i < patterns.length; i++) {
    if (norm.includes(patterns[i])) return true;
  }
  return false;
}

function resolveManualChunk(id: string): string | undefined {
  const norm = id.replace(/\\/g, '/');

  if (
    norm.includes('/node_modules/react/') ||
    norm.includes('/node_modules/react-dom/') ||
    norm.includes('/node_modules/scheduler/')
  ) {
    return 'vendor';
  }
  if (norm.includes('/node_modules/@xterm/')) {
    return 'xterm';
  }
  if (
    norm.includes('/node_modules/@lobehub/icons-static-svg/') ||
    norm.includes('/node_modules/kubai-icons')
  ) {
    return 'icons';
  }
  if (norm.includes('/node_modules/@fontsource-variable/noto-sans-sc/')) {
    return 'fonts-cjk';
  }
  if (
    norm.includes('/node_modules/@fontsource/geist-') ||
    norm.includes('/node_modules/@fontsource/ibm-plex-')
  ) {
    return 'fonts-extra';
  }
  if (norm.includes('/src/renderer/i18n')) {
    return 'i18n';
  }
  if (
    norm.includes('/src/renderer/components/plugins/') &&
    !norm.includes('/PluginSlotHost')
  ) {
    return 'plugins';
  }
  if (norm.includes('/src/renderer/components/automations/')) {
    return 'automations';
  }
  if (
    norm.includes('virtual:tobi-credits') ||
    (norm.includes('/src/renderer/components/settings/') &&
      !matchesAny(norm, SETTINGS_BOOT_FILES))
  ) {
    return 'settings';
  }
  if (matchesAny(norm, PROVIDERS_LAZY_FILES)) {
    return 'providers';
  }
  if (matchesAny(norm, INSPECTOR_LAZY_FILES)) {
    return 'inspector';
  }
  if (norm.includes('/src/renderer/components/onboarding/')) {
    return 'onboarding';
  }
  return undefined;
}

export default defineConfig({
  root: '.',
  base: './',
  define: {
    __TOBI_APP_VERSION__: JSON.stringify(BUILD_VERSION_INFO.version),
    __TOBI_APP_CHANNEL__: JSON.stringify(BUILD_VERSION_INFO.channel),
  },
  plugins: [devCsp(), watchTailwindConfig(), tobiRepoDocs(), tobiYamlI18n(), react()],
  resolve: {
    alias: {
      '@': fileURLToPath(new URL('./src', import.meta.url)),
    },
  },
  build: {
    outDir: 'dist',
    emptyOutDir: true,
    target: 'es2022',
    sourcemap: true,
    cssCodeSplit: true,
    rollupOptions: {
      output: {
        manualChunks: resolveManualChunk,
      },
    },
  },
  server: {
    port: 5273,
    strictPort: false,
  },
});
