/** Renderer entry — mounts the React app. Renderer-safe: no Node builtins. */
import React from 'react';
import { createRoot } from 'react-dom/client';
import './styles.css';
import { App } from './components/App';
import { ErrorBoundary } from './components/ErrorBoundary';
import { FeedbackProvider, MessageFlightLayer, TooltipLayer } from './components/ui';
import { I18nProvider } from './i18n';

const container = document.getElementById('root');
if (!container) {
  throw new Error('#root not found');
}

createRoot(container).render(
  <React.StrictMode>
    <I18nProvider>
      <ErrorBoundary>
        <FeedbackProvider>
          <div id="tobi-app-stage" className="tobi-app-stage">
            <App />
          </div>
          <MessageFlightLayer />
          <TooltipLayer />
        </FeedbackProvider>
      </ErrorBoundary>
    </I18nProvider>
  </React.StrictMode>,
);
