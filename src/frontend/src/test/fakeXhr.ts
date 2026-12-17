import { vi } from 'vitest'

/**
 * Stands in for `XMLHttpRequest` (install it with `vi.stubGlobal`): records the request and lets
 * the test answer it, fail it or report upload progress. `FakeXhr.last` is the latest request.
 */
export class FakeXhr {
  static last: FakeXhr | undefined
  method = ''
  url = ''
  headers: Record<string, string> = {}
  body: unknown
  status = 0
  responseText = ''
  contentType: string | null = null
  upload: { onprogress: ((event: ProgressEvent) => void) | null } = { onprogress: null }
  onload: (() => void) | null = null
  onerror: (() => void) | null = null
  abort = vi.fn()

  constructor() {
    FakeXhr.last = this
  }

  open(method: string, url: string) {
    this.method = method
    this.url = url
  }

  setRequestHeader(name: string, value: string) {
    this.headers[name] = value
  }

  getResponseHeader(name: string) {
    return name.toLowerCase() === 'content-type' ? this.contentType : null
  }

  send(body: unknown) {
    this.body = body
  }

  answer(status: number, body: string, contentType = 'application/json') {
    this.status = status
    this.responseText = body
    this.contentType = contentType
    this.onload?.()
  }

  progress(init: ProgressEventInit) {
    this.upload.onprogress?.(new ProgressEvent('progress', init))
  }
}

/** The latest request; throws when none was opened. */
export function lastXhr() {
  if (!FakeXhr.last) {
    throw new Error('No request was opened')
  }
  return FakeXhr.last
}
