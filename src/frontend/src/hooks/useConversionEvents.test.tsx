import { useQuery } from '@tanstack/react-query'
import { act, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { sessionQuery } from '@/lib/api/session'
import { refreshUsage, usageQuery } from '@/lib/api/usage'
import { conversionOut } from '@/test/conversionOut'
import { FakeEventSource } from '@/test/fakeEventSource'
import { createTestQueryClient, renderHookWithClient } from '@/test/queryClient'
import { errorBody, requestsTo, stubApi } from '@/test/stubApi'
import { useConversion } from './useConversion'
import { useConversionEvents } from './useConversionEvents'

const sessionOut = {
  expires_at: '2026-12-24T00:00:00Z',
  storage_used: 0,
  active_conversions: 0,
}
const result = { file_id: 'r1', href: '/api/v1/files/r1' }

function useWatched() {
  useConversionEvents()
  return useConversion('c1')
}

function useWatchedWithUsage() {
  useQuery(usageQuery(true))
  return useWatched()
}

async function renderWithStream(
  client = createTestQueryClient(),
  routes: Parameters<typeof stubApi>[0] = {},
) {
  const fetchMock = stubApi({ '/api/v1/session': () => Response.json(sessionOut), ...routes })
  const rendered = renderHookWithClient(useWatched, client)
  await waitFor(() => expect(FakeEventSource.instances).toHaveLength(1))
  const [stream] = FakeEventSource.instances
  if (!stream) {
    throw new Error('No stream opened')
  }
  return { ...rendered, stream, fetchMock }
}

/** Answers each poll of `c1` with the next of `answers`, repeating the last one. */
function polls(...answers: (() => Response)[]) {
  let calls = 0
  return {
    '/api/v1/conversions/c1': () => {
      const answer = answers[Math.min(calls, answers.length - 1)]
      calls += 1
      return answer ? answer() : new Response(null, { status: 404 })
    },
  }
}

const json =
  (body: unknown, status = 200) =>
  () =>
    Response.json(body, { status })
const notFound = errorBody('not_found', 404, 'Conversion not found.')
const rateLimited = errorBody('rate_limited', 429, 'Too many requests.')

describe('useConversionEvents', () => {
  it('waits for the session before opening the stream', async () => {
    const fetchMock = stubApi({})

    renderHookWithClient(useWatched)

    await waitFor(() => expect(fetchMock).toHaveBeenCalled())
    expect(FakeEventSource.instances).toEqual([])
  })

  it('opens /api/v1/events once the session exists', async () => {
    const { stream } = await renderWithStream()

    expect(new URL(stream.url, 'http://localhost').pathname).toBe('/api/v1/events')
  })

  it('shows a conversion from the snapshot', async () => {
    const { result: hook, stream } = await renderWithStream()

    act(() =>
      stream.emit('snapshot', {
        items: [
          {
            id: 'c1',
            status: 'in_progress',
            cancel_requested: false,
            progress: { stage: 'converting', step: null, percent: 40 },
            queue: { name: 'fast', position: null },
            result: null,
            errors: [],
          },
        ],
      }),
    )

    await waitFor(() => expect(hook.current.state).toEqual({ status: 'running', percent: 40 }))
  })

  it('follows progress and done events', async () => {
    const { result: hook, stream } = await renderWithStream()
    const progress = { conversion_id: 'c1', step: null }

    act(() =>
      stream.emit('progress', { ...progress, stage: 'queued', percent: null, queue_position: 1 }),
    )
    await waitFor(() =>
      expect(hook.current.state).toEqual({ status: 'queued', position: 1, estimatedStart: null }),
    )

    act(() =>
      stream.emit('progress', {
        ...progress,
        stage: 'converting',
        percent: 70,
        queue_position: null,
      }),
    )
    await waitFor(() => expect(hook.current.state).toEqual({ status: 'running', percent: 70 }))

    act(() => stream.emit('done', { conversion_id: 'c1', status: 'succeeded', result, errors: [] }))
    await waitFor(() => expect(hook.current.state).toEqual({ status: 'done', resultFileId: 'r1' }))
  })

  it('applies an event that arrives before any snapshot', async () => {
    const { result: hook, stream } = await renderWithStream()

    act(() =>
      stream.emit('done', { conversion_id: 'c1', status: 'cancelled', result: null, errors: [] }),
    )

    await waitFor(() => expect(hook.current.state).toEqual({ status: 'cancelled' }))
  })

  it('closes the stream on unmount', async () => {
    const { unmount, stream } = await renderWithStream()

    unmount()

    expect(stream.close).toHaveBeenCalledOnce()
  })

  it('reopens the stream in a renewed session', async () => {
    const client = createTestQueryClient()
    const { stream } = await renderWithStream(client)

    act(() => {
      client.setQueryData(sessionQuery.queryKey, sessionOut, { updatedAt: Date.now() + 1000 })
    })

    await waitFor(() => expect(FakeEventSource.instances).toHaveLength(2))
    expect(stream.close).toHaveBeenCalledOnce()
  })
})

describe('useConversion cancel', () => {
  it('cancels through the API and shows a running conversion as cancelling', async () => {
    const { result: hook, fetchMock } = await renderWithStream(createTestQueryClient(), {
      '/api/v1/conversions/c1': () =>
        Response.json(conversionOut({ status: 'in_progress', cancel_requested: true }), {
          status: 202,
        }),
    })

    act(() => hook.current.cancel())

    await waitFor(() => expect(hook.current.state).toEqual({ status: 'cancelling' }))
    const [request] = fetchMock.mock.calls
      .map(([input]) => input)
      .filter((input) => input instanceof Request && input.url.endsWith('/api/v1/conversions/c1'))
    expect(request).toBeInstanceOf(Request)
    expect(request instanceof Request && request.method).toBe('DELETE')
  })

  it('keeps a requested cancel through the progress that arrives before the worker stops', async () => {
    const { result: hook, stream } = await renderWithStream(createTestQueryClient(), {
      '/api/v1/conversions/c1': () =>
        Response.json(conversionOut({ status: 'in_progress', cancel_requested: true }), {
          status: 202,
        }),
    })
    act(() => hook.current.cancel())
    await waitFor(() => expect(hook.current.state).toEqual({ status: 'cancelling' }))

    act(() =>
      stream.emit('progress', {
        conversion_id: 'c1',
        stage: 'converting',
        step: null,
        percent: 36,
        queue_position: null,
      }),
    )
    // Observers hear of a cache write on the next macrotask.
    await act(() => new Promise((resolve) => setTimeout(resolve, 10)))

    expect(hook.current.state).toEqual({ status: 'cancelling' })
  })

  it('shows a queued conversion as cancelled at once', async () => {
    const { result: hook } = await renderWithStream(createTestQueryClient(), {
      '/api/v1/conversions/c1': () => Response.json(conversionOut({ status: 'cancelled' })),
    })

    act(() => hook.current.cancel())

    await waitFor(() => expect(hook.current.state).toEqual({ status: 'cancelled' }))
  })
})

describe('useConversion cancel failures', () => {
  it('shows a conversion the API no longer has as failed', async () => {
    const { result: hook } = await renderWithStream(createTestQueryClient(), {
      '/api/v1/conversions/c1': json(notFound, 404),
    })

    act(() => hook.current.cancel())

    await waitFor(() =>
      expect(hook.current.state).toEqual({ status: 'failed', message: 'Conversion not found.' }),
    )
    expect(hook.current.cancelError).toBeNull()
  })

  it('reports a cancel the API refused for now and keeps the state', async () => {
    const { result: hook, stream } = await renderWithStream(createTestQueryClient(), {
      '/api/v1/conversions/c1': json(rateLimited, 429),
    })
    act(() =>
      stream.emit('progress', {
        conversion_id: 'c1',
        stage: 'converting',
        step: null,
        percent: 40,
        queue_position: null,
      }),
    )
    await waitFor(() => expect(hook.current.state).toEqual({ status: 'running', percent: 40 }))

    act(() => hook.current.cancel())

    await waitFor(() => expect(hook.current.cancelError).toBe('Too many requests.'))
    expect(hook.current.state).toEqual({ status: 'running', percent: 40 })
  })
})

describe('useConversion polling', () => {
  afterEach(() => {
    vi.useRealTimers()
  })

  const running = conversionOut({
    status: 'in_progress',
    progress: { stage: 'converting', step: null, percent: 40 },
  })
  const succeeded = conversionOut({ status: 'succeeded', result })

  it('does not poll while the stream is open', async () => {
    const {
      result: hook,
      stream,
      fetchMock,
    } = await renderWithStream(createTestQueryClient(), polls(json(running)))

    act(() =>
      stream.emit('progress', {
        conversion_id: 'c1',
        stage: 'queued',
        step: null,
        percent: null,
        queue_position: 1,
      }),
    )

    await waitFor(() =>
      expect(hook.current.state).toEqual({ status: 'queued', position: 1, estimatedStart: null }),
    )
    expect(requestsTo(fetchMock, '/api/v1/conversions/c1')).toEqual([])
  })

  it('polls the status endpoint every second once the stream closes', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    const { result: hook, stream } = await renderWithStream(
      createTestQueryClient(),
      polls(json(running), json(succeeded)),
    )

    act(() => stream.fail())

    await waitFor(() => expect(hook.current.state).toEqual({ status: 'running', percent: 40 }))
    await act(() => vi.advanceTimersByTimeAsync(1000))
    await waitFor(() => expect(hook.current.state).toEqual({ status: 'done', resultFileId: 'r1' }))
  })

  it('stops polling once the conversion finished', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    const {
      result: hook,
      stream,
      fetchMock,
    } = await renderWithStream(createTestQueryClient(), polls(json(succeeded)))

    act(() => stream.fail())
    await waitFor(() => expect(hook.current.state).toEqual({ status: 'done', resultFileId: 'r1' }))
    await act(() => vi.advanceTimersByTimeAsync(5000))

    expect(requestsTo(fetchMock, '/api/v1/conversions/c1')).toHaveLength(1)
  })

  it('shows a conversion the API no longer has as failed and stops polling', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    const {
      result: hook,
      stream,
      fetchMock,
    } = await renderWithStream(createTestQueryClient(), polls(json(notFound, 404)))

    act(() => stream.fail())
    await waitFor(() =>
      expect(hook.current.state).toEqual({ status: 'failed', message: 'Conversion not found.' }),
    )
    await act(() => vi.advanceTimersByTimeAsync(5000))

    expect(requestsTo(fetchMock, '/api/v1/conversions/c1')).toHaveLength(1)
  })

  it.each([
    ['a server error', json(errorBody('internal_error', 500, 'Boom'), 500)],
    ['a rate limit', json(rateLimited, 429)],
  ])('keeps polling through %s', async (_, failure) => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    const {
      result: hook,
      stream,
      fetchMock,
    } = await renderWithStream(createTestQueryClient(), polls(failure, json(running)))

    act(() => stream.fail())
    await waitFor(() => expect(requestsTo(fetchMock, '/api/v1/conversions/c1')).toHaveLength(1))
    await act(() => vi.advanceTimersByTimeAsync(1000))

    await waitFor(() => expect(hook.current.state).toEqual({ status: 'running', percent: 40 }))
  })

  it('stops polling once a renewed session opens a new stream', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    const client = createTestQueryClient()
    const { stream, fetchMock } = await renderWithStream(client, polls(json(running)))

    act(() => stream.fail())
    await waitFor(() => expect(requestsTo(fetchMock, '/api/v1/conversions/c1')).toHaveLength(1))
    act(() => {
      client.setQueryData(sessionQuery.queryKey, sessionOut, { updatedAt: Date.now() + 1000 })
    })
    await waitFor(() => expect(FakeEventSource.instances).toHaveLength(2))
    act(() => FakeEventSource.instances[1]?.open())
    await act(() => vi.advanceTimersByTimeAsync(5000))

    expect(requestsTo(fetchMock, '/api/v1/conversions/c1')).toHaveLength(1)
  })
})

