import { useQueries } from '@tanstack/react-query'
import { useEffect } from 'react'
import { ConversionRow, RowButton, stateOfWorkspaceConversion } from '@/components/ConversionRow'
import { FileUploadPreviewItem } from '@/components/FileUpload'
import { FormatPicker } from '@/components/FormatPicker'
import { useUpload } from '@/hooks/useUpload'
import { useWorkspace, type WorkspaceItem } from '@/hooks/useWorkspace'
import { useAppContext } from '@/lib/api/AppContext'
import { conversionQuery } from '@/lib/converter/conversionState'
import { detectedLabel, targetLabel, uploadStatusText } from '@/lib/converter/describe'
import { convertibleTargets, sourceFormatOf } from '@/lib/converter/targets'
import type { UploadState } from '@/lib/converter/types'

const UPLOAD_STATUS = {
  idle: undefined,
  hashing: 'uploading',
  uploading: 'uploading',
  ready: 'success',
  error: 'error',
} as const

function uploadView(
  name: string,
  upload: UploadState,
  detected: string | undefined,
  retry: () => void,
) {
  return {
    status: UPLOAD_STATUS[upload.status],
    errorLabel: upload.status === 'error' ? upload.message : undefined,
    progress:
      upload.status === 'hashing' || upload.status === 'uploading' ? upload.progress : undefined,
    progressLabel: `Uploading ${name}`,
    text: uploadStatusText(upload, detected),
    actions: upload.status === 'error' ? <RowButton onClick={retry}>Retry</RowButton> : null,
  }
}

/**
 * One file of the workspace: uploads it, offers its formats and lists one row per format. Restored
 * conversions (`file` is `null`) only show their rows.
 */
export function WorkspaceRow({ item }: { item: WorkspaceItem }) {
  const { key, file, conversions } = item
  const { setUploaded, setTargets, remove, retry } = useWorkspace()
  const rows = useAppContext().formats.data?.formats
  const { state: uploadState, upload, abort } = useUpload()
  const live = useQueries({ queries: conversions.map(({ id }) => conversionQuery(id)) })
  const isUploaded = item.uploaded !== null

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

  const source = item.uploaded?.format ?? sourceFormatOf(item.name, rows)
  const pending = convertibleTargets(item.targets, source, rows)
  const started = new Map(
    conversions.map((conversion, index) => [
      conversion.target,
      stateOfWorkspaceConversion(conversion, live[index]?.data).status,
    ]),
  )

  const formats =
    conversions.length > 0 || pending.length > 0 ? (
      <ul aria-label={`Formats for ${item.name}`} className="flex flex-col gap-2">
        {conversions.map((conversion) => (
          <ConversionRow
            key={conversion.key}
            name={item.name}
            conversion={conversion}
            onRetry={file ? () => retry(key, conversion.key) : undefined}
          />
        ))}
        {pending.map((target) => (
          <li key={target} className="text-muted-foreground text-sm">
            {targetLabel(target, rows)} • Will convert
          </li>
        ))}
      </ul>
    ) : null

  if (!file) {
    return (
      <FileUploadPreviewItem role="listitem" name={item.name} getDescription={() => ''}>
        {formats}
      </FileUploadPreviewItem>
    )
  }

  const shownUpload: UploadState = item.uploaded
    ? { status: 'ready', ...item.uploaded }
    : uploadState
  const { text, ...shown } = uploadView(
    item.name,
    shownUpload,
    detectedLabel(item.name, item.uploaded?.format, rows),
    retryUpload,
  )

  return (
    <FileUploadPreviewItem
      role="listitem"
      file={file}
      getDescription={({ type, size }) => [type, size, text].filter(Boolean).join(' • ')}
      onRemove={() => remove(key)}
      {...shown}
    >
      {shownUpload.status === 'error' ? null : (
        <FormatPicker
          fileName={item.name}
          source={source}
          pending={pending}
          started={started}
          onPendingChange={(targets) => setTargets(key, targets)}
        />
      )}
      {formats}
    </FileUploadPreviewItem>
  )
}
