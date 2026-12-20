import { beforeEach, describe, expect, it } from 'vitest'
import { queryClient } from '@/lib/api/queryClient'
import { errorBody, requestsTo, stubApi } from '@/test/stubApi'
import { startConversion } from './startConversion'

const sessionOut = { expires_at: '2026-12-24T00:00:00Z', storage_used: 0, active_conversions: 0 }
const input = { fileId: 'f1', target: 'png', options: {}, idempotencyKey: 'key-1' }

function submitted(fetchMock: ReturnType<typeof stubApi>) {
  return fetchMock.mock.calls
    .map(([request]) => request)
    .filter((request) => request instanceof Request && request.url.endsWith('/api/v1/conversions'))
}

beforeEach(() => {
  queryClient.clear()
})

describe('startConversion', () => {
  it('posts the file and its one target with the idempotency key and resolves the id', async () => {
    const fetchMock = stubApi({
      '/api/v1/session': () => Response.json(sessionOut),
      '/api/v1/conversions': () => Response.json({ id: 'c1' }, { status: 202 }),
    })

    await expect(startConversion(input)).resolves.toBe('c1')

    const [request] = submitted(fetchMock)
    expect(request).toBeInstanceOf(Request)
    if (!(request instanceof Request)) {
      return
    }
    expect(request.method).toBe('POST')
    expect(request.headers.get('Idempotency-Key')).toBe('key-1')
    await expect(request.json()).resolves.toEqual({ file_id: 'f1', targets: ['png'], options: {} })
  })

  it('posts the options', async () => {
    const fetchMock = stubApi({
      '/api/v1/session': () => Response.json(sessionOut),
      '/api/v1/conversions': () => Response.json({ id: 'c1' }, { status: 202 }),
    })

    await startConversion({ ...input, target: 'jpg', options: { quality: 80 } })

    const [request] = submitted(fetchMock)
    await expect(request instanceof Request ? request.json() : null).resolves.toEqual({
      file_id: 'f1',
      targets: ['jpg'],
      options: { quality: 80 },
    })
  })

  it('rejects with the API’s error body', async () => {
    const unsupported = errorBody('unsupported', 400, 'This conversion is not supported.')
    stubApi({
      '/api/v1/session': () => Response.json(sessionOut),
      '/api/v1/conversions': () => Response.json(unsupported, { status: 400 }),
    })

    await expect(startConversion(input)).rejects.toEqual(unsupported)
  })

  it('posts again with the same key in a new session when the old one expired', async () => {
    const expired = errorBody('session_expired', 401, 'The session expired.')
    let posts = 0
    const fetchMock = stubApi({
      '/api/v1/session': () => Response.json(sessionOut),
      '/api/v1/conversions': () => {
        posts += 1
        return posts === 1
          ? Response.json(expired, { status: 401 })
          : Response.json({ id: 'c1' }, { status: 202 })
      },
    })

    await expect(startConversion(input)).resolves.toBe('c1')
    expect(requestsTo(fetchMock, '/api/v1/session')).toHaveLength(2)
    expect(
      submitted(fetchMock).map((request) =>
        request instanceof Request ? request.headers.get('Idempotency-Key') : null,
      ),
    ).toEqual(['key-1', 'key-1'])
  })
})
