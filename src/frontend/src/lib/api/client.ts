import createClient from 'openapi-fetch'
import createQueryClient from 'openapi-react-query'
import { substituteError, unreachableError } from './errors'
import type { paths } from './schema'

/**
 * Client for the convertly API, typed by `schema.d.ts` (`bun run api:types`). Every failure comes
 * back as an `ErrorResponseOut` in `error` (see the middleware below); an aborted request rejects.
 */
export const api = createClient<paths>({
  // openapi-fetch's `Request` needs an absolute URL; /api is same-origin (Vite or nginx proxy).
  baseUrl: globalThis.location.origin,
  // The API refuses cookie-authenticated writes without this header (CSRF); its value is not checked.
  headers: { 'X-Requested-With': 'convertly' },
  // Look `fetch` up on every call instead of capturing it once at import, so tests can stub it.
  fetch: (request) => globalThis.fetch(request),
})

// The schema types every `error` as `ErrorResponseOut`; the 3 failures below are made to match.
api.use({
  async onResponse({ response }) {
    if (response.ok) {
      return undefined
    }
    const { status } = response
    const contentType = response.headers.get('Content-Type') ?? ''

    // A JSON error body passes through unchanged; an empty one would leave `error` falsy.
    if (contentType.includes('application/json') && (await response.clone().text()) !== '') {
      return undefined
    }

    /*
     * An HTML error page, or an empty or non-JSON body. Empty leaves `error` falsy, so
     * openapi-react-query would not throw it: the query would fail on undefined data instead, or
     * resolve with `null` on `Content-Length: 0`.
     */
    return Response.json(substituteError(status, contentType), { status })
  },
  onError({ request }) {
    // Cancelled queries abort their request; that must stay a rejection.
    if (request.signal.aborted) {
      return undefined
    }
    // No response: `fetch` rejected.
    return Response.json(unreachableError(), { status: 503 })
  },
})

/** TanStack Query hooks over `api`, e.g. `$api.useQuery('get', '/api/v1/limits')`. */
export const $api = createQueryClient(api)
