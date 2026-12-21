import { useQueries } from '@tanstack/react-query'
import { useEffect } from 'react'
import { ConversionRow, stateOfWorkspaceConversion } from '@/components/ConversionRow'
import { FileUploadPreviewItem } from '@/components/FileUpload'
import { FormatOptions } from '@/components/FormatOptions'
import { FormatPicker } from '@/components/FormatPicker'
import { RowButton } from '@/components/RowButton'
import { Badge } from '@/components/ui/badge'
import { useNow } from '@/hooks/useNow'
import { useUpload } from '@/hooks/useUpload'
import { liveUpload, useWorkspace, type WorkspaceItem } from '@/hooks/useWorkspace'
import { useAppContext } from '@/lib/api/AppContext'
import { conversionQuery } from '@/lib/converter/conversionState'
import { detectedLabel, targetLabel, uploadStatusText } from '@/lib/converter/describe'
import { convertibleTargets, sourceFormatOf } from '@/lib/converter/targets'
import type { UploadState } from '@/lib/converter/types'
import { cn } from '@/lib/utils'

/** Rows sit in the card, split by neutral hairlines; an error shows inside the row, not on its border. */
const ROW_CLASS = 'border-border rounded-none border-x-0 border-t-0 p-4'

const UPLOAD_STATUS = {
  idle: undefined,
  hashing: 'uploading',
  uploading: 'uploading',
  ready: 'success',
  expired: undefined,
  error: 'error',
} as const

function uploadView(
  name: string,
  upload: UploadState,
  now: number,
  detected: string | undefined,
  retry: () => void,
) {
  return {
    status: UPLOAD_STATUS[upload.status],
    errorLabel: upload.status === 'error' ? upload.message : undefined,
    progress:
      upload.status === 'hashing' || upload.status === 'uploading' ? upload.progress : undefined,
    progressLabel: `Uploading ${name}`,
    text: uploadStatusText(upload, new Date(now), detected),
    actions: <UploadAction upload={upload} onRetry={retry} />,
  }
}

/** The one action the upload allows: Retry after a failure, Upload again once it expired. */
function UploadAction({ upload, onRetry }: { upload: UploadState; onRetry: () => void }) {
  switch (upload.status) {
    case 'error':
      return <RowButton onClick={onRetry}>Retry</RowButton>
    case 'expired':
      return <RowButton onClick={onRetry}>Upload again</RowButton>
    default:
      return null
  }
}

/**
 * A running or failed upload first, so "Upload again" shows its progress and failure; then the
 * workspace's upload, `expired` once it can no longer start conversions.
 */
function shownUploadOf(item: WorkspaceItem, now: number, uploadState: UploadState): UploadState {
  const { status } = uploadState
  if (status === 'hashing' || status === 'uploading' || status === 'error') {
    return uploadState
  }
  const uploaded = liveUpload(item, now)
  if (uploaded) {
    return { status: 'ready', ...uploaded }
  }
  return item.uploaded ? { status: 'expired' } : uploadState
}

function deleteStatusText({ deleting, deleteError }: WorkspaceItem) {
  if (deleting) {
    return 'Deleting…'
  }
  return deleteError === null ? null : `Couldn't delete: ${deleteError}`
}

/**
 * One file of the workspace: uploads it, offers its formats and lists one row per format. Restored
 * conversions (`file` is `null`) only show their rows and can be deleted.
 */
export function WorkspaceRow({ item }: { item: WorkspaceItem }) {
  const { key, file, conversions } = item
  const { setUploaded, setTargets, setTargetOptions, setConversionOptions, remove, retry } =
    useWorkspace()
  const rows = useAppContext().formats.data?.formats
  const { state: uploadState, upload, abort } = useUpload()
  const live = useQueries({ queries: conversions.map(({ id }) => conversionQuery(id)) })
  const isUploaded = item.uploaded !== null
  const now = useNow(item.uploaded ? [Date.parse(item.uploaded.expiresAt)] : [])

  useEffect(() => {
    if (!file || isUploaded) {
      return
    }
    upload(file)
      .then((result) => setUploaded(key, result))
      // A failed upload reaches the row through `uploadState`.
      .catch(() => undefined)
    return abort
  }, [file, isUploaded, key, upload, abort, setUploaded])

  const retryUpload = () => {
    if (file) {
      upload(file)
        .then((result) => setUploaded(key, result))
        .catch(() => undefined)
    }
  }

  const uploadLive = liveUpload(item, now) !== null
  const source = item.uploaded?.format ?? sourceFormatOf(item.name, rows)
  const pending = convertibleTargets(item.targets, source, rows)
  const started = new Map(
    conversions.map((conversion, index) => [
      conversion.target,
      stateOfWorkspaceConversion(conversion, live[index]?.data, uploadLive).status,
    ]),
  )

  const formats =
    conversions.length > 0 || pending.length > 0 ? (
      <ul aria-label={`Formats for ${item.name}`} className="flex flex-col gap-2 sm:pl-14">
        {conversions.map((conversion) => (
          <ConversionRow
            key={conversion.key}
            name={item.name}
            source={source}
            conversion={conversion}
            uploadLive={uploadLive}
            onRetry={file && !item.deleting ? () => retry(key, conversion.key) : undefined}
            onOptionsChange={
              file ? (values) => setConversionOptions(key, conversion.key, values) : undefined
            }
          />
        ))}
        {pending.map((target) => (
          <li
            key={target}
            className="flex flex-col gap-2 rounded-md border border-dashed px-3 py-2 text-sm"
          >
            <span className="flex items-center gap-3">
              <Badge variant="outline">{targetLabel(target, rows)}</Badge>{' '}
              <span className="text-muted-foreground">Will convert</span>
            </span>
            <FormatOptions
              source={source}
              target={target}
              values={item.targetOptions[target] ?? {}}
              onChange={(values) => setTargetOptions(key, target, values)}
            />
          </li>
        ))}
      </ul>
    ) : null

  const deleteNote = (
    <p
      aria-live="polite"
      className={cn(
        'text-sm empty:hidden',
        item.deleting ? 'text-muted-foreground' : 'text-destructive',
      )}
    >
      {deleteStatusText(item)}
    </p>
  )
  const getRemoveLabel = (name: string) => `Delete ${name}`
  // A delete can wait seconds for a cancel to land, so a second one would only race it.
  const removal = item.deleting ? {} : { onRemove: () => remove(key) }

  if (!file) {
    return (
      <FileUploadPreviewItem
        role="listitem"
        className={ROW_CLASS}
        name={item.name}
        getDescription={() => ''}
        {...removal}
        getRemoveLabel={getRemoveLabel}
      >
        {deleteNote}
        {formats}
      </FileUploadPreviewItem>
    )
  }

  const shownUpload = shownUploadOf(item, now, uploadState)
  const { text, ...shown } = uploadView(
    item.name,
    shownUpload,
    now,
    detectedLabel(item.name, item.uploaded?.format, rows),
    retryUpload,
  )

  return (
    <FileUploadPreviewItem
      role="listitem"
      file={file}
      getDescription={({ type, size }) => [type, size, text].filter(Boolean).join(' • ')}
      {...removal}
      getRemoveLabel={getRemoveLabel}
      className={ROW_CLASS}
      aside={
        shownUpload.status === 'error' || item.deleting ? undefined : (
          <FormatPicker
            fileName={item.name}
            source={source}
            pending={pending}
            started={started}
            onPendingChange={(targets) => setTargets(key, targets)}
          />
        )
      }
      {...shown}
    >
      {deleteNote}
      {formats}
    </FileUploadPreviewItem>
  )
}
