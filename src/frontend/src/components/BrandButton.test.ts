import { describe, expect, it } from 'vitest'
import { brandButtonVariants } from './BrandButton'

describe('brandButtonVariants', () => {
  it('replaces the default fill with the brand fill and keeps the size', () => {
    const classes = brandButtonVariants({ size: 'sm' }).split(' ')
    expect(classes).toContain('bg-brand')
    expect(classes).not.toContain('bg-primary')
    expect(classes).toContain('h-7')
  })
})
