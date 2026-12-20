/**
 * Last extension, lower-cased and with the dot like the API's (`.jpeg`); `''` when there is none,
 * including a leading-dot name such as `.env`.
 */
export function extensionOf(fileName: string): string {
  const dot = fileName.lastIndexOf('.')
  return dot <= 0 ? '' : fileName.slice(dot).toLowerCase()
}

/** The last extension as a short upper-case label (`DOCX`); `''` when there is none. */
export function extensionLabel(fileName: string): string {
  return extensionOf(fileName).slice(1).toUpperCase()
}
