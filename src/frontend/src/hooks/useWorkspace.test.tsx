import { type QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, renderHook, waitFor } from '@testing-library/react'
import type { ReactNode } from 'react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { useRestoredConversions } from '@/hooks/useRestoredConversions'
import { useWorkspace, WorkspaceProvider } from '@/hooks/useWorkspace'
import { AppContextProvider, useAppContext } from '@/lib/api/AppContext'
import { usageQuery } from '@/lib/api/usage'
import { conversionQuery } from '@/lib/converter/conversionState'
import { startConversion } from '@/lib/converter/startConversion'
import type { RestoredConversion } from '@/lib/converter/types'
import { conversionOut } from '@/test/conversionOut'
import { optionInfo } from '@/test/formatsOut'
import { createTestQueryClient } from '@/test/queryClient'
import { errorBody, requestedPaths, stubApi } from '@/test/stubApi'

vi.mock('@/lib/converter/startConversion', () => ({ startConversion: vi.fn() }))
vi.mock('@/hooks/useRestoredConversions', () => ({ useRestoredConversions: vi.fn() }))

const target = (format: string) => ({
  format,
  available: true,
  converter: 'pillow',
  label: format,
  reason: null,
})
const row = (format: string, extension: string, targets: string[]) => ({
  format,
  extensions: [extension],
  aliases: [],
  category: 'image',
  label: format,
  mime: `image/${format}`,
  targets: targets.map(target),
})

let queryClient: QueryClient

function wrapper({ children }: { children: ReactNode }) {
  return (
    <QueryClientProvider client={queryClient}>
      <AppContextProvider>
        <WorkspaceProvider>{children}</WorkspaceProvider>
      </AppContextProvider>
    </QueryClientProvider>
  )
}

// The formats must have loaded before `convertible` can count anything, and the limits settled
// before a start can be held back.
async function renderWorkspace() {
  const rendered = renderHook(
    () => [useWorkspace(), useAppContext().formats, useAppContext().limits] as const,
    { wrapper },
  )
  await waitFor(() => expect(rendered.result.current[1].isSuccess).toBe(true))
  await waitFor(() => expect(rendered.result.current[2].isPending).toBe(false))
  return rendered
}

let restored: RestoredConversion[] = []
let fetchMock: ReturnType<typeof stubApi>
let maxActive: number | undefined
let fileDelete: () => Response
let cancelAnswer: ReturnType<typeof conversionOut>
const inUse = errorBody('file_in_use', 409, 'A conversion still uses this file; retry later.')

/** Paths of every DELETE sent, in call order. */
const deletedPaths = () =>
  fetchMock.mock.calls.flatMap(([input]) =>
    input instanceof Request && input.method === 'DELETE' ? [new URL(input.url).pathname] : [],
  )

afterEach(() => {
  vi.useRealTimers()
})

beforeEach(() => {
  queryClient = createTestQueryClient()
  restored = []
  maxActive = undefined
  fileDelete = () => new Response(null, { status: 204 })
  cancelAnswer = conversionOut({ id: 'c1', status: 'cancelled' })
  vi.mocked(useRestoredConversions).mockImplementation(() => restored)
  vi.mocked(startConversion).mockImplementation(() => new Promise(() => undefined))
  fetchMock = stubApi({
    '/api/v1/files/f1': () => fileDelete(),
    '/api/v1/files/r1': () => new Response(null, { status: 204 }),
    '/api/v1/formats': () =>
      Response.json({
        formats: [
          row('png', '.png', ['jpg', 'webp']),
          row('jpg', '.jpg', ['png', 'webp']),
          row('webp', '.webp', ['jpg']),
        ],
        converters: [
          {
            name: 'pillow',
            label: 'Pillow',
            categories: ['image'],
            options: [
              optionInfo({ name: 'quality', type: 'integer' }),
              optionInfo({ name: 'mode', type: 'choice' }),
            ],
          },
        ],
      }),
    '/api/v1/limits': () =>
      maxActive === undefined
        ? new Response(null, { status: 404 })
        : Response.json({ max_active_conversions: maxActive }),
    '/api/v1/conversions/c1': () => Response.json(cancelAnswer),
  })
})

const LATER = '2999-01-01T00:00:00Z'
const EARLIER = '2000-01-01T00:00:00Z'

