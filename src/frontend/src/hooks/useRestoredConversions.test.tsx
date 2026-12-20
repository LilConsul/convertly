import { act, waitFor } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { conversionOut } from '@/test/conversionOut'
import { FakeEventSource } from '@/test/fakeEventSource'
import { renderHookWithClient } from '@/test/queryClient'
import { requestsTo, stubApi } from '@/test/stubApi'
import { useConversionEvents } from './useConversionEvents'
import { useRestoredConversions } from './useRestoredConversions'

const sessionOut = { expires_at: '2026-12-24T00:00:00Z', storage_used: 0, active_conversions: 0 }
const fileOut = {
  id: 'f1',
  name: 'photo.png',
  format: 'png',
  category: 'image',
  size: 168,
  sha256: 'ab',
  created_at: '2026-12-17T10:00:00Z',
  expires_at: '2026-12-18T10:00:00Z',
}

function useRestored() {
  useConversionEvents()
  return useRestoredConversions()
}

async function renderWithStream(files: () => Response) {
  const fetchMock = stubApi({
    '/api/v1/session': () => Response.json(sessionOut),
    '/api/v1/files': files,
  })
  const rendered = renderHookWithClient(useRestored)
  await waitFor(() => expect(FakeEventSource.instances).toHaveLength(1))
  const [stream] = FakeEventSource.instances
  if (!stream) {
    throw new Error('No stream opened')
  }
  return { ...rendered, stream, fetchMock }
}

const page = (items: unknown[]) => () => Response.json({ items, next: null, prev: null })

describe('useRestoredConversions', () => {
  it('lists nothing before the snapshot', async () => {
    const { result, fetchMock } = await renderWithStream(page([fileOut]))

    expect(result.current).toEqual([])
    expect(requestsTo(fetchMock, '/api/v1/files')).toEqual([])
  })

  it('lists the snapshot’s conversions with their source file’s name', async () => {
    const { result, stream, fetchMock } = await renderWithStream(page([fileOut]))

    act(() =>
      stream.emit('snapshot', {
        items: [
          conversionOut({ id: 'c1', target: 'jpg' }),
          conversionOut({ id: 'c2', source: { file_id: 'f2', format: 'png' } }),
        ],
      }),
    )

    await waitFor(() =>
      expect(result.current).toEqual([
        { conversionId: 'c1', fileId: 'f1', name: 'photo.png', target: 'jpg' },
      ]),
    )
    const [request] = fetchMock.mock.calls
      .map(([input]) => input)
      .filter((input) => input instanceof Request && input.url.includes('/api/v1/files'))
    expect(request instanceof Request && new URL(request.url).searchParams.getAll('id')).toEqual([
      'f1',
      'f2',
    ])
  })

  it('lists nothing for an empty snapshot', async () => {
    const { result, stream, fetchMock } = await renderWithStream(page([fileOut]))

    act(() => stream.emit('snapshot', { items: [] }))

    await waitFor(() => expect(result.current).toEqual([]))
    expect(requestsTo(fetchMock, '/api/v1/files')).toEqual([])
  })

  it('lists nothing when none of the source files is left', async () => {
    const { result, stream, fetchMock } = await renderWithStream(
      () => new Response(null, { status: 404 }),
    )

    act(() => stream.emit('snapshot', { items: [conversionOut()] }))

    await waitFor(() => expect(requestsTo(fetchMock, '/api/v1/files')).toHaveLength(1))
    expect(result.current).toEqual([])
  })
})
