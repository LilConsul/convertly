import { describe, expect, it } from 'vitest'
import { groupTargets } from './popularTargets'

const options = [
  { format: 'bmp', label: 'BMP' },
  { format: 'png', label: 'PNG' },
  { format: 'webp', label: 'WebP' },
]

describe('groupTargets', () => {
  it('puts the popular formats first, in table order, with their hint', () => {
    expect(groupTargets(options, 'image', 'bmp')).toEqual({
      popular: [
        { format: 'webp', label: 'WebP', hint: 'small, for the web' },
        { format: 'png', label: 'PNG', hint: 'sharp edges, transparency' },
      ],
      other: [{ format: 'bmp', label: 'BMP' }],
    })
  })

  it('leaves out popular formats the source cannot produce', () => {
    expect(groupTargets([{ format: 'bmp', label: 'BMP' }], 'image', 'gif').popular).toEqual([])
  })

  it('puts everything in other for a category without popular formats', () => {
    expect(groupTargets(options, 'font', 'ttf')).toEqual({ popular: [], other: options })
    expect(groupTargets(options, undefined, undefined)).toEqual({ popular: [], other: options })
  })

  it('keeps the source format out of the popular ones and in other', () => {
    expect(groupTargets(options, 'image', 'webp')).toEqual({
      popular: [{ format: 'png', label: 'PNG', hint: 'sharp edges, transparency' }],
      other: [
        { format: 'bmp', label: 'BMP' },
        { format: 'webp', label: 'WebP' },
      ],
    })
  })
})
