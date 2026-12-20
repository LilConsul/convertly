import { describe, expect, it } from 'vitest'
import { errorBody } from '@/test/stubApi'
import { hasErrorCode, isErrorResponse, messageOf, messagesByField, statusOf } from './errors'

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

describe('hasErrorCode', () => {
  it('finds the code among the errors of an API error', () => {
    const error = {
      ...errorBody('rate_limited', 429, 'Slow down.'),
      errors: [
        { code: 'rate_limited', message: 'Slow down.', more_info: '' },
        { code: 'active_conversions_limit', message: 'Too many.', more_info: '' },
      ],
    }
    expect(hasErrorCode(error, 'active_conversions_limit')).toBe(true)
  })

  it('is false for an API error with other codes', () => {
    expect(hasErrorCode(errorBody('not_found', 404, 'Gone.'), 'session_expired')).toBe(false)
  })

  it('is false for a value that is no API error', () => {
    expect(hasErrorCode(new Error('session_expired'), 'session_expired')).toBe(false)
  })
})

describe('messagesByField', () => {
  const withField = (code: 'invalid_options' | 'invalid_field', name: string, message: string) => ({
    ...errorBody(code, 400, message),
    errors: [{ code, message, more_info: '', target: { type: 'field' as const, name } }],
  })

  it('keys each field error of the code by its name after the prefix', () => {
    const error = withField('invalid_options', 'options.quality', 'Too high.')
    expect(messagesByField(error, 'invalid_options', 'options.')).toEqual({ quality: 'Too high.' })
  })

  it('keeps the first message of a repeated field', () => {
    const error = withField('invalid_options', 'options.quality', 'First.')
    const second = {
      code: 'invalid_options' as const,
      message: 'Second.',
      more_info: '',
      target: { type: 'field' as const, name: 'options.quality' },
    }
    expect(
      messagesByField(
        { ...error, errors: [...error.errors, second] },
        'invalid_options',
        'options.',
      ),
    ).toEqual({ quality: 'First.' })
  })

  it('skips errors without a target, of another code or outside the prefix', () => {
    expect(
      messagesByField(errorBody('invalid_options', 400, 'Bad.'), 'invalid_options', 'options.'),
    ).toEqual({})
    expect(
      messagesByField(
        withField('invalid_field', 'options.quality', 'Bad.'),
        'invalid_options',
        'options.',
      ),
    ).toEqual({})
    expect(
      messagesByField(
        withField('invalid_options', 'targets.0', 'Bad.'),
        'invalid_options',
        'options.',
      ),
    ).toEqual({})
  })

  it('gives nothing for anything that is not an API error', () => {
    expect(messagesByField(new Error('x'), 'invalid_options', 'options.')).toEqual({})
  })
})
