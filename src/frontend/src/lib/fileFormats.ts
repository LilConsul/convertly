/**
 * Last extension, lower-cased and with the dot like the API's (`.jpeg`); `''` when there is none,
 * including a leading-dot name such as `.env`.
 */
export function extensionOf(fileName: string): string {
  const dot = fileName.lastIndexOf('.')
  return dot <= 0 ? '' : fileName.slice(dot).toLowerCase()
}
