import type { ReactNode } from 'react';
import { render, type RenderOptions } from '@testing-library/react';
import { vi } from 'vitest';
import type { TobiRpcClient } from '../src/rpc/client';
import { I18nProvider } from '../src/renderer/i18n';

export interface MockRpcClient {
  call: ReturnType<typeof vi.fn>;
  client: TobiRpcClient;
}

export function createMockClient(
  impl?: (method: string, params?: Record<string, unknown>) => unknown,
): MockRpcClient {
  const call = vi.fn(async (method: string, params?: Record<string, unknown>) => {
    if (impl) return impl(method, params);
    return {};
  });
  const client = {
    call,
    onNotification: vi.fn(() => () => {}),
    onStatus: vi.fn(() => () => {}),
  } as unknown as TobiRpcClient;
  return { call, client };
}

export function TestProviders({ children }: { children: ReactNode }) {
  try {
    window.localStorage.setItem('tobi.desktop.locale', 'en');
  } catch {
    /* ignore */
  }
  return <I18nProvider>{children}</I18nProvider>;
}

export function renderWithI18n(ui: ReactNode, options?: RenderOptions) {
  return render(<TestProviders>{ui}</TestProviders>, options);
}
