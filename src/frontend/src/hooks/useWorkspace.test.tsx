import { QueryClientProvider } from '@tanstack/react-query'
import { act, renderHook, waitFor } from '@testing-library/react'
import type { ReactNode } from 'react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { useRestoredConversions } from '@/hooks/useRestoredConversions'
import { useWorkspace, WorkspaceProvider } from '@/hooks/useWorkspace'
import { AppContextProvider, useAppContext } from '@/lib/api/AppContext'
import { startConversion } from '@/lib/converter/startConversion'
import type { RestoredConversion } from '@/lib/converter/types'
import { createTestQueryClient } from '@/test/queryClient'
import { errorBody, stubApi } from '@/test/stubApi'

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

function wrapper({ children }: { children: ReactNode }) {
  return (
    <QueryClientProvider client={createTestQueryClient()}>
      <AppContextProvider>
        <WorkspaceProvider>{children}</WorkspaceProvider>
      </AppContextProvider>
    </QueryClientProvider>
  )
}

// The formats must have loaded before `convertible` can count anything.
async function renderWorkspace() {
  const rendered = renderHook(() => [useWorkspace(), useAppContext().formats] as const, { wrapper })
  await waitFor(() => expect(rendered.result.current[1].isSuccess).toBe(true))
  return rendered
}

let restored: RestoredConversion[] = []

beforeEach(() => {
  restored = []
  vi.mocked(useRestoredConversions).mockImplementation(() => restored)
  vi.mocked(startConversion).mockImplementation(() => new Promise(() => undefined))
  stubApi({
    '/api/v1/formats': () =>
      Response.json({
        formats: [
          row('png', '.png', ['jpg', 'webp']),
          row('jpg', '.jpg', ['png']),
          row('webp', '.webp', ['jpg']),
        ],
      }),
  })
})

async function uploadedItem(format = 'jpg') {
  const rendered = await renderWorkspace()
  act(() => rendered.result.current[0].add([new File(['x'], 'a.jpg')]))
  const key = rendered.result.current[0].items[0]?.key ?? ''
  act(() => rendered.result.current[0].setTarget(key, 'png'))
  act(() => rendered.result.current[0].setUploaded(key, { fileId: 'f1', format }))
  return { ...rendered, key, workspace: () => rendered.result.current[0] }
}

