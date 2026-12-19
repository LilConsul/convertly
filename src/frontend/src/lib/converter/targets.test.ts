import { describe, expect, it } from 'vitest'
import type { components } from '@/lib/api/schema'
import { convertibleTargets, sourceFormatOf, targetsOf } from './targets'

type FormatRow = components['schemas']['FormatRow']

function row(format: string, extensions: string[], targets: [string, boolean][] = []): FormatRow {
  return {
    format,
    extensions,
    aliases: [],
    category: 'image',
    label: format.toUpperCase(),
    mime: `image/${format}`,
    targets: targets.map(([target, available]) => ({
      format: target,
      available,
      converter: 'pillow',
      label: target.toUpperCase(),
      reason: null,
    })),
  }
}

const rows = [
  row(
    'png',
    ['.png'],
    [
      ['jpg', true],
      ['webp', true],
      ['gif', false],
    ],
  ),
  row('jpg', ['.jpg', '.jpeg'], [['png', true]]),
  row('tiff', ['.tif', '.shared']),
  row('svg', ['.svg', '.shared']),
]

describe('sourceFormatOf', () => {
  it('finds the format whose extensions contain the file extension, ignoring case', () => {
    expect(sourceFormatOf('A.JPEG', rows)).toBe('jpg')
  })

  it('is undefined for an unknown extension', () => {
    expect(sourceFormatOf('notes.xyz', rows)).toBeUndefined()
  })

  it('is undefined for an extension two formats share', () => {
    expect(sourceFormatOf('a.shared', rows)).toBeUndefined()
  })

  it('is undefined before the formats load', () => {
    expect(sourceFormatOf('a.png', undefined)).toBeUndefined()
  })
})

describe('targetsOf', () => {
  it('lists only the available targets of the format', () => {
    expect(targetsOf('png', rows)).toEqual([
      { format: 'jpg', label: 'JPG' },
      { format: 'webp', label: 'WEBP' },
    ])
  })

  it('is empty for an unknown or missing format', () => {
    expect(targetsOf(undefined, rows)).toEqual([])
    expect(targetsOf('bmp', rows)).toEqual([])
    expect(targetsOf('png', undefined)).toEqual([])
  })
})

describe('convertibleTargets', () => {
  it('keeps the picks the source can convert to now, in pick order', () => {
    expect(convertibleTargets(['webp', 'gif', 'png', 'jpg'], 'png', rows)).toEqual(['webp', 'jpg'])
  })

  it('keeps none for an unknown source', () => {
    expect(convertibleTargets(['jpg'], undefined, rows)).toEqual([])
  })
})
