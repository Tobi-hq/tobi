/* Synchronous first-paint theme bootstrap (runs before React mounts, zero FOUC).
 * Strictly validates cached CSS custom property names & values against the
 * 48-token allowlist so malformed or unsafe strings can never reach styles. */
(function () {
  try {
    var ALLOWED = {
      '--primary': 1, '--on-primary': 1, '--primary-container': 1, '--on-primary-container': 1,
      '--secondary': 1, '--on-secondary': 1, '--secondary-container': 1, '--on-secondary-container': 1,
      '--tertiary': 1, '--on-tertiary': 1, '--tertiary-container': 1, '--on-tertiary-container': 1,
      '--error': 1, '--on-error': 1, '--error-container': 1, '--on-error-container': 1,
      '--background': 1, '--on-background': 1, '--surface': 1, '--surface-dim': 1,
      '--surface-bright': 1, '--surface-container-lowest': 1, '--surface-container-low': 1,
      '--surface-container': 1, '--surface-container-high': 1, '--surface-container-highest': 1,
      '--on-surface': 1, '--surface-variant': 1, '--on-surface-variant': 1,
      '--outline': 1, '--outline-variant': 1, '--inverse-surface': 1,
      '--inverse-on-surface': 1, '--inverse-primary': 1,
      '--diff-add': 1, '--diff-add-bg': 1, '--diff-add-hl': 1,
      '--diff-del': 1, '--diff-del-bg': 1, '--diff-del-hl': 1,
      '--status-running': 1, '--hairline': 1,
      '--ui-font-size': 1, '--ui-font-scale': 1, '--ui-font-family': 1, '--ui-code-font': 1,
      '--radius-sm': 1, '--radius-md': 1, '--radius-lg': 1
    };
    var UNSAFE = /url\s*\(|expression\s*\(|javascript:|vbscript:|data:|@import|[;{}]|\/\*/i;
    var root = document.documentElement;
    var raw = window.localStorage.getItem('tobi.desktop.themeSnapshot');
    if (raw) {
      var snap = JSON.parse(raw);
      if (snap && typeof snap === 'object') {
        if (snap.appearance === 'dark') root.classList.add('dark');
        else if (snap.appearance === 'light') root.classList.remove('dark');
        var tokens = snap.tokens;
        if (tokens && typeof tokens === 'object') {
          var keys = Object.keys(tokens);
          for (var i = 0; i < keys.length; i++) {
            var k = keys[i];
            var v = tokens[k];
            if (ALLOWED[k] && typeof v === 'string' && v.length > 0 && v.length <= 256 && !UNSAFE.test(v)) {
              root.style.setProperty(k, v.trim());
            }
          }
        }
      }
    }
  } catch (_e) {
    /* ignore bootstrap errors */
  }
})();
