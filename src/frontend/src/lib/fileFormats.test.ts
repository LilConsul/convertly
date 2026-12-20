import { describe, expect, it } from 'vitest'
import { extensionLabel, extensionOf } from './fileFormats'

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

describe('extensionLabel', () => {
  it.each([
    ['report.docx', 'DOCX'],
    ['photo.tar.gz', 'GZ'],
    ['README', ''],
    ['.env', ''],
  ])('%s → "%s"', (name, label) => {
    expect(extensionLabel(name)).toBe(label)
  })
})
