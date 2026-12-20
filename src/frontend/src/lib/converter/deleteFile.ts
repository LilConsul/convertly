import { api } from '@/lib/api/client'
import { statusOf } from '@/lib/api/errors'

/**
 * Deletes a stored file; resolves once the API no longer has it, which a 404 or a 401 (an expired
 * session's files are gone with it) also means, and rejects with the API's `ErrorResponseOut`, e.g.
 * `409 file_in_use` while a conversion still reads it. Not in `withSession`: a new session cannot
 * see the old one's file.
 */
export async function deleteFile(id: string) {
  const { error } = await api.DELETE('/api/v1/files/{file_id}', {
    params: { path: { file_id: id } },
  })
  const status = statusOf(error)
  if (error && status !== 404 && status !== 401) {
    throw error
  }
}
