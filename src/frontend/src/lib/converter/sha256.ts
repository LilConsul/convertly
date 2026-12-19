import { createSHA256 } from 'hash-wasm'

/**
 * Hex SHA-256 of `blob`, read one chunk at a time so a large file is never in memory whole.
 * `onProgress` gets the whole percent hashed after each chunk.
 */
export async function sha256Hex(
  blob: Blob,
  onProgress?: (percent: number) => void,
  chunkSize = 4 * 1024 * 1024,
): Promise<string> {
  const hasher = await createSHA256()
  hasher.init()
  for (let start = 0; start < blob.size; start += chunkSize) {
    const end = Math.min(start + chunkSize, blob.size)
    hasher.update(new Uint8Array(await blob.slice(start, end).arrayBuffer()))
    onProgress?.(Math.floor((end * 100) / blob.size))
  }
  return hasher.digest('hex')
}
