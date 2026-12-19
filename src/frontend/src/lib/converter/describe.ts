import type { components } from '@/lib/api/schema'
import type { ConversionState, UploadState } from '@/lib/converter/types'
import { extensionOf } from '@/lib/fileFormats'

type FormatRow = components['schemas']['FormatRow']

/** The API's label for `target`, from any format that converts to it; the key until one does. */
export const targetLabel = (target: string, rows: FormatRow[] | undefined) =>
  rows?.flatMap((row) => row.targets).find((candidate) => candidate.format === target)?.label ??
  target

export function conversionStatusText(state: ConversionState) {
  switch (state.status) {
    case 'waiting':
      return 'Waiting for a free slot'
    case 'submitting':
      return 'Starting…'
    case 'queued':
      return state.position === null ? 'Queued' : `Queued, position ${state.position}`
    case 'running':
      return state.percent === null ? 'Converting…' : `Converting ${state.percent}%`
    case 'cancelling':
      return 'Cancelling…'
    case 'done':
      return 'Done'
    case 'failed':
      return state.message
    case 'cancelled':
      return 'Cancelled'
  }
}

/** The upload part of a file's description; a failed upload is reported through `errorLabel`. */
export function uploadStatusText(upload: UploadState, detected?: string) {
  switch (upload.status) {
    case 'idle':
      return 'Waiting to upload'
    case 'hashing':
    case 'uploading': {
      const verb = upload.status === 'hashing' ? 'Preparing' : 'Uploading'
      return upload.progress === null ? verb : `${verb} ${upload.progress}%`
    }
    case 'ready':
      return detected ? `Ready • Detected ${detected}` : 'Ready'
    case 'error':
      return undefined
  }
}

/** The label of the detected format, only when it is not what the file name says. */
export function detectedLabel(
  fileName: string,
  format: string | undefined,
  rows: Pick<FormatRow, 'format' | 'label' | 'extensions'>[] | undefined,
) {
  const row = rows?.find((candidate) => candidate.format === format)
  if (format === undefined || !row || row.extensions.includes(extensionOf(fileName))) {
    return undefined
  }
  return row.label
}
