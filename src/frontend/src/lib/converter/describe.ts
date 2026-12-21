import type { components } from '@/lib/api/schema'
import type { ConversionState, UploadState } from '@/lib/converter/types'
import { extensionOf } from '@/lib/fileFormats'
import { formatBytes, formatDateTime, formatDuration, formatNumber } from '@/lib/format'
import { hasPassed } from '@/lib/time'

type FormatRow = components['schemas']['FormatRow']
type FileOut = components['schemas']['FileOut']
type QueueStateOut = components['schemas']['QueueStateOut']

/** The API's label for `target`, from any format that converts to it; the key until one does. */
export const targetLabel = (target: string, rows: FormatRow[] | undefined) =>
  rows?.flatMap((row) => row.targets).find((candidate) => candidate.format === target)?.label ??
  target

export function conversionStatusText(state: ConversionState) {
  switch (state.status) {
    case 'waiting':
      return state.for === 'slot'
        ? 'Waiting for a free slot'
        : 'Waiting for the file to be uploaded again'
    case 'submitting':
      return 'Starting…'
    case 'queued':
      return state.position === null ? 'Queued' : `Queued, position ${state.position}`
    case 'running':
      return state.percent === null ? 'Converting…' : `Converting ${state.percent}%`
    case 'cancelling':
      return 'Cancelling…'
    case 'done':
      return 'Ready'
    case 'failed':
      return state.message
    case 'cancelled':
      return 'Cancelled'
    case 'expired':
      return 'Expired'
  }
}

/** When a queued conversion is expected to start; nothing without an estimate or once it passed. */
export function estimatedStartText(state: ConversionState, now: Date) {
  if (state.status !== 'queued' || state.estimatedStart === null) {
    return undefined
  }
  if (hasPassed(state.estimatedStart, now.getTime())) {
    return undefined
  }
  return `Starts about ${formatDateTime(new Date(state.estimatedStart), now)}`
}

/**
 * How many conversions wait across the queues, with the longest estimated wait; nothing when none
 * waits. The longest, because a visitor cannot tell which queue their conversion takes, and none
 * while a queue with waiting conversions has no estimate, since that one bounds nothing.
 */
export function queueLoadText(queues: QueueStateOut[]) {
  const waiting = queues.reduce((total, queue) => total + queue.waiting, 0)
  if (waiting === 0) {
    return undefined
  }
  const load = `${formatNumber(waiting)} conversion${waiting === 1 ? '' : 's'} waiting`
  const busy = queues.filter((queue) => queue.waiting > 0)
  const waits = busy.flatMap(({ estimated_wait_seconds: wait }) => (wait === null ? [] : [wait]))
  if (waits.length < busy.length) {
    return load
  }
  // Whole seconds, at least one: "about 0 seconds" reads as no wait at all.
  return `${load} • Wait about ${formatDuration(Math.max(1, Math.ceil(Math.max(...waits))))}`
}

/** A stored file's size and expiry: `"48.2 kB • Expires 2:30 PM"`. */
export const fileDetailsText = (file: Pick<FileOut, 'size' | 'expires_at'>, now: Date) =>
  `${formatBytes(file.size)} • Expires ${formatDateTime(new Date(file.expires_at), now)}`

/** The upload part of a file's description; a failed upload is reported through `errorLabel`. */
export function uploadStatusText(upload: UploadState, now: Date, detected?: string) {
  switch (upload.status) {
    case 'idle':
      return 'Waiting to upload'
    case 'hashing':
    case 'uploading': {
      const verb = upload.status === 'hashing' ? 'Preparing' : 'Uploading'
      return upload.progress === null ? verb : `${verb} ${upload.progress}%`
    }
    case 'ready': {
      const expires = `Expires ${formatDateTime(new Date(upload.expiresAt), now)}`
      return ['Ready', detected && `Detected ${detected}`, expires].filter(Boolean).join(' • ')
    }
    case 'expired':
      return 'Expired'
    case 'error':
      return undefined
  }
}

/**
 * The name of a download: the target's `label`, plus "(ZIP)" when the result came zipped (a target
 * that makes several files, such as a multi-page PDF to PNG).
 */
export function downloadLabel(label: string, resultFormat: string | undefined) {
  return resultFormat === 'zip' ? `${label} (ZIP)` : label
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
