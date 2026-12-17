import { waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { renderHookWithClient } from '@/test/queryClient'
import { errorBody, requestedPaths, requestsTo, stubApi } from '@/test/stubApi'
import { useAppContext } from './AppContext'
import { queryClient } from './queryClient'
import { ensureSession, withSession } from './session'

const sessionOut = {
  expires_at: '2026-12-24T00:00:00Z',
  storage_used: 0,
  active_conversions: 0,
}
const startsFine = () => stubApi({ '/api/v1/session': () => Response.json(sessionOut) })
const expired = errorBody('session_expired', 401, 'The session expired.')

beforeEach(() => {
  queryClient.clear()
})

describe('ensureSession', () => {
  it('asks for the session once for parallel callers', async () => {
    const fetchMock = startsFine()

    await Promise.all([ensureSession(), ensureSession(), ensureSession()])

    expect(requestedPaths(fetchMock)).toEqual(['/api/v1/session'])
  })

  it('shares the request the app context already started', async () => {
    const fetchMock = startsFine()
    const { result } = renderHookWithClient(() => useAppContext(), queryClient)

    await ensureSession()

    await waitFor(() => expect(result.current.session.isSuccess).toBe(true))
    expect(requestsTo(fetchMock, '/api/v1/session')).toHaveLength(1)
  })

  it('asks again after a failure', async () => {
    const limited = errorBody('rate_limited', 429, 'Too many new sessions.')
    let calls = 0
    const fetchMock = stubApi({
      '/api/v1/session': () => {
        calls += 1
        return calls === 1 ? Response.json(limited, { status: 429 }) : Response.json(sessionOut)
      },
    })

    await expect(ensureSession()).rejects.toEqual(limited)
    await expect(ensureSession()).resolves.toBeUndefined()
    expect(requestedPaths(fetchMock)).toHaveLength(2)
  })
})

describe('withSession', () => {
  it('runs once the session exists', async () => {
    const fetchMock = startsFine()
    const run = vi.fn(() => Promise.resolve(requestedPaths(fetchMock)))

    await expect(withSession(run)).resolves.toEqual(['/api/v1/session'])
  })

  it('starts a new session once when the run says it expired', async () => {
    const fetchMock = startsFine()
    const run = vi.fn().mockRejectedValueOnce(expired).mockResolvedValueOnce('done')

    await expect(withSession(run)).resolves.toBe('done')
    expect(run).toHaveBeenCalledTimes(2)
    expect(requestsTo(fetchMock, '/api/v1/session')).toHaveLength(2)
  })

  it('gives up after a second expiry', async () => {
    startsFine()
    const run = vi.fn(() => Promise.reject(expired))

    await expect(withSession(run)).rejects.toEqual(expired)
    expect(run).toHaveBeenCalledTimes(2)
  })

  it('passes other failures through without a new session', async () => {
    const fetchMock = startsFine()
    const refused = errorBody('invalid_input', 415, 'Not a format Convertly can read.')
    const run = vi.fn(() => Promise.reject(refused))

    await expect(withSession(run)).rejects.toEqual(refused)
    expect(run).toHaveBeenCalledOnce()
    expect(requestsTo(fetchMock, '/api/v1/session')).toHaveLength(1)
  })

  it('starts one new session when two runs expire together', async () => {
    const fetchMock = startsFine()
    const expiresOnce = () => vi.fn().mockRejectedValueOnce(expired).mockResolvedValueOnce('done')

    await expect(
      Promise.all([withSession(expiresOnce()), withSession(expiresOnce())]),
    ).resolves.toEqual(['done', 'done'])
    expect(requestsTo(fetchMock, '/api/v1/session')).toHaveLength(2)
  })

  it('starts one new session when two runs expire together in the app', async () => {
    const fetchMock = startsFine()
    const { result } = renderHookWithClient(() => useAppContext(), queryClient)
    await waitFor(() => expect(result.current.session.isSuccess).toBe(true))
    const expiresOnce = () => vi.fn().mockRejectedValueOnce(expired).mockResolvedValueOnce('done')

    await expect(
      Promise.all([withSession(expiresOnce()), withSession(expiresOnce())]),
    ).resolves.toEqual(['done', 'done'])
    expect(requestsTo(fetchMock, '/api/v1/session')).toHaveLength(2)
  })
})
