import { afterEach, expect, test, vi } from 'vitest'
import { api } from './client'

afterEach(() => {
  vi.unstubAllGlobals()
})

test('every call sends the X-Requested-With header the API requires for cookie writes', async () => {
  const fetchStub = vi.fn(async (_request: Request) => Response.json({}))
  vi.stubGlobal('fetch', fetchStub)

  await api.GET('/api/v1/session')

  const request = fetchStub.mock.calls[0]?.[0]
  expect(request?.headers.get('X-Requested-With')).toBe('convertly')
})
