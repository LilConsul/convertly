import { describe, expect, it } from 'vitest'
import { useConversion } from '@/hooks/useConversion'
import { useConversionEvents } from '@/hooks/useConversionEvents'
import { useRestoredConversions } from '@/hooks/useRestoredConversions'
import { renderHookWithClient } from '@/test/queryClient'

// Until #62 fills them in, the conversion hooks report nothing.
describe('server hook stubs', () => {
  it('useConversion knows no state', () => {
    const { result } = renderHookWithClient(() => useConversion('c-1'))
    expect(result.current.state).toBeUndefined()
  })

  it('useRestoredConversions lists nothing', () => {
    const { result } = renderHookWithClient(useRestoredConversions)
    expect(result.current).toEqual([])
  })

  it('useConversionEvents renders', () => {
    expect(() => renderHookWithClient(useConversionEvents)).not.toThrow()
  })
})
