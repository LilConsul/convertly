import { useState } from 'react'
import type { components } from '@/lib/api/schema'
import { targetLabel } from '@/lib/converter/describe'
import type { ConversionState } from '@/lib/converter/types'

const OUTCOME: Partial<Record<ConversionState['status'], string>> = {
  done: 'is done',
  failed: 'failed',
  cancelled: 'was cancelled',
}

/**
 * The sentence for a screen reader when a conversion ends, e.g. `a.png to JPEG is done`. It changes
 * only when `state` moves to an outcome, so a state that was already final on mount stays silent.
 */
export function useAnnouncement(
  name: string,
  target: string | undefined,
  state: ConversionState | undefined,
  rows: components['schemas']['FormatRow'][] | undefined,
) {
  const status = state?.status
  const [previous, setPrevious] = useState(status)
  const [message, setMessage] = useState('')
  if (status !== previous) {
    setPrevious(status)
    const outcome = status && OUTCOME[status]
    if (outcome && target !== undefined) {
      setMessage(`${name} to ${targetLabel(target, rows)} ${outcome}`)
    }
  }
  return message
}
