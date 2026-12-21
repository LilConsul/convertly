import { api } from '@/lib/api/client'
import { unexpectedBodyError } from '@/lib/api/errors'
import type { components } from '@/lib/api/schema'
import { withSession } from '@/lib/api/session'
import { uploadWithProgress } from '@/lib/api/upload'
import { hashFile } from '@/lib/converter/hashFile'
import type { UploadResult, UploadState } from '@/lib/converter/types'
import { isObject } from '@/lib/utils'

type FileOut = components['schemas']['FileOut']

const resultOf = (file: FileOut): UploadResult => ({
  fileId: file.id,
  format: file.format,
  expiresAt: file.expires_at,
})

/** The id, format and expiry of an upload answer's `FileOut`, or `null` when it lacks them. */
function resultOfBody(body: unknown): UploadResult | null {
  if (!isObject(body)) {
    return null
  }
  const fileId: unknown = Reflect.get(body, 'id')
  const format: unknown = Reflect.get(body, 'format')
  const expiresAt: unknown = Reflect.get(body, 'expires_at')
  return typeof fileId === 'string' && typeof format === 'string' && typeof expiresAt === 'string'
    ? { fileId, format, expiresAt }
    : null
}

/** The RFC 9530 `Content-Digest` for a hex SHA-256, e.g. `sha-256=:ungWv4…:`. */
export function contentDigest(hex: string) {
  const bytes = hex.match(/../g)?.map((pair) => Number.parseInt(pair, 16)) ?? []
  return `sha-256=:${btoa(String.fromCharCode(...bytes))}:`
}

/** The session's file with this content, or `null` when it has none. */
export async function findFile(sha256: string, signal: AbortSignal) {
  const { data, error, response } = await api.GET('/api/v1/files', {
    params: { query: { sha256: [sha256] } },
    signal,
  })
  if (response.status === 404) {
    return null
  }
  if (error) {
    throw error
  }
  const [found] = data.items
  return found ? resultOf(found) : null
}

/** Uploads `file` with its digest; `onProgress` gets `null` while the size is unknown. */
export async function postFile(
  file: File,
  digest: string,
  { signal, onProgress }: { signal: AbortSignal; onProgress: (percent: number | null) => void },
): Promise<UploadResult> {
  const form = new FormData()
  form.append('file', file)
  const answer = await uploadWithProgress('/api/v1/files', form, {
    headers: { 'Content-Digest': digest },
    signal,
    onProgress,
  })
  if (!answer.ok) {
    throw answer.error
  }
  const result = resultOfBody(answer.body)
  if (result === null) {
    throw unexpectedBodyError(answer.status)
  }
  return result
}

/**
 * Puts `file` in the session: hashes it, reuses the session's copy of that content or uploads it,
 * and reports each step through `onState`. Aborting `signal` stops it and rejects.
 */
export async function uploadFile(
  file: File,
  signal: AbortSignal,
  onState: (state: UploadState) => void,
): Promise<UploadResult> {
  onState({ status: 'hashing', progress: 0 })
  const sha256 = await hashFile(file, {
    signal,
    onProgress: (progress) => onState({ status: 'hashing', progress }),
  })
  // The hash stays valid in a new session, so only the lookup and the upload are repeated.
  return withSession(async () => {
    const found = await findFile(sha256, signal)
    if (found) {
      return found
    }
    onState({ status: 'uploading', progress: 0 })
    return postFile(file, contentDigest(sha256), {
      signal,
      onProgress: (progress) => onState({ status: 'uploading', progress }),
    })
  })
}
