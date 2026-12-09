import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, renderHook } from '@testing-library/react'
import type { ReactNode } from 'react'

/** Retries off, so a failing query errors at once instead of backing off past the timeout. */
export function createTestQueryClient() {
  return new QueryClient({ defaultOptions: { queries: { retry: false } } })
}

/** `render` inside a fresh test client, or inside `client` when the test needs a handle on it. */
export function renderWithClient(ui: ReactNode, client = createTestQueryClient()) {
  return render(<QueryClientProvider client={client}>{ui}</QueryClientProvider>)
}

/** `renderHook` inside a fresh test client, or inside `client` when the test needs a handle on it. */
export function renderHookWithClient<Result>(hook: () => Result, client = createTestQueryClient()) {
  return renderHook(hook, {
    wrapper: ({ children }: { children: ReactNode }) => (
      <QueryClientProvider client={client}>{children}</QueryClientProvider>
    ),
  })
}
