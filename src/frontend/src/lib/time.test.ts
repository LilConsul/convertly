import { describe, expect, it } from 'vitest'
import { hasPassed } from './time'

describe('hasPassed', () => {
  const time = '2026-12-19T12:00:00Z'
  const instant = Date.parse(time)

  it('is true at and after the instant', () => {
    expect(hasPassed(time, instant)).toBe(true)
    expect(hasPassed(time, instant + 1)).toBe(true)
  })

  it('is false before the instant', () => {
    expect(hasPassed(time, instant - 1)).toBe(false)
  })
})
