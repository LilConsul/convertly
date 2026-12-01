import { vi } from 'vitest'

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
