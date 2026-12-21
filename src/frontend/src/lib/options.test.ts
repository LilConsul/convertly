import { describe, expect, it } from 'vitest'
import { optionInfo } from '@/test/formatsOut'
import { type OptionInfo, rangeText, valueOrDefault } from './options'

const option = (fields: Partial<OptionInfo> = {}) =>
  optionInfo({ name: 'quality', label: 'Quality', type: 'integer', ...fields })

describe('valueOrDefault', () => {
  it('prefers the value the user set', () => {
    expect(valueOrDefault(option({ default: 80 }), { quality: 50 })).toBe(50)
  })

  it('falls back to the default', () => {
    expect(valueOrDefault(option({ default: 80 }), {})).toBe(80)
  })

  it('is undefined without a value or a default', () => {
    expect(valueOrDefault(option(), {})).toBeUndefined()
  })

  it('keeps a false the user set over a true default', () => {
    expect(
      valueOrDefault(option({ name: 'strip_metadata', type: 'boolean', default: true }), {
        strip_metadata: false,
      }),
    ).toBe(false)
  })
})

describe('rangeText', () => {
  it('joins two inclusive bounds with a dash', () => {
    expect(rangeText(option({ minimum: 1, maximum: 100 }))).toBe('1–100')
    expect(rangeText(option({ minimum: 0.5, maximum: 1 }))).toBe('0.5–1')
  })

  it('names an exclusive lower bound alone', () => {
    expect(rangeText(option({ minimum: 0, exclusive_minimum: true }))).toBe('> 0')
  })

  it('lists the bounds when one is exclusive', () => {
    expect(rangeText(option({ minimum: 1, exclusive_minimum: true, maximum: 10 }))).toBe(
      '> 1, ≤ 10',
    )
  })

  it('is undefined without bounds', () => {
    expect(rangeText(option())).toBeUndefined()
  })
})
