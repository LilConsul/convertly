import { describe, expect, it } from 'vitest'
import { invertGroups, unique } from './utils'

describe('unique', () => {
  it('keeps the first of each value, in order', () => {
    expect(unique([1, 1, 2])).toEqual([1, 2])
  })
})

describe('invertGroups', () => {
  it('maps each listed value to its key', () => {
    expect(invertGroups({ a: ['x', 'y'], b: ['z'] })).toEqual({ x: 'a', y: 'a', z: 'b' })
  })

  it('throws when two keys list the same value', () => {
    expect(() => invertGroups({ a: ['x'], b: ['x'] })).toThrow(
      /"x" is listed under both "a" and "b"/,
    )
  })

  it('leaves out a value listed under two keys when told to omit it', () => {
    expect(invertGroups({ a: ['x', 'y'], b: ['x'] }, { onDuplicate: 'omit' })).toEqual({ y: 'a' })
  })

  it('leaves out a value listed under three keys when told to omit it', () => {
    expect(invertGroups({ a: ['x'], b: ['x'], c: ['x', 'z'] }, { onDuplicate: 'omit' })).toEqual({
      z: 'c',
    })
  })

  it('inverts a value named like an Object method as any other value', () => {
    expect(invertGroups({ a: ['toString', 'constructor'] })).toEqual({
      toString: 'a',
      constructor: 'a',
    })
  })
})
