import { act, renderHook } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import type { UploadResult, UploadState } from '@/lib/converter/types'
import { uploadFile } from '@/lib/converter/uploadFile'
import { errorBody } from '@/test/stubApi'
import { useUpload } from './useUpload'

vi.mock('@/lib/converter/uploadFile', () => ({ uploadFile: vi.fn() }))

type Run = {
  signal: AbortSignal
  onState: (state: UploadState) => void
  resolve: (result: UploadResult) => void
  reject: (error: unknown) => void
}

let runs: Run[] = []

function run(index: number) {
  const found = runs[index]
  if (!found) {
    throw new Error(`Upload ${index} was not started`)
  }
  return found
}

const file = new File(['x'], 'a.png')
const unreachable = errorBody('service_unavailable', 503, 'Could not reach the server.')

beforeEach(() => {
  runs = []
  vi.mocked(uploadFile).mockImplementation(
    (_file, signal, onState) =>
      new Promise((resolve, reject) => {
        runs.push({ signal, onState, resolve, reject })
      }),
  )
})

describe('useUpload', () => {
  it('follows the run’s states and ends ready', async () => {
    const { result } = renderHook(useUpload)

    let uploaded: Promise<UploadResult> | undefined
    act(() => {
      uploaded = result.current.upload(file)
    })
    act(() => run(0).onState({ status: 'hashing', progress: 40 }))
    expect(result.current.state).toEqual({ status: 'hashing', progress: 40 })

    await act(async () =>
      run(0).resolve({ fileId: 'f1', format: 'png', expiresAt: '2999-01-01T00:00:00Z' }),
    )

    await expect(uploaded).resolves.toEqual({
      fileId: 'f1',
      format: 'png',
      expiresAt: '2999-01-01T00:00:00Z',
    })
    expect(result.current.state).toEqual({
      status: 'ready',
      fileId: 'f1',
      format: 'png',
      expiresAt: '2999-01-01T00:00:00Z',
    })
  })

  it('shows the API’s error message and rejects with its body', async () => {
    const { result } = renderHook(useUpload)

    let uploaded: Promise<UploadResult> | undefined
    act(() => {
      uploaded = result.current.upload(file)
    })
    await act(async () => {
      run(0).reject(unreachable)
      await expect(uploaded).rejects.toBe(unreachable)
    })

    expect(result.current.state).toEqual({
      status: 'error',
      message: 'Could not reach the server.',
    })
  })

  it('an aborted run never writes state again', async () => {
    const { result } = renderHook(useUpload)

    act(() => {
      result.current.upload(file).catch(() => undefined)
    })
    act(() => result.current.abort())
    await act(async () => {
      run(0).onState({ status: 'uploading', progress: 10 })
      run(0).resolve({ fileId: 'f1', format: 'png', expiresAt: '2999-01-01T00:00:00Z' })
    })

    expect(run(0).signal.aborted).toBe(true)
    expect(result.current.state).toEqual({ status: 'idle' })
  })

  it('a new upload owns state', async () => {
    const { result } = renderHook(useUpload)

    act(() => {
      result.current.upload(file).catch(() => undefined)
      result.current.abort()
      result.current.upload(file).catch(() => undefined)
    })
    await act(async () => {
      run(0).resolve({ fileId: 'old', format: 'png', expiresAt: '2999-01-01T00:00:00Z' })
      run(1).resolve({ fileId: 'new', format: 'jpg', expiresAt: '2999-01-01T00:00:00Z' })
    })

    expect(run(0).signal.aborted).toBe(true)
    expect(result.current.state).toEqual({
      status: 'ready',
      fileId: 'new',
      format: 'jpg',
      expiresAt: '2999-01-01T00:00:00Z',
    })
  })

  it('keeps upload and abort stable across renders', () => {
    const { result, rerender } = renderHook(useUpload)
    const { upload, abort } = result.current

    rerender()

    expect(result.current.upload).toBe(upload)
    expect(result.current.abort).toBe(abort)
  })
})
