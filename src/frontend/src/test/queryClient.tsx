import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, renderHook } from '@testing-library/react'
import type { ReactNode } from 'react'
import { AppContextProvider } from '@/lib/api/AppContext'
import { queryClient } from '@/lib/api/queryClient'

/**
 * Query retries off, so a failing query errors at once instead of backing off past the timeout.
 * Mutations keep the app's retry, which tests rely on to check idempotency keys.
 */
export function createTestQueryClient() {
  return new QueryClient({
    defaultOptions: { ...queryClient.getDefaultOptions(), queries: { retry: false } },
  })
}

/** Renders `ui` in the app context and a fresh test client, or `client` for a handle on it. */
export function renderWithClient(ui: ReactNode, client = createTestQueryClient()) {
  return render(
    <QueryClientProvider client={client}>
      <AppContextProvider>{ui}</AppContextProvider>
    </QueryClientProvider>,
  )
}

/** `renderWithClient` for hooks. */
export function renderHookWithClient<Result>(hook: () => Result, client = createTestQueryClient()) {
  return renderHook(hook, {
    wrapper: ({ children }: { children: ReactNode }) => (
      <QueryClientProvider client={client}>
        <AppContextProvider>{children}</AppContextProvider>
      </QueryClientProvider>
    ),
  })
}
