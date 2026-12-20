import { act, renderHook } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { useNow } from './useNow'

const T = new Date(2026, 11, 19, 12).getTime()
const DAY = 86_400_000

beforeEach(() => {
  vi.useFakeTimers()
  vi.setSystemTime(T)
})

afterEach(() => {
  vi.useRealTimers()
})

describe('useNow', () => {
  it('updates once the next instant passes', () => {
    const { result } = renderHook(() => useNow([T + 1000]))
    expect(result.current).toBe(T)

    act(() => {
      vi.advanceTimersByTime(1000)
    })

    expect(result.current).toBe(T + 1000)
  })

  it('ignores instants already past', () => {
    renderHook(() => useNow([T - 1]))

    expect(vi.getTimerCount()).toBe(0)
  })

  it('waits past the setTimeout limit without firing early', () => {
    const { result } = renderHook(() => useNow([T + 30 * DAY]))

    act(() => {
      vi.advanceTimersByTime(2_147_483_647)
    })
    expect(result.current).toBeLessThan(T + 30 * DAY)

    act(() => {
      vi.advanceTimersByTime(30 * DAY - 2_147_483_647)
    })
    expect(result.current).toBe(T + 30 * DAY)
  })
})
