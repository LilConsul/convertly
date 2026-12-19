/** What `sha256.worker.ts` posts back for the `File` it was sent. */
export type HashMessage =
  | { type: 'progress'; percent: number }
  | { type: 'done'; hex: string }
  | { type: 'error'; message: string }

/**
 * Hex SHA-256 of `file`, hashed in a Web Worker so a large file does not block the page. Aborting
 * `signal` stops the worker and rejects with the signal's reason.
 */
export function hashFile(
  file: File,
  { signal, onProgress }: { signal: AbortSignal; onProgress: (percent: number) => void },
): Promise<string> {
  return new Promise((resolve, reject) => {
    if (signal.aborted) {
      reject(signal.reason)
      return
    }
    const worker = new Worker(new URL('./sha256.worker.ts', import.meta.url), { type: 'module' })
    const stop = () => {
      worker.terminate()
      signal.removeEventListener('abort', onAbort)
    }
    const onAbort = () => {
      stop()
      reject(signal.reason)
    }
    worker.onmessage = ({ data }: MessageEvent<HashMessage>) => {
      if (signal.aborted) {
        return
      }
      if (data.type === 'progress') {
        onProgress(data.percent)
        return
      }
      stop()
      if (data.type === 'done') {
        resolve(data.hex)
      } else {
        reject(new Error(data.message))
      }
    }
    // The worker itself failed, e.g. its script did not load; reading the file was never tried.
    worker.onerror = () => {
      stop()
      reject(new Error('Could not start preparing the file.'))
    }
    signal.addEventListener('abort', onAbort, { once: true })
    worker.postMessage(file)
  })
}
