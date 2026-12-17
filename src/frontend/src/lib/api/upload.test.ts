import { beforeEach, describe, expect, expectTypeOf, it, vi } from 'vitest'
import { FakeXhr, lastXhr } from '@/test/fakeXhr'
import { errorBody } from '@/test/stubApi'
import { uploadWithProgress } from './upload'

const form = new FormData()
const options = () => ({ signal: new AbortController().signal, onProgress: vi.fn() })

beforeEach(() => {
  FakeXhr.last = undefined
  vi.stubGlobal('XMLHttpRequest', FakeXhr)
})

describe('uploadWithProgress', () => {
  it('posts the body to the path on this origin with the CSRF header and extra headers', () => {
    void uploadWithProgress('/api/v1/files', form, { ...options(), headers: { 'X-Extra': '1' } })

    const request = lastXhr()
    expect(request.method).toBe('POST')
    expect(request.url).toBe(`${globalThis.location.origin}/api/v1/files`)
    expect(request.body).toBe(form)
    expect(request.headers).toEqual({ 'X-Requested-With': 'convertly', 'X-Extra': '1' })
  })

  it('resolves a success with its status and parsed body', async () => {
    const uploading = uploadWithProgress('/api/v1/files', form, options())

    lastXhr().answer(201, '{"id":"f1"}')

    await expect(uploading).resolves.toEqual({ ok: true, status: 201, body: { id: 'f1' } })
  })

  it('reports measurable progress, and null when it is not', () => {
    const { signal, onProgress } = options()
    void uploadWithProgress('/api/v1/files', form, { signal, onProgress })

    lastXhr().progress({ lengthComputable: true, loaded: 50, total: 200 })
    lastXhr().progress({ lengthComputable: false })

    expect(onProgress.mock.calls).toEqual([[25], [null]])
  })

  it('passes the API’s error body through', async () => {
    const body = errorBody('invalid_input', 415, 'Not an image.')
    const uploading = uploadWithProgress('/api/v1/files', form, options())

    lastXhr().answer(415, JSON.stringify(body))

    await expect(uploading).resolves.toEqual({ ok: false, status: 415, error: body })
  })

  it('reports an error page the way the API client does', async () => {
    const uploading = uploadWithProgress('/api/v1/files', form, options())

    lastXhr().answer(413, '<html>413</html>', 'text/html')

    await expect(uploading).resolves.toEqual({
      ok: false,
      status: 413,
      error: errorBody('input_too_large', 413, 'The server answered with an error page (413).'),
    })
  })

  it('reports an answer without details the way the API client does', async () => {
    const uploading = uploadWithProgress('/api/v1/files', form, options())

    lastXhr().answer(502, '', 'text/plain')

    await expect(uploading).resolves.toEqual({
      ok: false,
      status: 502,
      error: errorBody('service_unavailable', 502, 'The server answered 502 without details.'),
    })
  })

  it('reports an unreachable server the way the API client does', async () => {
    const uploading = uploadWithProgress('/api/v1/files', form, options())

    lastXhr().onerror?.()

    await expect(uploading).resolves.toEqual({
      ok: false,
      status: 503,
      error: errorBody('service_unavailable', 503, 'Could not reach the server.'),
    })
  })

  it('takes only API paths that have a POST', () => {
    type Path = Parameters<typeof uploadWithProgress>[0]
    expectTypeOf<'/api/v1/files'>().toExtend<Path>()
    expectTypeOf<'/api/v1/health'>().not.toExtend<Path>()
  })

  it('rejects at once and sends nothing when the signal is already aborted', async () => {
    const controller = new AbortController()
    controller.abort()

    await expect(
      uploadWithProgress('/api/v1/files', form, { signal: controller.signal, onProgress: vi.fn() }),
    ).rejects.toBe(controller.signal.reason)
    expect(FakeXhr.last).toBeUndefined()
  })

  it('aborts the request, rejects and reports no more progress', async () => {
    const controller = new AbortController()
    const onProgress = vi.fn()
    const uploading = uploadWithProgress('/api/v1/files', form, {
      signal: controller.signal,
      onProgress,
    })

    controller.abort()
    lastXhr().progress({ lengthComputable: true, loaded: 1, total: 2 })

    await expect(uploading).rejects.toBe(controller.signal.reason)
    expect(lastXhr().abort).toHaveBeenCalledOnce()
    expect(onProgress).not.toHaveBeenCalled()
  })
})