describe('useWorkspace', () => {
  it('adds one empty item per file', async () => {
    const { result } = await renderWorkspace()
    act(() => result.current[0].add([new File(['x'], 'a.png'), new File(['y'], 'b.jpg')]))

    expect(result.current[0].items).toMatchObject([
      { name: 'a.png', uploaded: null, target: null, conversion: null },
      { name: 'b.jpg', uploaded: null, target: null, conversion: null },
    ])
    expect(result.current[0].items[0]?.file?.name).toBe('a.png')
  })

  it('counts an item as convertible only once it is uploaded and has a target', async () => {
    const { result } = await renderWorkspace()
    act(() => result.current[0].add([new File(['x'], 'a.jpg')]))
    const key = result.current[0].items[0]?.key ?? ''
    act(() => result.current[0].setTarget(key, 'png'))
    expect(result.current[0].convertible).toBe(0)

    act(() => result.current[0].setUploaded(key, { fileId: 'f1', format: 'jpg' }))
    expect(result.current[0].convertible).toBe(1)
  })

  it('does not convert a target the detected format cannot produce', async () => {
    const { workspace } = await uploadedItem('webp')
    expect(workspace().convertible).toBe(0)

    await act(async () => workspace().convert())
    expect(startConversion).not.toHaveBeenCalled()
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
      target: null,
      conversion: { target: 'png', id: null, error: null },
    })

    await act(async () => resolve('c1'))
    expect(workspace().items[0]?.conversion?.id).toBe('c1')
  })

  it('starts an item once when convert is called twice', async () => {
    const { workspace } = await uploadedItem()
    await act(async () => workspace().convert())
    await act(async () => workspace().convert())
    expect(startConversion).toHaveBeenCalledOnce()
  })

  it('keeps a failed start as the error and retries it with the same target', async () => {
    vi.mocked(startConversion).mockRejectedValueOnce(errorBody('unsupported', 400, 'Boom'))
    const { workspace, key } = await uploadedItem()

    await act(async () => workspace().convert())
    expect(workspace().items[0]?.conversion?.error).toBe('Boom')

    await act(async () => workspace().retry(key))
    expect(startConversion).toHaveBeenLastCalledWith(
      expect.objectContaining({ fileId: 'f1', target: 'png' }),
    )
    expect(workspace().items[0]?.conversion).toEqual({ target: 'png', id: null, error: null })
  })

  it('gives each start its own idempotency key', async () => {
    vi.mocked(startConversion).mockRejectedValueOnce(errorBody('unsupported', 400, 'Boom'))
    const { workspace, key } = await uploadedItem()

    await act(async () => workspace().convert())
    await act(async () => workspace().retry(key))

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
    await waitFor(() => expect(workspace().items[0]?.conversion?.id).toBe('c1'))
  })

  it('does not retry a start the server refused', async () => {
    vi.mocked(startConversion).mockRejectedValueOnce(
      errorBody('unsupported', 400, 'This conversion is not supported.'),
    )
    const { workspace } = await uploadedItem()

    await act(async () => workspace().convert())

    expect(startConversion).toHaveBeenCalledOnce()
    await waitFor(() =>
      expect(workspace().items[0]?.conversion?.error).toBe('This conversion is not supported.'),
    )
  })

  it('ignores an upload that finishes after its item was removed', async () => {
    const { result } = await renderWorkspace()
    act(() => result.current[0].add([new File(['x'], 'a.jpg')]))
    const key = result.current[0].items[0]?.key ?? ''
    act(() => result.current[0].remove(key))
    const before = result.current[0].items

    act(() => result.current[0].setUploaded(key, { fileId: 'f1', format: 'jpg' }))
    expect(result.current[0].items).toBe(before)
  })

  it('adds a restored conversion once, and not when an item already shows it', async () => {
    vi.mocked(startConversion).mockResolvedValue('c1')
    const { workspace, rerender } = await uploadedItem()
    await act(async () => workspace().convert())

    restored = [
      { conversionId: 'c1', name: 'a.jpg', target: 'png' },
      { conversionId: 'c2', name: 'other.png', target: 'webp' },
    ]
    rerender()
    rerender()

    expect(workspace().items.map((item) => item.name)).toEqual(['a.jpg', 'other.png'])
    expect(workspace().items[1]).toMatchObject({
      file: null,
      uploaded: null,
      target: null,
      conversion: { target: 'webp', id: 'c2', error: null },
    })
  })

  it('does not bring back a removed conversion when the list arrives again', async () => {
    restored = [{ conversionId: 'c2', name: 'other.png', target: 'webp' }]
    const { result, rerender } = await renderWorkspace()
    const key = result.current[0].items[0]?.key ?? ''
    act(() => result.current[0].remove(key))

    restored = [...restored]
    rerender()

    expect(result.current[0].items).toEqual([])
  })

  it('does not bring back the conversion a retry replaced', async () => {
    vi.mocked(startConversion).mockResolvedValueOnce('c1').mockResolvedValueOnce('c3')
    const { workspace, key, rerender } = await uploadedItem()
    await act(async () => workspace().convert())
    await act(async () => workspace().retry(key))

    restored = [{ conversionId: 'c1', name: 'a.jpg', target: 'png' }]
    rerender()

    expect(workspace().items.map((item) => item.conversion?.id)).toEqual(['c3'])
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

    restored = [{ conversionId: 'c1', name: 'a.jpg', target: 'png' }]
    rerender()
    await act(async () => resolve('c1'))

    expect(workspace().items).toHaveLength(1)
    expect(workspace().items[0]).toMatchObject({ name: 'a.jpg', conversion: { id: 'c1' } })
    expect(workspace().items[0]?.file).not.toBeNull()
  })

  it('keeps the per-item actions the same while items change', async () => {
    const { result } = await renderWorkspace()
    const before = result.current[0]
    act(() => result.current[0].add([new File(['x'], 'a.jpg')]))
    const after = result.current[0]

    expect(after.setUploaded).toBe(before.setUploaded)
    expect(after.setTarget).toBe(before.setTarget)
    expect(after.remove).toBe(before.remove)
    expect(after.add).toBe(before.add)
  })

  it('throws outside the provider', () => {
    vi.spyOn(console, 'error').mockImplementation(() => undefined)
    expect(() => renderHook(useWorkspace)).toThrow(/WorkspaceProvider/)
  })
})
