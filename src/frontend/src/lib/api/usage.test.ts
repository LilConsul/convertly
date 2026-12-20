import { beforeEach, describe, expect, it } from 'vitest'
import { errorBody, requestsTo, stubApi } from '@/test/stubApi'
import { queryClient } from './queryClient'
import { ensureSession, sessionQuery } from './session'
import { usageQuery } from './usage'

const usage = { expires_at: '2999-01-01T00:00:00Z', storage_used: 1000, active_conversions: 0 }
const expired = errorBody('session_expired', 401, 'The session expired.')

beforeEach(() => {
  queryClient.clear()
})

describe('usageQuery', () => {
  it('starts a new session when the old one expired', async () => {
    const answers = [Response.json(usage), Response.json(expired, { status: 401 })]
    const fetchMock = stubApi({ '/api/v1/session': () => answers.shift() ?? Response.json(usage) })
    await ensureSession()
    const oldSession = queryClient.getQueryState(sessionQuery.queryKey)?.dataUpdatedAt

    await expect(queryClient.fetchQuery(usageQuery(true))).resolves.toEqual(usage)

    expect(queryClient.getQueryState(sessionQuery.queryKey)?.dataUpdatedAt).not.toBe(oldSession)
    expect(requestsTo(fetchMock, '/api/v1/session')).toHaveLength(4)
  })
})
