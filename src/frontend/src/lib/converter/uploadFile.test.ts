import { beforeEach, describe, expect, it, vi } from 'vitest'
import { queryClient } from '@/lib/api/queryClient'
import { hashFile } from '@/lib/converter/hashFile'
import type { UploadState } from '@/lib/converter/types'
import { FakeXhr, lastXhr } from '@/test/fakeXhr'
import { errorBody, requestsTo, stubApi } from '@/test/stubApi'
import { contentDigest, uploadFile } from './uploadFile'

vi.mock('@/lib/converter/hashFile', () => ({ hashFile: vi.fn() }))

const HEX = 'ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad'
const DIGEST = 'sha-256=:ungWv48Bz+pBQUDeXa4iI7ADYaOWF3qctBD/YfIAFa0=:'

const fileOut = (id: string, format: string) => ({
  id,
  name: 'a.png',
  size: 3,
  format,
  category: 'image',
  sha256: HEX,
  created_at: '2026-12-17T00:00:00Z',
  expires_at: '2026-12-18T00:00:00Z',
})

const file = new File(['abc'], 'a.png', { type: 'image/png' })

/** Routes for a session that starts fine and a lookup answered by `lookup`. */
function stubSessionAndLookup(lookup: () => Response) {
  return stubApi({ '/api/v1/session': () => Response.json({}), '/api/v1/files': lookup })
}

const notFound = () => Response.json(errorBody('not_found', 404, 'Not found.'), { status: 404 })

/** Waits until the lookup missed and the upload request is open. */
async function uploadOpened() {
  await vi.waitFor(() => expect(FakeXhr.last?.body).toBeDefined())
  return lastXhr()
}

beforeEach(() => {
  queryClient.clear()
  FakeXhr.last = undefined
  vi.stubGlobal('XMLHttpRequest', FakeXhr)
  vi.mocked(hashFile).mockResolvedValue(HEX)
})

describe('contentDigest', () => {
  it('encodes the hex digest as base64', () => {
    expect(contentDigest(HEX)).toBe(DIGEST)
  })
})

