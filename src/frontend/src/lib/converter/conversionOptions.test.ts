import { describe, expect, it } from 'vitest'
import { imageCatalog } from '@/test/formatsOut'
import { conversionOptions } from './conversionOptions'

const names = (options: { name: string }[]) => options.map(({ name }) => name)

describe('conversionOptions', () => {
  it('lists the options of the converter that makes the target, in declaration order', () => {
    expect(names(conversionOptions('png', 'jpg', imageCatalog))).toEqual([
      'resize',
      'strip_metadata',
      'quality',
    ])
    expect(names(conversionOptions('png', 'webp', imageCatalog))).toEqual(['mode', 'min_ssim'])
  })

  it('leaves out an option limited to other targets', () => {
    expect(names(conversionOptions('png', 'png', imageCatalog))).toEqual([
      'resize',
      'strip_metadata',
    ])
  })

  it('is empty when a link from source to options is missing', () => {
    expect(conversionOptions('png', 'jpg', undefined)).toEqual([])
    expect(conversionOptions(undefined, 'jpg', imageCatalog)).toEqual([])
    expect(conversionOptions('png', 'gif', imageCatalog)).toEqual([])
    expect(conversionOptions('png', 'jpg', { ...imageCatalog, converters: [] })).toEqual([])
  })
})
