import { useState } from 'react'
import type { components } from '@/lib/api/schema'
import { targetLabel } from '@/lib/converter/describe'
import type { ConversionState } from '@/lib/converter/types'

const OUTCOME: Partial<Record<ConversionState['status'], string>> = {
  done: 'is done',
  failed: 'failed',
  cancelled: 'was cancelled',
  expired: 'expired',
}

/**
 * The sentence for a screen reader when a conversion ends, e.g. `a.png to JPEG is done`, or when a
 * cancel fails. It changes only when `state` moves to an outcome or `cancelError` to a new message,
 * so what was already there on mount stays silent.
 */
export function useAnnouncement(
  name: string,
  target: string | undefined,
  state: ConversionState | undefined,
  rows: components['schemas']['FormatRow'][] | undefined,
  cancelError: string | null,
) {
  const status = state?.status
  const [previous, setPrevious] = useState(status)
  const [previousError, setPreviousError] = useState(cancelError)
  const [message, setMessage] = useState('')
  if (status !== previous) {
    setPrevious(status)
    const outcome = status && OUTCOME[status]
    if (outcome && target !== undefined) {
      setMessage(`${name} to ${targetLabel(target, rows)} ${outcome}`)
    }
  }
  if (cancelError !== previousError) {
    setPreviousError(cancelError)
    if (cancelError !== null && target !== undefined) {
      setMessage(`Couldn't cancel ${name} to ${targetLabel(target, rows)}: ${cancelError}`)
    }
  }
  return message
}