describe('uploadFile', () => {
  it('reuses a file the session already has without uploading', async () => {
    const fetchMock = stubSessionAndLookup(() =>
      Response.json({ items: [fileOut('f1', 'jpg')], limit: 1, first: '', next: null, prev: null }),
    )

    const result = await uploadFile(file, new AbortController().signal, vi.fn())

    expect(result).toEqual({ fileId: 'f1', format: 'jpg', expiresAt: '2026-12-18T00:00:00Z' })
    expect(FakeXhr.last).toBeUndefined()
    expect(requestsTo(fetchMock, '/api/v1/session')).toHaveLength(1)
    const lookup = fetchMock.mock.calls.at(-1)?.[0]
    expect(lookup instanceof Request && new URL(lookup.url).searchParams.get('sha256')).toBe(HEX)
  })

  it('uploads with the digest and the CSRF header when the lookup misses', async () => {
    stubSessionAndLookup(notFound)
    const states: UploadState[] = []

    const running = uploadFile(file, new AbortController().signal, (state) => states.push(state))
    const request = await uploadOpened()
    request.answer(201, JSON.stringify(fileOut('f2', 'png')))

    await expect(running).resolves.toEqual({
      fileId: 'f2',
      format: 'png',
      expiresAt: '2026-12-18T00:00:00Z',
    })
    expect(request.method).toBe('POST')
    expect(request.url).toBe(`${globalThis.location.origin}/api/v1/files`)
    expect(request.headers['Content-Digest']).toBe(DIGEST)
    expect(request.headers['X-Requested-With']).toBe('convertly')
    expect(request.body instanceof FormData && request.body.get('file')).toBe(file)
    expect(states.map((state) => state.status)).toEqual(['hashing', 'uploading'])
  })

  it('reports measurable upload progress, and null when it is not', async () => {
    stubSessionAndLookup(notFound)
    const states: UploadState[] = []

    const running = uploadFile(file, new AbortController().signal, (state) => states.push(state))
    const request = await uploadOpened()
    request.upload.onprogress?.(
      new ProgressEvent('progress', { lengthComputable: true, loaded: 50, total: 200 }),
    )
    request.upload.onprogress?.(new ProgressEvent('progress', { lengthComputable: false }))
    request.answer(201, JSON.stringify(fileOut('f2', 'png')))
    await running

    expect(states.slice(-2)).toEqual([
      { status: 'uploading', progress: 25 },
      { status: 'uploading', progress: null },
    ])
  })

  it('shows the server’s message for a refused upload', async () => {
    stubSessionAndLookup(notFound)
    const message = 'The file is not in a format Convertly can read.'

    const running = uploadFile(file, new AbortController().signal, vi.fn())
    const request = await uploadOpened()
    request.answer(415, JSON.stringify(errorBody('invalid_input', 415, message)))

    await expect(running).rejects.toEqual(errorBody('invalid_input', 415, message))
  })

  it('says the status for a success answer that is not a file', async () => {
    stubSessionAndLookup(notFound)

    const running = uploadFile(file, new AbortController().signal, vi.fn())
    const request = await uploadOpened()
    request.answer(200, '<html>ok</html>')

    await expect(running).rejects.toEqual(
      errorBody('internal_error', 200, 'The server answered 200 without the expected data.'),
    )
  })

  it('refuses an upload answer without expires_at', async () => {
    stubSessionAndLookup(notFound)

    const running = uploadFile(file, new AbortController().signal, vi.fn())
    const request = await uploadOpened()
    const { expires_at: _, ...withoutExpiry } = fileOut('f2', 'png')
    request.answer(201, JSON.stringify(withoutExpiry))

    await expect(running).rejects.toEqual(
      errorBody('internal_error', 201, 'The server answered 201 without the expected data.'),
    )
  })

  it('starts a new session once when the old one expired', async () => {
    let lookups = 0
    const fetchMock = stubSessionAndLookup(() => {
      lookups += 1
      return lookups === 1
        ? Response.json(errorBody('session_expired', 401, 'The session expired.'), { status: 401 })
        : Response.json({
            items: [fileOut('f1', 'jpg')],
            limit: 1,
            first: '',
            next: null,
            prev: null,
          })
    })

    await expect(uploadFile(file, new AbortController().signal, vi.fn())).resolves.toEqual({
      fileId: 'f1',
      format: 'jpg',
      expiresAt: '2026-12-18T00:00:00Z',
    })
    expect(requestsTo(fetchMock, '/api/v1/session')).toHaveLength(2)
    expect(hashFile).toHaveBeenCalledOnce()
  })

  it('starts a new session when the upload says it expired', async () => {
    const fetchMock = stubSessionAndLookup(notFound)

    const running = uploadFile(file, new AbortController().signal, vi.fn())
    const expired = await uploadOpened()
    expired.answer(401, JSON.stringify(errorBody('session_expired', 401, 'The session expired.')))
    await vi.waitFor(() => expect(FakeXhr.last).not.toBe(expired))
    const retried = await uploadOpened()
    retried.answer(201, JSON.stringify(fileOut('f3', 'png')))

    await expect(running).resolves.toEqual({
      fileId: 'f3',
      format: 'png',
      expiresAt: '2026-12-18T00:00:00Z',
    })
    expect(requestsTo(fetchMock, '/api/v1/session')).toHaveLength(2)
  })

  it('gives up after a second expired session', async () => {
    const fetchMock = stubSessionAndLookup(() =>
      Response.json(errorBody('session_expired', 401, 'The session expired.'), { status: 401 }),
    )

    await expect(uploadFile(file, new AbortController().signal, vi.fn())).rejects.toEqual(
      errorBody('session_expired', 401, 'The session expired.'),
    )
    expect(requestsTo(fetchMock, '/api/v1/files')).toHaveLength(2)
  })

  it('stops the upload on abort', async () => {
    stubSessionAndLookup(notFound)
    const controller = new AbortController()
    const onState = vi.fn()

    const running = uploadFile(file, controller.signal, onState)
    const request = await uploadOpened()
    const statesBefore = onState.mock.calls.length
    controller.abort()
    request.upload.onprogress?.(
      new ProgressEvent('progress', { lengthComputable: true, loaded: 1, total: 2 }),
    )

    await expect(running).rejects.toThrow()
    expect(request.abort).toHaveBeenCalledOnce()
    expect(onState).toHaveBeenCalledTimes(statesBefore)
  })
})
