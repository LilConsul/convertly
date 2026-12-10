import { describe, expect, it } from 'vitest'
import { fileFormatOf, isFileFormat } from './fileFormats'

describe('fileFormatOf', () => {
  it.each([
    ['a.png', 'png'],
    ['a.jpeg', 'jpg'],
    ['PHOTO.JPG', 'jpg'],
  ])('%s → %s', (name, format) => {
    expect(fileFormatOf(name)).toBe(format)
  })

  it.each(['x.tar.gz', 'README', '.env'])('%s is unknown', (name) => {
    expect(fileFormatOf(name)).toBeUndefined()
  })
})

describe('isFileFormat', () => {
  it('accepts a known format and rejects an unknown one', () => {
    expect(isFileFormat('jpg')).toBe(true)
    expect(isFileFormat('jpeg')).toBe(false)
    expect(isFileFormat('avif')).toBe(false)
  })
})
