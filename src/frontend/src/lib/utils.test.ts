import { describe, expect, it } from 'vitest'
import { unique } from './utils'

describe('unique', () => {
  it('keeps the first of each value, in order', () => {
    expect(unique([1, 1, 2])).toEqual([1, 2])
  })
})
