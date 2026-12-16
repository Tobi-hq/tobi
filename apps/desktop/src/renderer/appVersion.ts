/** Build-time injected Tobi Desktop version and release channel. */
declare const __TOBI_APP_VERSION__: string | undefined;
declare const __TOBI_APP_CHANNEL__: string | undefined;

export type AppReleaseChannel = 'stable' | 'nightly' | 'prerelease' | 'dev';

export const APP_VERSION: string =
  typeof __TOBI_APP_VERSION__ !== 'undefined' && __TOBI_APP_VERSION__ ? __TOBI_APP_VERSION__ : '0.1.0';

export const APP_CHANNEL: AppReleaseChannel =
  typeof __TOBI_APP_CHANNEL__ !== 'undefined' &&
  (__TOBI_APP_CHANNEL__ === 'stable' ||
    __TOBI_APP_CHANNEL__ === 'nightly' ||
    __TOBI_APP_CHANNEL__ === 'prerelease' ||
    __TOBI_APP_CHANNEL__ === 'dev')
    ? __TOBI_APP_CHANNEL__
    : 'dev';
