import { api } from '@/lib/api/client'

/**
 * Cancels a conversion; resolves with its `ConversionOut`, cancelled at once when it was queued and
 * `cancel_requested` while its worker still has to stop, and rejects with the API's
 * `ErrorResponseOut`. Not in `withSession`: a new session cannot see the old one's conversion.
 */
export async function cancelConversion(id: string) {
  const { data, error } = await api.DELETE('/api/v1/conversions/{conversion_id}', {
    params: { path: { conversion_id: id } },
  })
  if (error) {
    throw error
  }
  return data
}
