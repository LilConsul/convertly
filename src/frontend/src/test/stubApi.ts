import { vi } from 'vitest'
import type { components } from '@/lib/api/schema'

/** Builds a fresh response for each call, since a `Response` body can only be read once. */
type Handler = () => Response | Promise<Response>

/**
 * Stubs `fetch` and answers each request by its path, so tests do not depend on the order in
 * which components fire their requests. Unknown paths answer 404. Returns the mock, whose calls
 * receive a `Request` (openapi-fetch never passes a URL string).
 */
export function stubApi(routes: Record<string, Handler>) {
  const fetchMock = vi.fn<typeof fetch>((input) => {
    const path = input instanceof Request ? new URL(input.url).pathname : String(input)
    const handler = routes[path]
    return Promise.resolve(handler ? handler() : new Response(null, { status: 404 }))
  })
  vi.stubGlobal('fetch', fetchMock)
  return fetchMock
}

/** Paths of every request made through the mock, in call order. */
export function requestedPaths(fetchMock: ReturnType<typeof stubApi>) {
  return fetchMock.mock.calls.map(([input]) =>
    input instanceof Request ? new URL(input.url).pathname : String(input),
  )
}

/** Paths of requests to `path` only; the app context also requests health, limits and formats. */
export function requestsTo(fetchMock: ReturnType<typeof stubApi>, path: string) {
  return requestedPaths(fetchMock).filter((requested) => requested === path)
}

/** An `ErrorResponseOut` body like the API's or the client middleware's, with an empty `trace`. */
export function errorBody(
  code: components['schemas']['ErrorCode'],
  status: number,
  message: string,
) {
  return { errors: [{ code, message, more_info: '' }], status_code: status, trace: '' }
}