describe('useConversionEvents after an outage', () => {
  afterEach(() => {
    vi.useRealTimers()
  })

  const streamStatus = (client: ReturnType<typeof createTestQueryClient>) =>
    client.getQueryData(['events', 'stream'])

  it('reopens a closed stream after a second and counts it open once it connects', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    const client = createTestQueryClient()
    const { stream } = await renderWithStream(client)
    act(() => stream.open())

    act(() => stream.fail())
    expect(streamStatus(client)).toBe('closed')
    await act(() => vi.advanceTimersByTimeAsync(1000))

    expect(FakeEventSource.instances).toHaveLength(2)
    expect(streamStatus(client)).toBe('closed')
    act(() => FakeEventSource.instances[1]?.open())
    expect(streamStatus(client)).toBe('open')
  })

  it('waits twice as long after each failed reopen, at most 30 s', async () => {
    const { stream } = await renderWithStream()
    // Without `shouldAdvanceTime`, so the wall clock never moves a timer past the 1 ms checks.
    vi.useFakeTimers()
    act(() => stream.fail())

    for (const delay of [1000, 2000, 4000, 8000, 16_000, 30_000, 30_000]) {
      const opened = FakeEventSource.instances.length
      await act(() => vi.advanceTimersByTimeAsync(delay - 1))
      expect(FakeEventSource.instances).toHaveLength(opened)
      await act(() => vi.advanceTimersByTimeAsync(1))
      expect(FakeEventSource.instances).toHaveLength(opened + 1)
      act(() => FakeEventSource.instances.at(-1)?.fail())
    }
  })

  it('starts from a second again once a reopened stream connected', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    const { stream } = await renderWithStream()
    act(() => stream.fail())
    await act(() => vi.advanceTimersByTimeAsync(1000))
    act(() => FakeEventSource.instances[1]?.fail())
    await act(() => vi.advanceTimersByTimeAsync(2000))

    act(() => FakeEventSource.instances[2]?.open())
    act(() => FakeEventSource.instances[2]?.fail())
    await act(() => vi.advanceTimersByTimeAsync(1000))

    expect(FakeEventSource.instances).toHaveLength(4)
  })

  it('opens nothing after unmount while waiting to reopen', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    const { stream, unmount } = await renderWithStream()
    act(() => stream.fail())

    unmount()
    await act(() => vi.advanceTimersByTimeAsync(60_000))

    expect(FakeEventSource.instances).toHaveLength(1)
  })
})

