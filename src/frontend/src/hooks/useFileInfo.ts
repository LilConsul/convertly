import { $api } from '@/lib/api/client'
import { statusOf } from '@/lib/api/errors'
import type { components } from '@/lib/api/schema'

type FileOut = components['schemas']['FileOut']

/**
 * The API's `FileOut` for `fileId`: `null` once the API answers 404 (the file expired or was
 * deleted), `undefined` while it is unknown, including after any other failure.
 */
export function useFileInfo(fileId: string | null): FileOut | null | undefined {
  const { data, error } = $api.useQuery(
    'get',
    '/api/v1/files',
    { params: { query: { id: fileId === null ? [] : [fileId] } } },
    { enabled: fileId !== null },
  )
  if (statusOf(error) === 404) {
    return null
  }
  return data?.items[0]
}
