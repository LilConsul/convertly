/** Upload progress is 0-100, `null` while it cannot be measured. */
export type UploadState =
  | { status: 'idle' }
  | { status: 'hashing' | 'uploading'; progress: number | null }
  | { status: 'ready'; fileId: string; format: string }
  | { status: 'error'; message: string }

export type UploadResult = { fileId: string; format: string }

/** A conversion of this session whose `File` is not in this tab, e.g. one started before a reload. */
export type RestoredConversion = {
  conversionId: string
  /** The source file, which groups the conversions of one file under one item. */
  fileId: string
  name: string
  target: string
}

export type ConversionState =
  // Picked over the session's `max_active_conversions`; it starts once a slot frees.
  | { status: 'waiting' }
  | { status: 'submitting' }
  | { status: 'queued'; position: number | null }
  | { status: 'running'; percent: number | null }
  // Cancel answered 202: the worker still has to stop, `done` then arrives as `cancelled`.
  | { status: 'cancelling' }
  | { status: 'done'; resultFileId: string }
  | { status: 'failed'; message: string }
  | { status: 'cancelled' }
