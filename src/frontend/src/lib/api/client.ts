import createClient from 'openapi-fetch'
import createQueryClient from 'openapi-react-query'
import type { components, paths } from './schema'

type ErrorResponseOut = components['schemas']['ErrorResponseOut']
type ErrorCode = components['schemas']['ErrorCode']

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

function statusToErrorCode(status: number): ErrorCode {
  switch (status) {
    case 413:
      return 'input_too_large'
    case 502:
    case 503:
      return 'service_unavailable'
    case 504:
      return 'timeout'
    default:
      return status < 500 ? 'invalid_request' : 'internal_error'
  }
}

/** A synthesized `ErrorResponseOut`; `trace` is empty because no request id exists. */
function errorResponse(code: ErrorCode, status: number, message: string) {
  const body: ErrorResponseOut = {
    errors: [{ code, message, more_info: '' }],
    status_code: status,
    trace: '',
  }
  return Response.json(body, { status })
}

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

    // nginx's own HTML error page (API down, body too large).
    if (contentType.includes('text/html')) {
      const message = `The server answered with an error page (${status}).`
      return errorResponse(statusToErrorCode(status), status, message)
    }

    /*
     * Empty or non-JSON body. Empty leaves `error` falsy, so openapi-react-query would not throw
     * it: the query would fail on undefined data instead, or resolve with `null` on
     * `Content-Length: 0`.
     */
    const message = `The server answered ${status} without details.`
    return errorResponse(statusToErrorCode(status), status, message)
  },
  onError({ request }) {
    // Cancelled queries abort their request; that must stay a rejection.
    if (request.signal.aborted) {
      return undefined
    }
    // No response: `fetch` rejected (offline, DNS, nginx down).
    return errorResponse('service_unavailable', 503, 'Could not reach the server.')
  },
})

/** TanStack Query hooks over `api`, e.g. `$api.useQuery('get', '/api/v1/limits')`. */
export const $api = createQueryClient(api)
