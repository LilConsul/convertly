import { describe, expect, it } from 'vitest'
import { groupTargets } from './popularTargets'

const options = [
  { format: 'bmp', label: 'BMP' },
  { format: 'png', label: 'PNG' },
  { format: 'webp', label: 'WebP' },
]

describe('groupTargets', () => {
  it('puts the popular formats first, in table order, with their hint', () => {
    expect(groupTargets(options, 'image')).toEqual({
      popular: [
        { format: 'webp', label: 'WebP', hint: 'small, for the web' },
        { format: 'png', label: 'PNG', hint: 'sharp edges, transparency' },
      ],
      other: [{ format: 'bmp', label: 'BMP' }],
    })
  })

  it('leaves out popular formats the source cannot produce', () => {
    expect(groupTargets([{ format: 'bmp', label: 'BMP' }], 'image').popular).toEqual([])
  })

  it('puts everything in other for a category without popular formats', () => {
    expect(groupTargets(options, 'font')).toEqual({ popular: [], other: options })
    expect(groupTargets(options, undefined)).toEqual({ popular: [], other: options })
  })
})
