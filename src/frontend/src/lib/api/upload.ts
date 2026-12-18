import { isErrorResponse, substituteError, unreachableError } from './errors'
import type { components, paths } from './schema'

type ErrorResponseOut = components['schemas']['ErrorResponseOut']

/** API paths that take a `POST`; the schema marks the others `post?: never`. */
type PostPath = {
  [Path in keyof paths]: NonNullable<paths[Path]['post']> extends never ? never : Path
}[keyof paths]

export type UploadAnswer =
  | { ok: true; status: number; body: unknown }
  | { ok: false; status: number; error: ErrorResponseOut }

/** The parsed JSON, or `undefined` when `text` is not JSON. */
function parseJsonOrUndefined(text: string): unknown {
  try {
    return JSON.parse(text)
  } catch {
    return undefined
  }
}

/**
 * `POST`s `body` to `path` like `api` would, but over XHR, because only XHR reports upload
 * progress; `onProgress` gets the whole percent sent, or `null` while the size is unknown. Every
 * failure resolves with an `ErrorResponseOut` like `api`'s `error`; an abort rejects with the
 * signal's reason. The caller checks a success's `body`, which is not validated here.
 */
export function uploadWithProgress(
  path: PostPath,
  body: FormData,
  {
    headers = {},
    signal,
    onProgress,
  }: {
    headers?: Record<string, string>
    signal: AbortSignal
    onProgress: (percent: number | null) => void
  },
): Promise<UploadAnswer> {
  return new Promise((resolve, reject) => {
    if (signal.aborted) {
      reject(signal.reason)
      return
    }
    const request = new XMLHttpRequest()
    const onAbort = () => {
      request.abort()
      reject(signal.reason)
    }
    request.upload.onprogress = (event) => {
      if (!signal.aborted) {
        onProgress(event.lengthComputable ? Math.floor((event.loaded * 100) / event.total) : null)
      }
    }
    request.onload = () => {
      signal.removeEventListener('abort', onAbort)
      const { status } = request
      const parsed = parseJsonOrUndefined(request.responseText)
      if (status >= 200 && status < 300) {
        resolve({ ok: true, status, body: parsed })
        return
      }
      const contentType = request.getResponseHeader('Content-Type') ?? ''
      const error = isErrorResponse(parsed) ? parsed : substituteError(status, contentType)
      resolve({ ok: false, status, error })
    }
    request.onerror = () => {
      signal.removeEventListener('abort', onAbort)
      resolve({ ok: false, status: 503, error: unreachableError() })
    }
    signal.addEventListener('abort', onAbort, { once: true })
    request.open('POST', new URL(path, globalThis.location.origin).href)
    // The API refuses cookie-authenticated writes without this header (CSRF), as in `api`.
    request.setRequestHeader('X-Requested-With', 'convertly')
    for (const [name, value] of Object.entries(headers)) {
      request.setRequestHeader(name, value)
    }
    request.send(body)
  })
}
