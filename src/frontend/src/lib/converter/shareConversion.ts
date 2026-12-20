import { api } from '@/lib/api/client'

export type SharedLink = { url: string; expiresAt: string }

/**
 * Makes a link anyone can download the conversion's result from, living the server's default time,
 * and rejects with the API's `ErrorResponseOut`. The API answers a path, so the link is made
 * absolute against `origin` to be copied. Not in `withSession`: a new session cannot see the old
 * one's conversion.
 */
export async function shareConversion(
  id: string,
  origin = window.location.origin,
): Promise<SharedLink> {
  const { data, error } = await api.POST('/api/v1/conversions/{conversion_id}/share', {
    params: { path: { conversion_id: id } },
  })
  if (error) {
    throw error
  }
  return { url: new URL(data.url, origin).href, expiresAt: data.expires_at }
}
