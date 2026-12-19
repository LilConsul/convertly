import { api } from '@/lib/api/client'
import { withSession } from '@/lib/api/session'

/**
 * Starts converting an uploaded file to `target`; resolves with the conversion id and rejects with
 * the API's `ErrorResponseOut`. Every retry of one user action sends the same `idempotencyKey`,
 * so a request that reached the server but lost its answer is not queued twice.
 */
export async function startConversion({
  fileId,
  target,
  idempotencyKey,
}: {
  fileId: string
  target: string
  idempotencyKey: string
}) {
  // Keys are per session, so the same key is safe to send again in a new one.
  return withSession(async () => {
    const { data, error } = await api.POST('/api/v1/conversions', {
      body: { file_id: fileId, targets: [target] },
      params: { header: { 'Idempotency-Key': idempotencyKey } },
    })
    if (error) {
      throw error
    }
    return data.id
  })
}
