import { describe, expect, it } from 'vitest'
import { extensionOf } from './fileFormats'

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
