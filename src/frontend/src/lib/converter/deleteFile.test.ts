import { describe, expect, it } from 'vitest'
import { errorBody, stubApi } from '@/test/stubApi'
import { deleteFile } from './deleteFile'

const answering = (response: () => Response) => stubApi({ '/api/v1/files/f1': response })

describe('deleteFile', () => {
  it('sends DELETE with the CSRF header and resolves on 204', async () => {
    const fetchMock = answering(() => new Response(null, { status: 204 }))

    await expect(deleteFile('f1')).resolves.toBeUndefined()

    const request = fetchMock.mock.calls[0]?.[0]
    expect(request instanceof Request && request.method).toBe('DELETE')
    expect(request instanceof Request && request.headers.get('X-Requested-With')).toBeTruthy()
  })

  it.each([
    [404, errorBody('not_found', 404, 'Not found.')],
    [401, errorBody('session_expired', 401, 'The session expired.')],
  ])('resolves when the file is already gone (%i)', async (status, body) => {
    answering(() => Response.json(body, { status }))

    await expect(deleteFile('f1')).resolves.toBeUndefined()
  })

  it.each([
    [409, errorBody('file_in_use', 409, 'A conversion still uses this file; retry later.')],
    [503, errorBody('service_unavailable', 503, 'Down.')],
  ])('rejects with the API’s error body on %i', async (status, body) => {
    answering(() => Response.json(body, { status }))

    await expect(deleteFile('f1')).rejects.toEqual(body)
  })
})
