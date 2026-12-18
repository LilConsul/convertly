import { act, renderHook, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { renderHookWithClient } from '@/test/queryClient'
import { requestedPaths, requestsTo, stubApi } from '@/test/stubApi'
import { useAppContext } from './AppContext'

const json = (body: unknown) => () => Response.json(body)
const routes = {
  '/api/v1/health': json({ status: 'ok' }),
  '/api/v1/limits': json({ max_upload_size: 1000, file_ttl_seconds: 60 }),
  '/api/v1/formats': json({ formats: [], categories: [], converters: [] }),
  '/api/v1/session': json({
    expires_at: '2026-12-24T00:00:00Z',
    storage_used: 0,
    active_conversions: 0,
  }),
}

afterEach(() => {
  vi.useRealTimers()
  vi.unstubAllGlobals()
})

describe('useAppContext', () => {
  it('makes one request per endpoint with two consumers mounted', async () => {
    const fetchMock = stubApi(routes)
    const { result } = renderHookWithClient(() => [useAppContext(), useAppContext()] as const)

    await waitFor(() => {
      expect(result.current[0].health.isSuccess).toBe(true)
      expect(result.current[1].limits.isSuccess).toBe(true)
      expect(result.current[1].formats.isSuccess).toBe(true)
      expect(result.current[0].session.isSuccess).toBe(true)
    })

    expect(requestedPaths(fetchMock).sort()).toEqual([
      '/api/v1/formats',
      '/api/v1/health',
      '/api/v1/limits',
      '/api/v1/session',
    ])
  })

  it('throws outside the provider', () => {
    vi.spyOn(console, 'error').mockImplementation(() => undefined)
    expect(() => renderHook(() => useAppContext())).toThrow(/AppContextProvider/)
  })

  it('refetches health every 5 minutes', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    const fetchMock = stubApi(routes)
    const { result } = renderHookWithClient(() => useAppContext())
    await waitFor(() => expect(result.current.health.isSuccess).toBe(true))
    const healthCalls = () => requestsTo(fetchMock, '/api/v1/health').length
    expect(healthCalls()).toBe(1)

    await act(() => vi.advanceTimersByTimeAsync(5 * 60_000))

    await waitFor(() => expect(healthCalls()).toBe(2))
  })

  it('refetches formats every 5 minutes', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    const fetchMock = stubApi(routes)
    const { result } = renderHookWithClient(() => useAppContext())
    await waitFor(() => expect(result.current.formats.isSuccess).toBe(true))
    const formatsCalls = () => requestsTo(fetchMock, '/api/v1/formats').length
    expect(formatsCalls()).toBe(1)

    await act(() => vi.advanceTimersByTimeAsync(5 * 60_000))

    await waitFor(() => expect(formatsCalls()).toBe(2))
  })
})
