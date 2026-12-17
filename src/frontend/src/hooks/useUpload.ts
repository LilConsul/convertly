import type { UploadResult, UploadState } from '@/lib/converter/types'

const upload = (_file: File) => new Promise<UploadResult>(() => undefined)
const abort = () => undefined

/**
 * Uploads one file: `upload` resolves with the server's file id and detected format and rejects
 * when the upload fails, `state` follows its progress, `abort` stops it and does nothing when no
 * upload runs. An aborted upload never writes `state` again, and its promise rejects or never
 * settles; the next `upload` owns `state` from its call on. In development StrictMode runs the
 * row's effect twice, so every upload starts as upload, abort, upload. `upload` and `abort` keep
 * their identity across renders, because that effect depends on them.
 */
export function useUpload(): {
  state: UploadState
  upload(file: File): Promise<UploadResult>
  abort(): void
} {
  // TODO(#61): hash the file, reuse the session's copy by sha256, otherwise upload it with progress.
  return { state: { status: 'idle' }, upload, abort }
}
