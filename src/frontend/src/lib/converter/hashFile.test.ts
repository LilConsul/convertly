import { beforeEach, describe, expect, it, vi } from 'vitest'
import { hashFile } from './hashFile'

class FakeWorker {
  static last: FakeWorker | undefined
  onmessage: ((event: MessageEvent) => void) | null = null
  onerror: ((event: Event) => void) | null = null
  postMessage = vi.fn()
  terminate = vi.fn()

  constructor() {
    FakeWorker.last = this
  }

  emit(data: unknown) {
    this.onmessage?.(new MessageEvent('message', { data }))
  }
}

function worker() {
  if (!FakeWorker.last) {
    throw new Error('No worker started')
  }
  return FakeWorker.last
}

const file = new File(['x'], 'a.png')

beforeEach(() => {
  FakeWorker.last = undefined
  vi.stubGlobal('Worker', FakeWorker)
})

describe('hashFile', () => {
  it('resolves with the worker’s hash and forwards progress', async () => {
    const onProgress = vi.fn()
    const hashed = hashFile(file, { signal: new AbortController().signal, onProgress })

    expect(worker().postMessage).toHaveBeenCalledWith(file)
    worker().emit({ type: 'progress', percent: 50 })
    worker().emit({ type: 'done', hex: 'ab' })

    await expect(hashed).resolves.toBe('ab')
    expect(onProgress).toHaveBeenCalledWith(50)
    expect(worker().terminate).toHaveBeenCalledOnce()
  })

  it('rejects with the worker’s error', async () => {
    const hashed = hashFile(file, { signal: new AbortController().signal, onProgress: vi.fn() })

    worker().emit({ type: 'error', message: 'Could not read the file.' })

    await expect(hashed).rejects.toThrow('Could not read the file.')
    expect(worker().terminate).toHaveBeenCalledOnce()
  })

  it('rejects when the worker fails to run', async () => {
    const hashed = hashFile(file, { signal: new AbortController().signal, onProgress: vi.fn() })

    worker().onerror?.(new Event('error'))

    await expect(hashed).rejects.toThrow('Could not start preparing the file.')
    expect(worker().terminate).toHaveBeenCalledOnce()
  })

  it('rejects at once and starts no worker when the signal is already aborted', async () => {
    const controller = new AbortController()
    controller.abort()

    await expect(hashFile(file, { signal: controller.signal, onProgress: vi.fn() })).rejects.toBe(
      controller.signal.reason,
    )
    expect(FakeWorker.last).toBeUndefined()
  })

  it('terminates the worker on abort and rejects', async () => {
    const controller = new AbortController()
    const onProgress = vi.fn()
    const hashed = hashFile(file, { signal: controller.signal, onProgress })

    controller.abort()
    worker().emit({ type: 'progress', percent: 99 })

    await expect(hashed).rejects.toThrow()
    expect(worker().terminate).toHaveBeenCalledOnce()
    expect(onProgress).not.toHaveBeenCalled()
  })
})
