import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import { BrowserRouter } from 'react-router';

import { App } from '@/app';
import { initTelemetry } from '@/lib/telemetry';
import { initTheme } from '@/lib/theme';

import '@/index.css';

// 先接观测与主题再渲染:首屏错误也能被 Sentry 捕获;主题偏好在内联脚本之后
// 再套一次,防止脚本被环境拦掉时退化到默认暗色。
initTelemetry();
initTheme();

const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      staleTime: 60_000,
      refetchOnWindowFocus: false,
    },
  },
});

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <QueryClientProvider client={queryClient}>
      <BrowserRouter>
        <App />
      </BrowserRouter>
    </QueryClientProvider>
  </StrictMode>,
);
