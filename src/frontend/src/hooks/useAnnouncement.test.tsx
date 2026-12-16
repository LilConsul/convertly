import { renderHook } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { useAnnouncement } from '@/hooks/useAnnouncement'
import type { ConversionState } from '@/lib/converter/types'

describe('useAnnouncement', () => {
  it('announces a conversion that just finished, not its progress', () => {
    const { result, rerender } = renderHook(
      ({ state }: { state: ConversionState | undefined }) => useAnnouncement('a.png', 'jpg', state),
      { initialProps: { state: { status: 'running', percent: 40 } } },
    )
    expect(result.current).toBe('')

    rerender({ state: { status: 'done', resultFileId: 'r1' } })
    expect(result.current).toBe('a.png to JPEG is done')
  })

  it('names failed and cancelled conversions', () => {
    const { result, rerender } = renderHook<string, { state: ConversionState | undefined }>(
      ({ state }) => useAnnouncement('a.png', 'jpg', state),
      { initialProps: { state: undefined } },
    )
    rerender({ state: { status: 'failed', message: 'No tool.' } })
    expect(result.current).toBe('a.png to JPEG failed')

    rerender({ state: { status: 'cancelled' } })
    expect(result.current).toBe('a.png to JPEG was cancelled')
  })

  it('does not announce the same outcome twice', () => {
    const done: ConversionState = { status: 'done', resultFileId: 'r1' }
    const { result, rerender } = renderHook(
      ({ name }: { name: string }) => useAnnouncement(name, 'jpg', done),
      { initialProps: { name: 'a.png' } },
    )
    expect(result.current).toBe('')

    rerender({ name: 'b.png' })
    expect(result.current).toBe('')
  })
})
