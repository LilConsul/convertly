import { describe, expect, it } from 'vitest'
import { errorBody } from '@/test/stubApi'
import { isErrorResponse, messageOf, statusOf } from './errors'

describe('messageOf', () => {
  it('takes the API’s message from an error body', () => {
    expect(messageOf(errorBody('invalid_input', 415, 'Not an image.'))).toBe('Not an image.')
  })

  it('takes the message of an Error', () => {
    expect(messageOf(new Error('Could not read the file.'))).toBe('Could not read the file.')
  })

  it('falls back for anything else', () => {
    expect(messageOf('x')).toBe('Something went wrong. Try again.')
    expect(messageOf({ ...errorBody('internal_error', 500, ''), errors: [] })).toBe(
      'Something went wrong. Try again.',
    )
  })
})

describe('isErrorResponse', () => {
  it('accepts the API’s error body', () => {
    expect(isErrorResponse(errorBody('invalid_input', 415, 'Not an image.'))).toBe(true)
  })

  it('refuses a body that only has an errors list', () => {
    expect(isErrorResponse({ errors: [] })).toBe(false)
  })

  it('refuses errors without a message', () => {
    const body = errorBody('invalid_input', 415, 'Not an image.')
    expect(isErrorResponse({ ...body, errors: [{ code: 'invalid_input' }] })).toBe(false)
  })
})

describe('statusOf', () => {
  it('takes the status of an error body', () => {
    expect(statusOf(errorBody('rate_limited', 429, 'Too many requests.'))).toBe(429)
  })

  it('has none for an Error or a plain value', () => {
    expect(statusOf(new Error('Boom'))).toBeUndefined()
    expect(statusOf('x')).toBeUndefined()
  })
})