describe('useConversionEvents and usage', () => {
  async function renderWithUsage(client = createTestQueryClient()) {
    const fetchMock = stubApi({ '/api/v1/session': () => Response.json(sessionOut) })
    renderHookWithClient(useWatchedWithUsage, client)
    await waitFor(() => expect(FakeEventSource.instances).toHaveLength(1))
    await waitFor(() =>
      expect(client.getQueryState(usageQuery(true).queryKey)?.status).toBe('success'),
    )
    const [stream] = FakeEventSource.instances
    if (!stream) {
      throw new Error('No stream opened')
    }
    // Counted from here: withSession also asks the app's own client for the session once.
    const before = requestsTo(fetchMock, '/api/v1/session').length
    const sessionRequestsSince = () => requestsTo(fetchMock, '/api/v1/session').length - before
    return { stream, sessionRequestsSince }
  }

  it('refreshes usage on done', async () => {
    const { stream, sessionRequestsSince } = await renderWithUsage()

    act(() => stream.emit('done', { conversion_id: 'c1', status: 'succeeded', result, errors: [] }))

    await waitFor(() => expect(sessionRequestsSince()).toBe(1))
  })

  it('refreshing usage keeps the stream open', async () => {
    const client = createTestQueryClient()
    const { stream, sessionRequestsSince } = await renderWithUsage(client)

    await act(() => refreshUsage(client))

    expect(sessionRequestsSince()).toBe(1)
    expect(FakeEventSource.instances).toEqual([stream])
    expect(stream.close).not.toHaveBeenCalled()
  })

  it('refreshes usage on a snapshot', async () => {
    const { stream, sessionRequestsSince } = await renderWithUsage()

    act(() => stream.emit('snapshot', { items: [] }))

    await waitFor(() => expect(sessionRequestsSince()).toBe(1))
  })
})
