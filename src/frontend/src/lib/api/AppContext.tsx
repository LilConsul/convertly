import { useQuery } from '@tanstack/react-query'
import { createContext, type ReactNode, useContext } from 'react'
import { $api } from '@/lib/api/client'
import { sessionQuery } from '@/lib/api/session'

function useAppQueries() {
  // Only writes and the event stream create a session, so the reads below need not wait for it.
  const session = useQuery(sessionQuery)
  // Polled so the status recovers from an outage without a reload; while it fails, as often as
  // the queue load, so the header and the event stream come back soon after the API.
  const health = $api.useQuery('get', '/api/v1/health', undefined, {
    refetchInterval: (query) => (query.state.status === 'error' ? 30_000 : 5 * 60_000),
    meta: { isStatus: true },
  })
  // Whether the service can convert everything; its 503 is an answer, not a blip, so no retries.
  // Workers come and go, so it is polled as often as the queue load.
  const ready = $api.useQuery('get', '/api/v1/ready', undefined, {
    refetchInterval: 30_000,
    retry: false,
    meta: { isStatus: true },
  })
  // Limits change only when the server is redeployed.
  const limits = $api.useQuery('get', '/api/v1/limits', undefined, { staleTime: 5 * 60_000 })
  // Which formats are available follows the live workers, so they are polled too.
  const formats = $api.useQuery('get', '/api/v1/formats', undefined, {
    refetchInterval: 5 * 60_000,
  })
  // Each render's query results are new objects (TanStack wraps them in a fresh proxy), so a memo
  // over them would never hit.
  return { session, health, ready, limits, formats }
}

type AppContextValue = ReturnType<typeof useAppQueries>

const AppContext = createContext<AppContextValue | null>(null)

/** Runs the app-wide queries (session, health, ready, limits, formats) once; read them with `useAppContext`. */
export function AppContextProvider({ children }: { children: ReactNode }) {
  const value = useAppQueries()
  return <AppContext value={value}>{children}</AppContext>
}

/** Query results for the session, health, readiness, limits and formats; throws outside `AppContextProvider`. */
export function useAppContext() {
  const value = useContext(AppContext)
  if (value === null) {
    throw new Error('useAppContext must be used inside AppContextProvider')
  }
  return value
}
