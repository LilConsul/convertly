import { waitFor } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { createTestQueryClient, renderHookWithClient } from '@/test/queryClient'
import { errorBody, requestsTo, stubApi } from '@/test/stubApi'
import { $api, api } from './client'

function useLimits() {
  return $api.useQuery('get', '/api/v1/limits')
}

const htmlPage = (status: number) =>
  new Response(`<html><body><h1>${status}</h1></body></html>`, {
    status,
    headers: { 'Content-Type': 'text/html' },
  })

describe('$api', () => {
  it('resolves a query with the response body', async () => {
    const fetchMock = stubApi({
      '/api/v1/limits': () =>
        Response.json({ max_upload_size: 104_857_600, file_ttl_seconds: 3600 }),
    })

    const { result } = renderHookWithClient(useLimits)

    await waitFor(() => expect(result.current.isSuccess).toBe(true))
    expect(result.current.data).toEqual({ max_upload_size: 104_857_600, file_ttl_seconds: 3600 })
    expect(requestsTo(fetchMock, '/api/v1/limits')).toEqual(['/api/v1/limits'])
  })

  it('fails a query with the API error body unchanged', async () => {
    const body = {
      errors: [{ code: 'internal_error', message: 'Something broke', more_info: '' }],
      status_code: 500,
      trace: 'req-1',
    }
    stubApi({ '/api/v1/limits': () => Response.json(body, { status: 500 }) })

    const { result } = renderHookWithClient(useLimits)

    await waitFor(() => expect(result.current.isError).toBe(true))
    expect(result.current.error).toEqual(body)
    expect(result.current.data).toBeUndefined()
  })

  it.each([
    [
      'an HTML 502 page',
      () => htmlPage(502),
      errorBody('service_unavailable', 502, 'The server answered with an error page (502).'),
    ],
    [
      'an HTML 413 page',
      () => htmlPage(413),
      errorBody('input_too_large', 413, 'The server answered with an error page (413).'),
    ],
    [
      'an empty error body',
      () => new Response(null, { status: 503 }),
      errorBody('service_unavailable', 503, 'The server answered 503 without details.'),
    ],
    [
      'Content-Length: 0',
      () => new Response(null, { status: 503, headers: { 'Content-Length': '0' } }),
      errorBody('service_unavailable', 503, 'The server answered 503 without details.'),
    ],
    [
      'an empty JSON error body',
      () =>
        new Response(null, {
          status: 503,
          headers: { 'Content-Type': 'application/json', 'Content-Length': '0' },
        }),
      errorBody('service_unavailable', 503, 'The server answered 503 without details.'),
    ],
    [
      'a text/plain error body',
      () => new Response('down', { status: 503, headers: { 'Content-Type': 'text/plain' } }),
      errorBody('service_unavailable', 503, 'The server answered 503 without details.'),
    ],
    [
      'a failed request',
      () => Promise.reject(new TypeError('Failed to fetch')),
      errorBody('service_unavailable', 503, 'Could not reach the server.'),
    ],
  ])('fails a query with an ErrorResponseOut on %s', async (_case, handler, expected) => {
    stubApi({ '/api/v1/limits': handler })

    const { result } = renderHookWithClient(useLimits)

    await waitFor(() => expect(result.current.isError).toBe(true))
    expect(result.current.error).toEqual(expected)
  })

  it.each(['unmount', 'cancelQueries'] as const)(
    'never shows an error for a query cancelled by %s',
    async (how) => {
      const signals: AbortSignal[] = []
      vi.stubGlobal(
        'fetch',
        vi.fn<typeof fetch>((input) => {
          if (!(input instanceof Request)) {
            return Promise.reject(new TypeError('openapi-fetch always passes a Request'))
          }
          const { signal } = input
          signals.push(signal)
          return new Promise((_resolve, reject) => {
            signal.addEventListener('abort', () =>
              reject(new DOMException('Aborted', 'AbortError')),
            )
          })
        }),
      )
      const client = createTestQueryClient()

      const { result, unmount } = renderHookWithClient(useLimits, client)
      await waitFor(() => expect(result.current.fetchStatus).toBe('fetching'))
      if (how === 'unmount') {
        unmount()
      } else {
        await client.cancelQueries()
      }

      await waitFor(() => expect(signals[0]?.aborted).toBe(true))
      const state = client.getQueryState(['get', '/api/v1/limits'])
      expect(state?.status).not.toBe('error')
      expect(state?.error).toBeNull()
    },
  )
})

describe('api', () => {
  it('leaves a 204 without a body a success', async () => {
    stubApi({ '/api/v1/limits': () => new Response(null, { status: 204 }) })

    const { error, response } = await api.GET('/api/v1/limits')

    expect(error).toBeUndefined()
    expect(response.status).toBe(204)
  })

  it('leaves a successful binary body untouched', async () => {
    stubApi({
      '/api/v1/limits': () =>
        new Response(new Uint8Array([1, 2, 3]), {
          headers: { 'Content-Type': 'application/octet-stream' },
        }),
    })

    const { data, error } = await api.GET('/api/v1/limits', { parseAs: 'arrayBuffer' })

    expect(error).toBeUndefined()
    expect([...new Uint8Array(data ?? new ArrayBuffer(0))]).toEqual([1, 2, 3])
  })

  it.each([
    [404, 'invalid_request'],
    [413, 'input_too_large'],
    [500, 'internal_error'],
    [502, 'service_unavailable'],
    [503, 'service_unavailable'],
    [504, 'timeout'],
  ])('maps an HTML %i page to %s', async (status, code) => {
    stubApi({ '/api/v1/limits': () => htmlPage(status) })

    const { error } = await api.GET('/api/v1/limits')

    expect(error?.errors[0]?.code).toBe(code)
  })

  it('returns the synthesized error body instead of throwing', async () => {
    stubApi({ '/api/v1/limits': () => htmlPage(502) })

    const { data, error } = await api.GET('/api/v1/limits')

    expect(data).toBeUndefined()
    expect(error).toEqual(
      errorBody('service_unavailable', 502, 'The server answered with an error page (502).'),
    )
  })

  it('keeps an aborted request a rejection', async () => {
    stubApi({
      '/api/v1/limits': () => Promise.reject(new DOMException('Aborted', 'AbortError')),
    })
    const controller = new AbortController()
    controller.abort()

    await expect(api.GET('/api/v1/limits', { signal: controller.signal })).rejects.toMatchObject({
      name: 'AbortError',
    })
  })
})
