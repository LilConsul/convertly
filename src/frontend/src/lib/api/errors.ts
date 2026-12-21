import { isObject } from '@/lib/utils'
import type { components } from './schema'

type ErrorResponseOut = components['schemas']['ErrorResponseOut']
type ErrorCode = components['schemas']['ErrorCode']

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
function errorBody(code: ErrorCode, status: number, message: string): ErrorResponseOut {
  return { errors: [{ code, message, more_info: '' }], status_code: status, trace: '' }
}

function isErrorOut(value: unknown) {
  return (
    isObject(value) &&
    typeof Reflect.get(value, 'code') === 'string' &&
    typeof Reflect.get(value, 'message') === 'string'
  )
}

/** Whether `value` has the shape of an `ErrorResponseOut`; `code` is not checked against `ErrorCode`. */
export function isErrorResponse(value: unknown): value is ErrorResponseOut {
  if (!isObject(value) || typeof Reflect.get(value, 'status_code') !== 'number') {
    return false
  }
  const errors: unknown = Reflect.get(value, 'errors')
  return Array.isArray(errors) && errors.every(isErrorOut)
}

/** Whether `error` is an API error with `code` among its errors. */
export function hasErrorCode(error: unknown, code: ErrorCode) {
  return isErrorResponse(error) && error.errors.some((candidate) => candidate.code === code)
}

/**
 * The messages of `error`'s errors that have `code` and a `field` target named under `prefix`,
 * keyed by that name without the prefix; the first message wins for a field named twice.
 */
export function messagesByField(error: unknown, code: ErrorCode, prefix: string) {
  const messages: Record<string, string> = {}
  if (!isErrorResponse(error)) {
    return messages
  }
  for (const { code: candidate, message, target } of error.errors) {
    const name = target?.type === 'field' ? target.name : undefined
    if (candidate === code && name?.startsWith(prefix)) {
      messages[name.slice(prefix.length)] ??= message
    }
  }
  return messages
}

/** The HTTP status an error carries in `status_code`, `undefined` when it has none. */
export function statusOf(error: unknown) {
  const status: unknown = isObject(error) ? Reflect.get(error, 'status_code') : undefined
  return typeof status === 'number' ? status : undefined
}

const FALLBACK_MESSAGE = 'Something went wrong. Try again.'

/** What to show for a failure: the API's message, an `Error`'s, or a generic one. */
export function messageOf(error: unknown) {
  if (isErrorResponse(error)) {
    return error.errors[0]?.message ?? FALLBACK_MESSAGE
  }
  return error instanceof Error ? error.message : FALLBACK_MESSAGE
}

/** Stands in for an error answer that carries no `ErrorResponseOut` of its own. */
export function substituteError(status: number, contentType: string) {
  // nginx's own HTML error page (API down, body too large).
  if (contentType.includes('text/html')) {
    const message = `The server answered with an error page (${status}).`
    return errorBody(statusToErrorCode(status), status, message)
  }
  return errorBody(
    statusToErrorCode(status),
    status,
    `The server answered ${status} without details.`,
  )
}

/** A success answer without the body the schema promises. */
export function unexpectedBodyError(status: number) {
  return errorBody(
    'internal_error',
    status,
    `The server answered ${status} without the expected data.`,
  )
}

/** No response at all: offline, DNS, nginx down. */
export function unreachableError() {
  return errorBody('service_unavailable', 503, 'Could not reach the server.')
}
