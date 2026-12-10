import createClient from 'openapi-fetch'
import type { paths } from './schema'

/**
 * Typed client for the convertly API. Paths, parameters and response bodies come from
 * `schema.d.ts`, generated from docs/openapi.json (`bun run api:types`), so an API change that
 * breaks a call here fails the type check.
 */
export const api = createClient<paths>({
  // openapi-fetch builds a `Request`, which needs an absolute URL. Same origin: Vite proxies /api
  // in dev, nginx in Docker.
  baseUrl: globalThis.location.origin,
  // The API refuses cookie-authenticated writes without this header (CSRF); its value is not checked.
  headers: { 'X-Requested-With': 'convertly' },
  // Look `fetch` up on every call instead of capturing it once at import, so tests can stub it.
  fetch: (request) => globalThis.fetch(request),
})
