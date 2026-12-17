import { QueryClient } from '@tanstack/react-query'

/**
 * TanStack retries every failure 3 times, but a 4xx answers the same on every retry, so it fails
 * at once. 5xx and network failures (synthesized as 503) keep the 3 retries, as does an error
 * without a `status_code`.
 */
function retryServerErrors(failureCount: number, error: unknown) {
  if (failureCount >= 3) {
    return false
  }
  const status =
    typeof error === 'object' && error !== null && 'status_code' in error
      ? error.status_code
      : undefined
  return typeof status !== 'number' || status >= 500
}

/** The app's only query cache. Set `staleTime` per query for data that rarely changes. */
export const queryClient = new QueryClient({
  // TanStack never retries a mutation unless told to.
  defaultOptions: {
    queries: { retry: retryServerErrors },
    mutations: { retry: retryServerErrors },
  },
})