async function uploadedItem(format = 'jpg', targets = ['png'], expiresAt = LATER) {
  const rendered = await renderWorkspace()
  act(() => rendered.result.current[0].add([new File(['x'], 'a.jpg')]))
  const key = rendered.result.current[0].items[0]?.key ?? ''
  act(() => rendered.result.current[0].setTargets(key, targets))
  act(() => rendered.result.current[0].setUploaded(key, { fileId: 'f1', format, expiresAt }))
  return { ...rendered, key, workspace: () => rendered.result.current[0] }
}

const startedTargets = () => vi.mocked(startConversion).mock.calls.map(([input]) => input.target)
const startedOptions = () =>
  vi.mocked(startConversion).mock.calls.map(([input]) => [input.target, input.options])

const QUALITY_TOO_HIGH = '`options.quality`: Input should be less than or equal to 100.'
const invalidQuality = {
  ...errorBody('invalid_options', 400, QUALITY_TOO_HIGH),
  errors: [
    {
      code: 'invalid_options' as const,
      message: QUALITY_TOO_HIGH,
      more_info: '',
      target: { type: 'field' as const, name: 'options.quality' },
    },
  ],
}

describe('useWorkspace', () => {
  it('does not count or start picks once the upload expired', async () => {
    const { workspace } = await uploadedItem('jpg', ['png'], EARLIER)

    expect(workspace().convertible).toBe(0)
    await act(async () => workspace().convert())
    expect(startConversion).not.toHaveBeenCalled()
  })

  it('keeps a retried conversion waiting until the file is uploaded again', async () => {
    vi.mocked(startConversion).mockResolvedValueOnce('c1').mockResolvedValueOnce('c2')
    const { workspace, key } = await uploadedItem()
    await act(async () => workspace().convert())
    act(() => workspace().setUploaded(key, { fileId: 'f1', format: 'jpg', expiresAt: EARLIER }))

    await act(async () => workspace().retry(key, workspace().items[0]?.conversions[0]?.key ?? ''))
    expect(startConversion).toHaveBeenCalledOnce()

    await act(async () =>
      workspace().setUploaded(key, { fileId: 'f2', format: 'jpg', expiresAt: LATER }),
    )
    expect(startConversion).toHaveBeenCalledTimes(2)
    expect(startConversion).toHaveBeenLastCalledWith(
      expect.objectContaining({ fileId: 'f2', target: 'png' }),
    )
  })

  it('puts a start the API answers not_found back to waiting and marks the source gone', async () => {
    vi.mocked(startConversion)
      .mockRejectedValueOnce(errorBody('not_found', 404, 'Not found.'))
      .mockResolvedValueOnce('c2')
    const { workspace, key } = await uploadedItem()

    await act(async () => workspace().convert())
    expect(workspace().items[0]?.sourceGone).toBe(true)
    expect(workspace().items[0]?.conversions[0]).toMatchObject({ waiting: true, error: null })
    expect(startConversion).toHaveBeenCalledOnce()

    await act(async () =>
      workspace().setUploaded(key, { fileId: 'f2', format: 'jpg', expiresAt: LATER }),
    )
    expect(workspace().items[0]?.sourceGone).toBe(false)
    expect(startConversion).toHaveBeenCalledTimes(2)
  })

  it('adds one empty item per file', async () => {
    const { result } = await renderWorkspace()
    act(() => result.current[0].add([new File(['x'], 'a.png'), new File(['y'], 'b.jpg')]))

    expect(result.current[0].items).toMatchObject([
      { name: 'a.png', uploaded: null, restoredFileId: null, targets: [], conversions: [] },
      { name: 'b.jpg', uploaded: null, restoredFileId: null, targets: [], conversions: [] },
    ])
    expect(result.current[0].items[0]?.file?.name).toBe('a.png')
  })

  it('counts an item as convertible only once it is uploaded and has a target', async () => {
    const { result } = await renderWorkspace()
    act(() => result.current[0].add([new File(['x'], 'a.jpg')]))
    const key = result.current[0].items[0]?.key ?? ''
    act(() => result.current[0].setTargets(key, ['png']))
    expect(result.current[0].convertible).toBe(0)

    act(() => result.current[0].setUploaded(key, { fileId: 'f1', format: 'jpg', expiresAt: LATER }))
    expect(result.current[0].convertible).toBe(1)
  })

  it('counts every pending pair across files', async () => {
    const { result } = await renderWorkspace()
    act(() => result.current[0].add([new File(['x'], 'a.jpg'), new File(['y'], 'b.png')]))
    const [a, b] = result.current[0].items.map((item) => item.key)
    act(() => {
      result.current[0].setTargets(a ?? '', ['png', 'webp'])
      result.current[0].setTargets(b ?? '', ['jpg'])
      result.current[0].setUploaded(a ?? '', { fileId: 'f1', format: 'jpg', expiresAt: LATER })
      result.current[0].setUploaded(b ?? '', { fileId: 'f2', format: 'png', expiresAt: LATER })
    })

    expect(result.current[0].convertible).toBe(3)
  })

  it('does not convert a target the detected format cannot produce', async () => {
    const { workspace } = await uploadedItem('webp')
    expect(workspace().convertible).toBe(0)

    await act(async () => workspace().convert())
    expect(startConversion).not.toHaveBeenCalled()
  })

  it('skips a pick the detected format cannot produce and starts the rest', async () => {
    const { workspace } = await uploadedItem('webp', ['png', 'jpg'])
    expect(workspace().convertible).toBe(1)

    await act(async () => workspace().convert())
    expect(startedTargets()).toEqual(['jpg'])
    expect(workspace().items[0]?.conversions.map((conversion) => conversion.target)).toEqual([
      'jpg',
    ])
  })

  it('starts one conversion per picked format, each with its own idempotency key', async () => {
    vi.mocked(startConversion).mockResolvedValueOnce('c1').mockResolvedValueOnce('c2')
    const { workspace } = await uploadedItem('jpg', ['webp', 'png'])

    await act(async () => workspace().convert())

    expect(startedTargets()).toEqual(['webp', 'png'])
    const keys = vi.mocked(startConversion).mock.calls.map(([input]) => input.idempotencyKey)
    expect(new Set(keys).size).toBe(2)
    await waitFor(() =>
      expect(workspace().items[0]).toMatchObject({
        targets: [],
        conversions: [
          { target: 'webp', id: 'c1', error: null },
          { target: 'png', id: 'c2', error: null },
        ],
      }),
    )
  })

  it('starts each convertible item and binds the id it gets back', async () => {
    let resolve: (id: string) => void = () => undefined
    vi.mocked(startConversion).mockImplementation(
      () =>
        new Promise((settle) => {
          resolve = settle
        }),
    )
    const { workspace } = await uploadedItem()

    await act(async () => workspace().convert())
    expect(startConversion).toHaveBeenCalledExactlyOnceWith(
      expect.objectContaining({ fileId: 'f1', target: 'png' }),
    )
    expect(workspace().items[0]).toMatchObject({
      targets: [],
      conversions: [{ target: 'png', id: null, error: null }],
    })

    await act(async () => resolve('c1'))
    expect(workspace().items[0]?.conversions[0]?.id).toBe('c1')
  })

  it('starts an item once when convert is called twice', async () => {
    const { workspace } = await uploadedItem()
    await act(async () => workspace().convert())
    await act(async () => workspace().convert())
    expect(startConversion).toHaveBeenCalledOnce()
  })

  it('adds a later pick next to the started formats without uploading again', async () => {
    vi.mocked(startConversion).mockResolvedValueOnce('c1').mockResolvedValueOnce('c2')
    const { workspace, key } = await uploadedItem('jpg', ['webp'])
    await act(async () => workspace().convert())

    act(() => workspace().setTargets(key, ['png']))
    await act(async () => workspace().convert())

    expect(startedTargets()).toEqual(['webp', 'png'])
    expect(workspace().items[0]?.conversions.map((conversion) => conversion.target)).toEqual([
      'webp',
      'png',
    ])
    expect(requestedPaths(fetchMock)).not.toContain('/api/v1/files')
  })

  it('keeps a failed start as the error and retries it with the same target', async () => {
    vi.mocked(startConversion).mockRejectedValueOnce(errorBody('unsupported', 400, 'Boom'))
    const { workspace, key } = await uploadedItem()

    await act(async () => workspace().convert())
    const conversion = workspace().items[0]?.conversions[0]
    expect(conversion?.error).toBe('Boom')

    await act(async () => workspace().retry(key, conversion?.key ?? ''))
    expect(startConversion).toHaveBeenLastCalledWith(
      expect.objectContaining({ fileId: 'f1', target: 'png' }),
    )
    expect(workspace().items[0]?.conversions).toEqual([
      {
        key: conversion?.key,
        target: 'png',
        id: null,
        waiting: false,
        error: null,
        options: {},
        optionErrors: null,
      },
    ])
  })

  it('retries one conversion in place with a new key and leaves the others', async () => {
    vi.mocked(startConversion)
      .mockResolvedValueOnce('c1')
      .mockRejectedValueOnce(errorBody('unsupported', 400, 'Boom'))
      .mockResolvedValueOnce('c3')
    const { workspace, key } = await uploadedItem('jpg', ['webp', 'png'])
    await act(async () => workspace().convert())
    const failed = workspace().items[0]?.conversions[1]
    expect(failed?.error).toBe('Boom')

    await act(async () => workspace().retry(key, failed?.key ?? ''))

    expect(startedTargets()).toEqual(['webp', 'png', 'png'])
    const keys = vi.mocked(startConversion).mock.calls.map(([input]) => input.idempotencyKey)
    expect(keys[2]).not.toBe(keys[1])
    expect(workspace().items[0]?.conversions).toMatchObject([
      { target: 'webp', id: 'c1', error: null },
      { key: failed?.key, target: 'png', id: 'c3', error: null },
    ])
  })

  it('gives each start its own idempotency key', async () => {
    vi.mocked(startConversion).mockRejectedValueOnce(errorBody('unsupported', 400, 'Boom'))
    const { workspace, key } = await uploadedItem()

    await act(async () => workspace().convert())
    await act(async () => workspace().retry(key, workspace().items[0]?.conversions[0]?.key ?? ''))

    const keys = vi.mocked(startConversion).mock.calls.map(([input]) => input.idempotencyKey)
    expect(keys).toHaveLength(2)
    expect(new Set(keys).size).toBe(2)
  })

  it('retries a start the server could not answer with the same key', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    vi.mocked(startConversion)
      .mockRejectedValueOnce(errorBody('service_unavailable', 503, 'Could not reach the server.'))
      .mockResolvedValueOnce('c1')
    const { workspace } = await uploadedItem()

    await act(async () => workspace().convert())
    await act(() => vi.advanceTimersByTimeAsync(1000))
    vi.useRealTimers()

    const keys = vi.mocked(startConversion).mock.calls.map(([input]) => input.idempotencyKey)
    expect(keys).toHaveLength(2)
    expect(keys[0]).toBe(keys[1])
    await waitFor(() => expect(workspace().items[0]?.conversions[0]?.id).toBe('c1'))
  })

  it('does not retry a start the server refused', async () => {
    vi.mocked(startConversion).mockRejectedValueOnce(
      errorBody('unsupported', 400, 'This conversion is not supported.'),
    )
    const { workspace } = await uploadedItem()

    await act(async () => workspace().convert())

    expect(startConversion).toHaveBeenCalledOnce()
    await waitFor(() =>
      expect(workspace().items[0]?.conversions[0]?.error).toBe('This conversion is not supported.'),
    )
  })

  it('sends each picked format with its own options', async () => {
    const { workspace, key } = await uploadedItem('jpg', ['png', 'webp'])

    act(() => workspace().setTargetOptions(key, 'png', { quality: 80 }))
    await act(async () => workspace().convert())

    expect(startedOptions()).toEqual([
      ['png', { quality: 80 }],
      ['webp', {}],
    ])
    expect(workspace().items[0]?.targetOptions).toEqual({})
  })

  it('forgets the options of a format whose pick is removed', async () => {
    const { workspace, key } = await uploadedItem('jpg', ['png', 'webp'])
    act(() => workspace().setTargetOptions(key, 'webp', { mode: 'lossless' }))
    act(() => workspace().setTargetOptions(key, 'png', { quality: 80 }))

    act(() => workspace().setTargets(key, ['png']))
    act(() => workspace().setTargets(key, ['png', 'webp']))
    await act(async () => workspace().convert())

    expect(startedOptions()).toEqual([
      ['png', { quality: 80 }],
      ['webp', {}],
    ])
  })

  it('keeps the field errors of a start refused for invalid options', async () => {
    vi.mocked(startConversion).mockRejectedValueOnce(invalidQuality)
    const { workspace, key } = await uploadedItem()

    act(() => workspace().setTargetOptions(key, 'png', { quality: 150 }))
    await act(async () => workspace().convert())

    await waitFor(() =>
      expect(workspace().items[0]?.conversions[0]).toMatchObject({
        error: 'Check the options below.',
        options: { quality: 150 },
        optionErrors: { quality: QUALITY_TOO_HIGH },
      }),
    )
  })

  it('sends only the options the converter of the detected format takes', async () => {
    const { workspace, key } = await uploadedItem()

    act(() => workspace().setTargetOptions(key, 'png', { quality: 80, resize: '10x10' }))
    await act(async () => workspace().convert())

    expect(startedOptions()).toEqual([['png', { quality: 80 }]])
  })

  it('keeps no field errors when an options refusal names no field', async () => {
    vi.mocked(startConversion).mockRejectedValueOnce(
      errorBody('invalid_options', 400, QUALITY_TOO_HIGH),
    )
    const { workspace } = await uploadedItem()

    await act(async () => workspace().convert())

    await waitFor(() => expect(workspace().items[0]?.conversions[0]?.error).toBe(QUALITY_TOO_HIGH))
    expect(workspace().items[0]?.conversions[0]?.optionErrors).toEqual({})
  })

  it('keeps no field errors for a refusal of another kind', async () => {
    vi.mocked(startConversion).mockRejectedValueOnce(errorBody('unsupported', 400, 'Boom'))
    const { workspace } = await uploadedItem()

    await act(async () => workspace().convert())

    await waitFor(() => expect(workspace().items[0]?.conversions[0]?.error).toBe('Boom'))
    expect(workspace().items[0]?.conversions[0]?.optionErrors).toBeNull()
  })

  it('retries with the same options and a new key', async () => {
    vi.mocked(startConversion).mockRejectedValueOnce(invalidQuality)
    const { workspace, key } = await uploadedItem()
    act(() => workspace().setTargetOptions(key, 'png', { quality: 80 }))
    await act(async () => workspace().convert())
    const conversion = workspace().items[0]?.conversions[0]

    await act(async () => workspace().retry(key, conversion?.key ?? ''))

    expect(startedOptions()).toEqual([
      ['png', { quality: 80 }],
      ['png', { quality: 80 }],
    ])
    const keys = vi.mocked(startConversion).mock.calls.map(([input]) => input.idempotencyKey)
    expect(keys[1]).not.toBe(keys[0])
    expect(workspace().items[0]?.conversions[0]?.optionErrors).toBeNull()
  })

  it('retries with the options edited on the failed row', async () => {
    vi.mocked(startConversion).mockRejectedValueOnce(invalidQuality)
    const { workspace, key } = await uploadedItem()
    act(() => workspace().setTargetOptions(key, 'png', { quality: 150 }))
    await act(async () => workspace().convert())
    const conversionKey = workspace().items[0]?.conversions[0]?.key ?? ''

    act(() => workspace().setConversionOptions(key, conversionKey, { quality: 90 }))
    await act(async () => workspace().retry(key, conversionKey))

    expect(startedOptions().at(-1)).toEqual(['png', { quality: 90 }])
  })

  it('cancels only unfinished conversions when the item is removed', async () => {
    vi.mocked(startConversion).mockResolvedValueOnce('c1').mockResolvedValueOnce('c2')
    const { workspace, key } = await uploadedItem('jpg', ['webp', 'png'])
    await act(async () => workspace().convert())
    queryClient.setQueryData(conversionQuery('c1').queryKey, { status: 'running', percent: 10 })
    queryClient.setQueryData(conversionQuery('c2').queryKey, {
      status: 'done',
      resultFileId: 'r2',
    })

    act(() => workspace().remove(key))

    await waitFor(() => expect(workspace().items).toEqual([]))
    expect(deletedPaths().filter((path) => path.startsWith('/api/v1/conversions/'))).toEqual([
      '/api/v1/conversions/c1',
    ])
  })

  it('deletes the upload and its results when the item is removed', async () => {
    vi.mocked(startConversion).mockResolvedValueOnce('c1')
    const { workspace, key } = await uploadedItem()
    await act(async () => workspace().convert())
    queryClient.setQueryData(conversionQuery('c1').queryKey, { status: 'done', resultFileId: 'r1' })

    act(() => workspace().remove(key))

    await waitFor(() => expect(workspace().items).toEqual([]))
    expect(deletedPaths().toSorted()).toEqual(['/api/v1/files/f1', '/api/v1/files/r1'])
  })

  async function runningItem() {
    vi.mocked(startConversion).mockResolvedValueOnce('c1')
    const item = await uploadedItem()
    await act(async () => item.workspace().convert())
    queryClient.setQueryData(conversionQuery('c1').queryKey, { status: 'running', percent: 10 })
    cancelAnswer = conversionOut({ id: 'c1', status: 'in_progress', cancel_requested: true })
    return item
  }
  const filesDeleted = () => deletedPaths().filter((path) => path.startsWith('/api/v1/files/'))

  it('deletes the file of a running conversion only once its cancel finished', async () => {
    const { workspace, key } = await runningItem()

    act(() => workspace().remove(key))
    await waitFor(() =>
      expect(queryClient.getQueryData(conversionQuery('c1').queryKey)).toEqual({
        status: 'cancelling',
      }),
    )
    expect(filesDeleted()).toEqual([])
    act(() => queryClient.setQueryData(conversionQuery('c1').queryKey, { status: 'cancelled' }))

    await waitFor(() => expect(workspace().items).toEqual([]))
    expect(filesDeleted()).toEqual(['/api/v1/files/f1'])
  })

  it('starts nothing from a file while it is being deleted', async () => {
    const { workspace, key } = await runningItem()

    act(() => workspace().remove(key))
    expect(workspace().items[0]?.deleting).toBe(true)
    act(() => workspace().setTargets(key, ['png']))
    await act(async () => workspace().convert())

    expect(workspace().convertible).toBe(0)
    expect(startConversion).toHaveBeenCalledTimes(1)
  })

  it('tries the delete once the cancel has not finished within 10 s and keeps the refusal', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    fileDelete = () => Response.json(inUse, { status: 409 })
    const { workspace, key } = await runningItem()

    act(() => workspace().remove(key))
    await act(() => vi.advanceTimersByTimeAsync(9_000))
    expect(filesDeleted()).toEqual([])
    await act(() => vi.advanceTimersByTimeAsync(1_000))

    await waitFor(() =>
      expect(workspace().items[0]?.deleteError).toBe(
        'A conversion still uses this file; retry later.',
      ),
    )
    expect(filesDeleted()).toHaveLength(1)
    expect(workspace().items[0]?.deleting).toBe(false)
  })

  it('does not retry a delete refused for another reason', async () => {
    fileDelete = () =>
      Response.json(errorBody('internal_error', 500, 'Something broke.'), { status: 500 })
    const { workspace, key } = await uploadedItem()

    act(() => workspace().remove(key))

    await waitFor(() => expect(workspace().items[0]?.deleteError).toBe('Something broke.'))
    expect(deletedPaths()).toHaveLength(1)
  })

  it('does not delete a file another item still holds', async () => {
    const { result } = await renderWorkspace()
    act(() => result.current[0].add([new File(['x'], 'a.jpg'), new File(['x'], 'b.jpg')]))
    const [a, b] = result.current[0].items.map((item) => item.key)
    act(() => {
      result.current[0].setUploaded(a ?? '', { fileId: 'f1', format: 'jpg', expiresAt: LATER })
      result.current[0].setUploaded(b ?? '', { fileId: 'f1', format: 'jpg', expiresAt: LATER })
    })

    act(() => result.current[0].remove(a ?? ''))

    await waitFor(() => expect(result.current[0].items).toHaveLength(1))
    expect(deletedPaths()).toEqual([])
  })

  it('starts no waiting format of an item the user deleted, even when the delete is refused', async () => {
    maxActive = 1
    fileDelete = () =>
      Response.json(errorBody('file_in_use', 409, 'A conversion still uses this file.'), {
        status: 409,
      })
    vi.mocked(startConversion).mockResolvedValueOnce('c1')
    const { workspace, key } = await uploadedItem('jpg', ['webp', 'png'])
    await act(async () => workspace().convert())
    queryClient.setQueryData(conversionQuery('c1').queryKey, {
      status: 'queued',
      position: 1,
      estimatedStart: null,
    })

    vi.useFakeTimers({ shouldAdvanceTime: true })
    act(() => workspace().remove(key))
    await act(() => vi.advanceTimersByTimeAsync(8_000))
    await waitFor(() => expect(workspace().items[0]?.deleteError).not.toBeNull())
    act(() => queryClient.setQueryData(conversionQuery('c1').queryKey, { status: 'cancelled' }))

    await act(async () => undefined)
    expect(startedTargets()).toEqual(['webp'])
    expect(workspace().items[0]?.conversions.map((conversion) => conversion.target)).toEqual([
      'webp',
    ])
  })

  it('keeps formats above max_active_conversions waiting and starts one as a slot frees', async () => {
    maxActive = 1
    vi.mocked(startConversion).mockResolvedValueOnce('c1').mockResolvedValueOnce('c2')
    const { workspace } = await uploadedItem('jpg', ['webp', 'png'])

    await act(async () => workspace().convert())

    expect(startedTargets()).toEqual(['webp'])
    expect(workspace().items[0]?.conversions).toMatchObject([
      { target: 'webp', id: 'c1', waiting: false, error: null },
      { target: 'png', id: null, waiting: true, error: null },
    ])

    act(() =>
      queryClient.setQueryData(conversionQuery('c1').queryKey, {
        status: 'done',
        resultFileId: 'r1',
      }),
    )

    await waitFor(() => expect(startedTargets()).toEqual(['webp', 'png']))
    await waitFor(() =>
      expect(workspace().items[0]?.conversions[1]).toMatchObject({ id: 'c2', waiting: false }),
    )
  })

  it('puts a format refused for the active limit back to waiting until a slot frees', async () => {
    vi.mocked(startConversion)
      .mockResolvedValueOnce('c1')
      .mockRejectedValueOnce(
        errorBody('active_conversions_limit', 429, 'Too many conversions are queued or running.'),
      )
      .mockResolvedValueOnce('c2')
    const { workspace } = await uploadedItem('jpg', ['webp', 'png'])

    await act(async () => workspace().convert())

    expect(startedTargets()).toEqual(['webp', 'png'])
    expect(workspace().items[0]?.conversions[1]).toMatchObject({
      id: null,
      waiting: true,
      error: null,
    })

    act(() =>
      queryClient.setQueryData(conversionQuery('c1').queryKey, {
        status: 'done',
        resultFileId: 'r1',
      }),
    )

    await waitFor(() => expect(startedTargets()).toEqual(['webp', 'png', 'png']))
    await waitFor(() => expect(workspace().items[0]?.conversions[1]?.id).toBe('c2'))
  })

  it('ignores an upload that finishes after its item was removed', async () => {
    const { result } = await renderWorkspace()
    act(() => result.current[0].add([new File(['x'], 'a.jpg')]))
    const key = result.current[0].items[0]?.key ?? ''
    act(() => result.current[0].remove(key))
    const before = result.current[0].items

    act(() => result.current[0].setUploaded(key, { fileId: 'f1', format: 'jpg', expiresAt: LATER }))
    expect(result.current[0].items).toBe(before)
  })

  it('adds a restored conversion once, and not when an item already shows it', async () => {
    vi.mocked(startConversion).mockResolvedValue('c1')
    const { workspace, rerender } = await uploadedItem()
    await act(async () => workspace().convert())

    restored = [
      { conversionId: 'c1', fileId: 'f1', name: 'a.jpg', target: 'png' },
      { conversionId: 'c2', fileId: 'f2', name: 'other.png', target: 'webp' },
    ]
    rerender()
    rerender()

    expect(workspace().items.map((item) => item.name)).toEqual(['a.jpg', 'other.png'])
    expect(workspace().items[1]).toMatchObject({
      file: null,
      uploaded: null,
      restoredFileId: 'f2',
      targets: [],
      conversions: [{ target: 'webp', id: 'c2', error: null }],
    })
  })

  it('groups restored conversions of one file under one item', async () => {
    restored = [
      { conversionId: 'c1', fileId: 'f1', name: 'a.png', target: 'webp' },
      { conversionId: 'c2', fileId: 'f1', name: 'a.png', target: 'jpg' },
    ]
    const { result } = await renderWorkspace()

    expect(result.current[0].items).toHaveLength(1)
    expect(result.current[0].items[0]).toMatchObject({
      name: 'a.png',
      restoredFileId: 'f1',
      conversions: [
        { target: 'webp', id: 'c1' },
        { target: 'jpg', id: 'c2' },
      ],
    })
  })

  it('adds a later restored conversion to the existing item of its file', async () => {
    restored = [{ conversionId: 'c1', fileId: 'f1', name: 'a.png', target: 'webp' }]
    const { result, rerender } = await renderWorkspace()

    restored = [...restored, { conversionId: 'c2', fileId: 'f1', name: 'a.png', target: 'jpg' }]
    rerender()

    expect(result.current[0].items).toHaveLength(1)
    expect(result.current[0].items[0]?.conversions.map((conversion) => conversion.id)).toEqual([
      'c1',
      'c2',
    ])
  })

  it('does not bring back a removed conversion when the list arrives again', async () => {
    restored = [{ conversionId: 'c2', fileId: 'f2', name: 'other.png', target: 'webp' }]
    const { result, rerender } = await renderWorkspace()
    const key = result.current[0].items[0]?.key ?? ''
    act(() => result.current[0].remove(key))
    await waitFor(() => expect(result.current[0].items).toEqual([]))

    restored = [...restored]
    rerender()

    expect(result.current[0].items).toEqual([])
  })

  it('does not bring back the conversion a retry replaced', async () => {
    vi.mocked(startConversion).mockResolvedValueOnce('c1').mockResolvedValueOnce('c3')
    const { workspace, key, rerender } = await uploadedItem()
    await act(async () => workspace().convert())
    await act(async () => workspace().retry(key, workspace().items[0]?.conversions[0]?.key ?? ''))

    restored = [{ conversionId: 'c1', fileId: 'f1', name: 'a.jpg', target: 'png' }]
    rerender()

    expect(workspace().items).toHaveLength(1)
    expect(workspace().items[0]?.conversions.map((conversion) => conversion.id)).toEqual(['c3'])
  })

  it('merges a conversion the list shows before its start resolved', async () => {
    let resolve: (id: string) => void = () => undefined
    vi.mocked(startConversion).mockImplementation(
      () =>
        new Promise((settle) => {
          resolve = settle
        }),
    )
    const { workspace, rerender } = await uploadedItem()
    await act(async () => workspace().convert())

    restored = [{ conversionId: 'c1', fileId: 'f1', name: 'a.jpg', target: 'png' }]
    rerender()
    await act(async () => resolve('c1'))

    expect(workspace().items).toHaveLength(1)
    expect(workspace().items[0]).toMatchObject({ name: 'a.jpg', conversions: [{ id: 'c1' }] })
    expect(workspace().items[0]?.file).not.toBeNull()
  })

  it('keeps the per-item actions the same while items change', async () => {
    const { result } = await renderWorkspace()
    const before = result.current[0]
    act(() => result.current[0].add([new File(['x'], 'a.jpg')]))
    const after = result.current[0]

    expect(after.setUploaded).toBe(before.setUploaded)
    expect(after.setTargets).toBe(before.setTargets)
    expect(after.setTargetOptions).toBe(before.setTargetOptions)
    expect(after.setConversionOptions).toBe(before.setConversionOptions)
    expect(after.remove).toBe(before.remove)
    expect(after.add).toBe(before.add)
  })

  describe('usage', () => {
    const usageKey = usageQuery(true).queryKey
    const seedUsage = () =>
      queryClient.setQueryData(usageKey, {
        expires_at: LATER,
        storage_used: 0,
        active_conversions: 0,
      })
    const usageStale = () => queryClient.getQueryState(usageKey)?.isInvalidated

    it('refreshes usage after an upload', async () => {
      const rendered = await renderWorkspace()
      act(() => rendered.result.current[0].add([new File(['x'], 'a.jpg')]))
      const key = rendered.result.current[0].items[0]?.key ?? ''
      seedUsage()

      act(() =>
        rendered.result.current[0].setUploaded(key, {
          fileId: 'f1',
          format: 'jpg',
          expiresAt: LATER,
        }),
      )

      expect(usageStale()).toBe(true)
    })

    it('refreshes usage after a start', async () => {
      vi.mocked(startConversion).mockResolvedValueOnce('c1')
      const { workspace } = await uploadedItem()
      seedUsage()

      await act(async () => workspace().convert())

      await waitFor(() => expect(usageStale()).toBe(true))
    })

    it('refreshes usage after a delete', async () => {
      const { workspace, key } = await uploadedItem()
      seedUsage()

      act(() => workspace().remove(key))

      await waitFor(() => expect(workspace().items).toEqual([]))
      expect(usageStale()).toBe(true)
    })

    it('refreshes usage after a refused delete', async () => {
      fileDelete = () =>
        Response.json(errorBody('file_in_use', 409, 'A conversion still uses this file.'), {
          status: 409,
        })
      const { workspace, key } = await uploadedItem()
      seedUsage()

      vi.useFakeTimers({ shouldAdvanceTime: true })
      act(() => workspace().remove(key))
      await act(() => vi.advanceTimersByTimeAsync(8_000))

      await waitFor(() => expect(workspace().items[0]?.deleteError).not.toBeNull())
      expect(usageStale()).toBe(true)
    })
  })

  it('throws outside the provider', () => {
    vi.spyOn(console, 'error').mockImplementation(() => undefined)
    expect(() => renderHook(useWorkspace)).toThrow(/WorkspaceProvider/)
  })
})
