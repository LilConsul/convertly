import type { ConversionState } from '@/lib/converter/types'

/** The live state of one conversion, `undefined` while unknown, and a way to cancel it. */
export function useConversion(_conversionId: string | null): {
  state: ConversionState | undefined
  cancel(): void
} {
  // TODO(#62): read the conversion's state from the event stream; cancel it through the API.
  return { state: undefined, cancel: () => undefined }
}
