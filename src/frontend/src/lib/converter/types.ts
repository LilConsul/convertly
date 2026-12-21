/** Upload progress is 0-100, `null` while it cannot be measured. */
/** `expiresAt` is the file's ISO 8601 `expires_at`. */
export type UploadResult = { fileId: string; format: string; expiresAt: string }

/** `expired`: the API no longer has the upload, by its expiry or after a `404` on a start. */
export type UploadState =
  | { status: 'idle' }
  | { status: 'hashing' | 'uploading'; progress: number | null }
  | ({ status: 'ready' } & UploadResult)
  | { status: 'expired' }
  | { status: 'error'; message: string }

/** A conversion of this session whose `File` is not in this tab, e.g. one started before a reload. */
export type RestoredConversion = {
  conversionId: string
  /** The source file, which groups the conversions of one file under one item. */
  fileId: string
  name: string
  target: string
}

export type ConversionState =
  // Held back until a slot frees (`slot`: over the session's `max_active_conversions`) or the
  // file is uploaded again (`upload`: the upload expired or the API no longer has it).
  | { status: 'waiting'; for: 'slot' | 'upload' }
  | { status: 'submitting' }
  // `estimatedStart` is the API's ISO 8601 `estimated_start`.
  | { status: 'queued'; position: number | null; estimatedStart: string | null }
  | { status: 'running'; percent: number | null }
  // Cancel answered 202: the worker still has to stop, `done` then arrives as `cancelled`.
  | { status: 'cancelling' }
  | { status: 'done'; resultFileId: string }
  | { status: 'failed'; message: string }
  | { status: 'cancelled' }
  // Was `done`, but the API no longer has the result: it expired or was deleted.
  | { status: 'expired' }
