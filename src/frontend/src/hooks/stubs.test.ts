import { describe, expect, it } from 'vitest'
import { useConversion } from '@/hooks/useConversion'
import { useConversionEvents } from '@/hooks/useConversionEvents'
import { useRestoredConversions } from '@/hooks/useRestoredConversions'
import { useUpload } from '@/hooks/useUpload'
import { renderHookWithClient } from '@/test/queryClient'

// Until #61 and #62 fill them in, the server hooks report nothing.
describe('server hook stubs', () => {
  it('useUpload stays idle', () => {
    const { result } = renderHookWithClient(useUpload)
    expect(result.current.state).toEqual({ status: 'idle' })
  })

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
