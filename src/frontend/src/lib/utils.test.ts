import { describe, expect, it } from 'vitest'
import { pickEntries, unique, withEntry, withoutEntry } from './utils'

describe('unique', () => {
  it('keeps the first of each value, in order', () => {
    expect(unique([1, 1, 2])).toEqual([1, 2])
  })
})

describe('withEntry', () => {
  it('adds a new key', () => {
    expect(withEntry({ a: 1 }, 'b', 2)).toEqual({ a: 1, b: 2 })
  })

  it('replaces an existing key', () => {
    expect(withEntry({ a: 1 }, 'a', 3)).toEqual({ a: 3 })
  })

  it('leaves the input as it was', () => {
    const record = { a: 1 }
    withEntry(record, 'b', 2)
    expect(record).toEqual({ a: 1 })
  })
})

describe('withoutEntry', () => {
  it('drops the key', () => {
    expect(withoutEntry({ a: 1, b: 2 }, 'a')).toEqual({ b: 2 })
  })

  it('leaves the input as it was', () => {
    const record = { a: 1 }
    withoutEntry(record, 'a')
    expect(record).toEqual({ a: 1 })
  })
})

describe('pickEntries', () => {
  it('keeps only the listed keys that are present', () => {
    expect(pickEntries({ a: 1, b: 2, c: 3 }, ['a', 'c', 'd'])).toEqual({ a: 1, c: 3 })
  })
})
