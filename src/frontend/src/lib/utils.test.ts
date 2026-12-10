import { describe, expect, it } from 'vitest'
import { groupBy, invertGroups, unique } from './utils'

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

  it('inverts a value named like an Object method as any other value', () => {
    expect(invertGroups({ a: ['toString', 'constructor'] })).toEqual({
      toString: 'a',
      constructor: 'a',
    })
  })
})

describe('groupBy', () => {
  it('groups values by key, keeping first-seen key and value order', () => {
    const items = [
      { k: 'b', v: 1 },
      { k: 'a', v: 2 },
      { k: 'b', v: 3 },
    ]

    const groups = groupBy(
      items,
      (item) => item.k,
      (item) => item.v,
    )

    expect(Object.entries(groups)).toEqual([
      ['b', [1, 3]],
      ['a', [2]],
    ])
  })

  it('groups a key named like an Object method as any other key', () => {
    const groups = groupBy(
      ['toString', 'constructor'],
      (item) => item,
      () => 1,
    )

    expect(groups['toString']).toEqual([1])
    expect(groups['constructor']).toEqual([1])
  })
})
