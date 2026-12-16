import YAML from 'yaml';
import { parseMessagesYaml, syncKeysDts } from './check-i18n.mjs';

const LOCALE_YAML_RE = /[/\\]src[/\\]renderer[/\\]i18n[/\\]locales[/\\].*\.ya?ml$/i;
const LOCALE_MSG_YAML_RE = /[/\\]src[/\\]renderer[/\\]i18n[/\\]locales[/\\](en|zh)[/\\].*\.ya?ml$/i;

/**
 * Vite build-time plugin that compiles `src/renderer/i18n/locales/**\/*.yaml`
 * directly into static JS objects (keeping `yaml` strictly in Node build tooling,
 * never bundled into the renderer) and keeps `generated/keys.d.ts` in sync.
 */
export function tobiYamlI18n() {
  return {
    name: 'tobi-i18n-yaml',
    enforce: 'pre',
    buildStart() {
      syncKeysDts();
    },
    transform(code, id) {
      const cleanId = id.split('?')[0];
      if (!LOCALE_YAML_RE.test(cleanId)) return null;
      const data = LOCALE_MSG_YAML_RE.test(cleanId)
        ? parseMessagesYaml(code, cleanId)
        : YAML.parse(code, { uniqueKeys: true });
      return {
        code: `export default ${JSON.stringify(data)};`,
        map: null,
      };
    },
    handleHotUpdate({ file }) {
      if (LOCALE_YAML_RE.test(file)) {
        syncKeysDts();
      }
    },
  };
}
