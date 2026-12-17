import { waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it } from 'vitest'
import { useTargets } from '@/hooks/useTargets'
import { renderHookWithClient } from '@/test/queryClient'
import { stubApi } from '@/test/stubApi'

beforeEach(() => {
  stubApi({
    '/api/v1/formats': () =>
      Response.json({
        formats: [
          {
            format: 'png',
            extensions: ['.png'],
            targets: [
              { format: 'jpg', label: 'JPEG', available: true },
              { format: 'gif', label: 'GIF', available: false },
            ],
          },
        ],
      }),
  })
})

describe('useTargets', () => {
  it('lists the available targets of the source once the formats load', async () => {
    const { result } = renderHookWithClient(() => useTargets('png'))
    expect(result.current.isPending).toBe(true)
    await waitFor(() => expect(result.current.options).toEqual([{ format: 'jpg', label: 'JPEG' }]))
    expect(result.current.isPending).toBe(false)
  })

  it('offers nothing for an unknown source', async () => {
    const { result } = renderHookWithClient(() => useTargets(undefined))
    await waitFor(() => expect(result.current.isPending).toBe(false))
    expect(result.current.options).toEqual([])
  })
})
