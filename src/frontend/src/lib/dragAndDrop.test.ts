import { describe, expect, it } from 'vitest'
import { draggedFileCount } from './dragAndDrop'

const item = (kind: string) => ({ kind })

describe('draggedFileCount', () => {
  it('counts the file items', () => {
    expect(draggedFileCount({ items: [item('file'), item('file')] })).toBe(2)
  })

  it('leaves out items that are not files', () => {
    expect(draggedFileCount({ items: [item('file'), item('string')] })).toBe(1)
  })

  it.each([
    ['no data transfer', null],
    ['no items listed', { items: [] }],
  ])('is null with %s', (_, dataTransfer) => {
    expect(draggedFileCount(dataTransfer)).toBeNull()
  })
})
