import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { streamStatusQuery } from '@/hooks/useConversionEvents'
import { messageOf } from '@/lib/api/errors'
import { cancelConversion } from '@/lib/converter/cancelConversion'
import {
  conversionQuery,
  endsConversion,
  stateOfConversion,
  stateOfError,
} from '@/lib/converter/conversionState'
import type { ConversionState } from '@/lib/converter/types'

/**
 * The live state of one conversion, `undefined` while unknown, and a way to cancel it. A cancel
 * the API refuses for good marks the conversion failed; one it refuses for now leaves the state as
 * it is and comes back as `cancelError` until the next try.
 */
export function useConversion(conversionId: string | null): {
  state: ConversionState | undefined
  cancel(): void
  cancelError: string | null
} {
  const queryClient = useQueryClient()
  const polling = useQuery(streamStatusQuery).data === 'closed'
  const { data: state } = useQuery(conversionQuery(conversionId, polling))
  const { mutate, error } = useMutation({
    mutationFn: (id: string) => cancelConversion(id),
    onSuccess: (conversion) => {
      queryClient.setQueryData(
        conversionQuery(conversion.id).queryKey,
        stateOfConversion(conversion),
      )
    },
    onError: (failure, id) => {
      if (endsConversion(failure)) {
        queryClient.setQueryData(conversionQuery(id).queryKey, stateOfError(failure))
      }
    },
  })
  return {
    state,
    cancel: () => {
      if (conversionId !== null) {
        mutate(conversionId)
      }
    },
    cancelError: error && !endsConversion(error) ? messageOf(error) : null,
  }
}
