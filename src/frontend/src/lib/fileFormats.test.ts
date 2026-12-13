import { describe, expect, it } from 'vitest'
import { extensionOf, isFileFormat } from './fileFormats'

describe('extensionOf', () => {
  it.each([
    ['a.png', '.png'],
    ['PHOTO.JPG', '.jpg'],
    ['x.tar.gz', '.gz'],
    ['README', ''],
    ['.env', ''],
  ])('%s → "%s"', (name, extension) => {
    expect(extensionOf(name)).toBe(extension)
  })
})

describe('isFileFormat', () => {
  it('accepts a known format and rejects an unknown one', () => {
    expect(isFileFormat('jpg')).toBe(true)
    expect(isFileFormat('jpeg')).toBe(false)
    expect(isFileFormat('avif')).toBe(false)
  })
})
