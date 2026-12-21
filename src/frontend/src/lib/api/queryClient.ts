import { MutationCache, QueryCache, QueryClient } from '@tanstack/react-query'
import { statusOf } from './errors'

/**
 * TanStack retries every failure 3 times, but a 4xx answers the same on every retry, so it fails
 * at once. 5xx and network failures (synthesized as 503) keep the 3 retries, as does an error
 * without a `status_code`.
 */
function retryServerErrors(failureCount: number, error: unknown) {
  return failureCount < 3 && isServerError(error)
}

function isServerError(error: unknown) {
  const status = statusOf(error)
  return status === undefined || status >= 500
}

declare module '@tanstack/react-query' {
  interface Register {
    queryMeta: {
      /** Set on `health` and `ready`: their failure is the status itself, not a reason to recheck it. */
      isStatus?: boolean
    }
  }
}

// openapi-react-query's key for a call without params.
const HEALTH_KEY = ['get', '/api/v1/health'] as const

/**
 * The app's query client. A request that failed on the server or the network after its retries
 * refetches health, so the header shows the outage instead of the last "ok"; `cancelRefetch: false`
 * lets a check already running answer.
 */
export function createQueryClient() {
  const recheckHealth = (error: unknown) => {
    if (isServerError(error)) {
      void client.invalidateQueries({ queryKey: HEALTH_KEY }, { cancelRefetch: false })
    }
  }
  const client: QueryClient = new QueryClient({
    queryCache: new QueryCache({
      onError: (error, query) => {
        if (!query.meta?.isStatus) {
          recheckHealth(error)
        }
      },
    }),
    mutationCache: new MutationCache({ onError: recheckHealth }),
    // TanStack never retries a mutation unless told to.
    defaultOptions: {
      queries: { retry: retryServerErrors },
      mutations: { retry: retryServerErrors },
    },
  })
  return client
}

/** The app's only query cache. Set `staleTime` per query for data that rarely changes. */
export const queryClient = createQueryClient()
