import { $api } from './client'
import { isErrorResponse } from './errors'
import { queryClient } from './queryClient'

/**
 * `GET /session` sets the session cookie; the browser never handles a token. `useAppContext` runs
 * this query as `session`. Fetched once: every request renews the cookie anyway, and an expired
 * session is fetched again by `withSession`.
 */
export const sessionQuery = $api.queryOptions('get', '/api/v1/session', undefined, {
  staleTime: Number.POSITIVE_INFINITY,
})

/** Resolves once the session exists. Parallel callers, and `useAppContext`, share one request. */
export async function ensureSession() {
  await queryClient.query(sessionQuery)
}

const sessionAge = () => queryClient.getQueryState(sessionQuery.queryKey)?.dataUpdatedAt

/**
 * Starts a new session after the one fetched at `expiredAt` expired. Runs that expire together
 * share it: only the first one drops the old session.
 */
async function renewSession(expiredAt: number | undefined) {
  if (sessionAge() === expiredAt) {
    await queryClient.resetQueries({ queryKey: sessionQuery.queryKey })
  }
  await ensureSession()
}

const isSessionExpired = (error: unknown) =>
  isErrorResponse(error) && error.errors[0]?.code === 'session_expired'

/**
 * Runs `run` once the session exists. If it fails with `401 session_expired`, runs it once more in
 * a new session, so `run` must be safe to repeat.
 */
export async function withSession<Result>(run: () => Promise<Result>) {
  await ensureSession()
  const startedAt = sessionAge()
  try {
    return await run()
  } catch (error) {
    if (!isSessionExpired(error)) {
      throw error
    }
    await renewSession(startedAt)
    return run()
  }
}
