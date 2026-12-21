import { QueryClient, useMutation } from '@tanstack/react-query'
import { act, waitFor } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { renderHookWithClient } from '@/test/queryClient'
import { errorBody, requestsTo, stubApi } from '@/test/stubApi'
import { useAppContext } from './AppContext'
import { $api } from './client'
import { createQueryClient, queryClient } from './queryClient'

function renderLimitsQuery() {
  const client = new QueryClient({
    defaultOptions: { queries: { ...queryClient.getDefaultOptions().queries, retryDelay: 0 } },
  })
  return renderHookWithClient(() => $api.useQuery('get', '/api/v1/limits'), client)
}

const apiError = (status: number) => Response.json(errorBody('not_found', status, 'x'), { status })

describe('queryClient', () => {
  it('does not retry a 4xx', async () => {
    const fetchMock = stubApi({ '/api/v1/limits': () => apiError(404) })

    const { result } = renderLimitsQuery()

    await waitFor(() => expect(result.current.isError).toBe(true))
    expect(requestsTo(fetchMock, '/api/v1/limits')).toHaveLength(1)
  })

  it.each([
    ['a 5xx', () => apiError(500)],
    ['a network failure', () => Promise.reject(new TypeError('Failed to fetch'))],
  ])('retries %s 3 times', async (_case, handler) => {
    const fetchMock = stubApi({ '/api/v1/limits': handler })

    const { result } = renderLimitsQuery()

    await waitFor(() => expect(result.current.isError).toBe(true))
    expect(requestsTo(fetchMock, '/api/v1/limits')).toHaveLength(4)
  })
})

describe('health recheck', () => {
  const ok = () => Response.json({ status: 'ok' })

  // The app's client with instant retries, so a failing request ends within the test.
  function appClient() {
    const client = createQueryClient()
    const defaults = client.getDefaultOptions()
    client.setDefaultOptions({ ...defaults, queries: { ...defaults.queries, retryDelay: 0 } })
    return client
  }

  it('rechecks health once a query fails on the server', async () => {
    const fetchMock = stubApi({ '/api/v1/health': ok, '/api/v1/queue': () => apiError(503) })

    const { result } = renderHookWithClient(
      () => $api.useQuery('get', '/api/v1/queue'),
      appClient(),
    )

    await waitFor(() => expect(result.current.isError).toBe(true))
    await waitFor(() => expect(requestsTo(fetchMock, '/api/v1/health')).toHaveLength(2))
  })

  it.each([
    ['rechecks health after a mutation 5xx', 500, 2],
    ['does not recheck health after a refused mutation (4xx)', 409, 1],
  ])('%s', async (_case, status, healthChecks) => {
    const fetchMock = stubApi({ '/api/v1/health': ok })
    const client = appClient()
    client.setDefaultOptions({ ...client.getDefaultOptions(), mutations: { retry: false } })
    const { result } = renderHookWithClient(
      () =>
        useMutation({ mutationFn: () => Promise.reject(errorBody('internal_error', status, 'x')) }),
      client,
    )
    await waitFor(() => expect(requestsTo(fetchMock, '/api/v1/health')).toHaveLength(1))

    await act(() => result.current.mutateAsync().catch(() => undefined))

    await waitFor(() => expect(requestsTo(fetchMock, '/api/v1/health')).toHaveLength(healthChecks))
  })

  it('does not let a failing health or readiness check recheck health', async () => {
    const fetchMock = stubApi({
      '/api/v1/health': () => apiError(503),
      '/api/v1/ready': () => apiError(503),
    })

    const { result } = renderHookWithClient(() => useAppContext(), appClient())

    await waitFor(() => expect(result.current.health.isError).toBe(true))
    await waitFor(() => expect(result.current.ready.isError).toBe(true))
    // The first attempt and its 3 retries, nothing more.
    expect(requestsTo(fetchMock, '/api/v1/health')).toHaveLength(4)
  })
})
