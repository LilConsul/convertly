import { describe, expect, it } from 'vitest'
import { formatBytes, formatDuration } from './format'

describe('formatBytes', () => {
  it.each([
    [0, '0 byte'],
    [512, '512 byte'],
    [1500, '1.5 kB'],
    [100_000_000, '100 MB'],
    [2_000_000_000, '2 GB'],
  ])('formats %i bytes as %s', (bytes, expected) => {
    expect(formatBytes(bytes)).toBe(expected)
  })

  it('rounds up with roundingMode ceil', () => {
    expect(formatBytes(50_040_000, { roundingMode: 'ceil' })).toBe('50.1 MB')
    expect(formatBytes(50_040_000)).toBe('50 MB')
    expect(formatBytes(50_000_000, { roundingMode: 'ceil' })).toBe('50 MB')
  })

  it('passes fraction digit options to Intl', () => {
    expect(formatBytes(1_500, { minimumFractionDigits: 2 })).toBe('1.50 kB')
  })
})

describe('formatDuration', () => {
  it.each([
    [0, '0 seconds'],
    [1, '1 second'],
    [90, '1.5 minutes'],
    [3600, '1 hour'],
    [86_400 * 7, '7 days'],
  ])('formats %i seconds as %s', (seconds, expected) => {
    expect(formatDuration(seconds)).toBe(expected)
  })
})
