import { createContext, type ReactNode, useContext, useMemo } from 'react'
import { $api } from '@/lib/api/client'

function useAppQueries() {
  // Polled so the status recovers from an outage without a reload.
  const health = $api.useQuery('get', '/api/v1/health', undefined, { refetchInterval: 5 * 60_000 })
  // Limits change only when the server is redeployed.
  const limits = $api.useQuery('get', '/api/v1/limits', undefined, { staleTime: 5 * 60_000 })
  // Which formats are available follows the live workers, so they are polled too.
  const formats = $api.useQuery('get', '/api/v1/formats', undefined, {
    refetchInterval: 5 * 60_000,
  })
  return useMemo(() => ({ health, limits, formats }), [health, limits, formats])
}

type AppContextValue = ReturnType<typeof useAppQueries>

const AppContext = createContext<AppContextValue | null>(null)

/** Runs the app-wide queries (health, limits, formats) once; read them with `useAppContext`. */
export function AppContextProvider({ children }: { children: ReactNode }) {
  const value = useAppQueries()
  return <AppContext value={value}>{children}</AppContext>
}

/** Query results for health, limits and formats; throws outside `AppContextProvider`. */
export function useAppContext() {
  const value = useContext(AppContext)
  if (value === null) {
    throw new Error('useAppContext must be used inside AppContextProvider')
  }
  return value
}
