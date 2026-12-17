import type { RestoredConversion } from '@/lib/converter/types'

/** Conversions of this session the workspace has no file for, e.g. ones started before a reload. */
export function useRestoredConversions(): RestoredConversion[] {
  // TODO(#62): list the session's conversions from the event stream's `snapshot`.
  return []
}
