import { type QueryClient, queryOptions, skipToken } from '@tanstack/react-query'
import { api } from './client'
import type { components } from './schema'
import { withSession } from './session'

type SessionOut = components['schemas']['SessionOut']

const USAGE_KEY = ['session', 'usage'] as const

// An expired cookie answers 401 here too, so renewal goes through `withSession` like a write's.
const fetchUsage = () =>
  withSession(async () => {
    const { data, error } = await api.GET('/api/v1/session')
    if (error) {
      throw error
    }
    return data
  })

/**
 * What the session uses of its quotas, from `GET /session`. Its own key, not `sessionQuery`'s:
 * the event stream and `withSession` take a new `sessionQuery` answer for a renewed session, so
 * refreshing usage there would reopen the stream. `enabled` once the session exists, since this
 * request would otherwise create one.
 */
export const usageQuery = (enabled: boolean) =>
  queryOptions<SessionOut>({
    queryKey: USAGE_KEY,
    queryFn: enabled ? fetchUsage : skipToken,
  })

/** Fetches usage again after something changed it: an upload, a start, a finished conversion or a delete. */
export const refreshUsage = (client: QueryClient) =>
  client.invalidateQueries({ queryKey: USAGE_KEY })
