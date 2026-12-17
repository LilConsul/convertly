import { type ReactNode, useEffect } from 'react'
import { FileUploadPreviewItem } from '@/components/FileUpload'
import { TargetCards } from '@/components/TargetCards'
import { Button, buttonVariants } from '@/components/ui/button'
import { useAnnouncement } from '@/hooks/useAnnouncement'
import { useConversion } from '@/hooks/useConversion'
import { useUpload } from '@/hooks/useUpload'
import { useWorkspace, type WorkspaceItem } from '@/hooks/useWorkspace'
import { useAppContext } from '@/lib/api/AppContext'
import type { components } from '@/lib/api/schema'
import {
  conversionStatusText,
  detectedLabel,
  targetLabel,
  uploadStatusText,
} from '@/lib/converter/describe'
import { sourceFormatOf, targetsOf } from '@/lib/converter/targets'
import type { ConversionState, UploadState } from '@/lib/converter/types'
import { cn } from '@/lib/utils'

type FormatRow = components['schemas']['FormatRow']

const UPLOAD_STATUS = {
  idle: undefined,
  hashing: 'uploading',
  uploading: 'uploading',
  ready: 'success',
  error: 'error',
} as const

function RowButton({ onClick, children }: { onClick: () => void; children: ReactNode }) {
  return (
    <Button size="sm" variant="outline" className="pointer-coarse:min-h-11" onClick={onClick}>
      {children}
    </Button>
  )
}

function DownloadLink({ resultFileId }: { resultFileId: string }) {
  return (
    <a
      className={cn(buttonVariants({ size: 'sm', variant: 'outline' }), 'pointer-coarse:min-h-11')}
      href={`/api/v1/files/${resultFileId}/content`}
      download
    >
      Download
    </a>
  )
}

/** The item's conversion as the row shows it; the live state only exists once the server has an id. */
function conversionStateOf(
  conversion: WorkspaceItem['conversion'],
  live: ConversionState | undefined,
): ConversionState | undefined {
  if (conversion === null) {
    return undefined
  }
  if (conversion.error !== null) {
    return { status: 'failed', message: conversion.error }
  }
  if (conversion.id === null) {
    return { status: 'submitting' }
  }
  return live ?? { status: 'queued', position: null }
}

function conversionView(
  target: string,
  rows: FormatRow[] | undefined,
  state: ConversionState,
  controls: { cancel: () => void; cancelError: string | null; retry: (() => void) | undefined },
) {
  const label = targetLabel(target, rows)
  const failed = state.status === 'failed'
  const cancellable = state.status === 'queued' || state.status === 'running'
  // The conversion goes on after a refused cancel, so its state and Cancel stay.
  const refused = cancellable && controls.cancelError !== null
  let actions: ReactNode = null
  if (cancellable) {
    actions = <RowButton onClick={controls.cancel}>Cancel</RowButton>
  } else if (state.status === 'done') {
    actions = <DownloadLink resultFileId={state.resultFileId} />
  } else if ((failed || state.status === 'cancelled') && controls.retry) {
    actions = <RowButton onClick={controls.retry}>Retry</RowButton>
  }
  return {
    status: failed || refused ? ('error' as const) : undefined,
    errorLabel: failed
      ? state.message
      : refused
        ? `Couldn't cancel: ${controls.cancelError}`
        : undefined,
    progress: state.status === 'running' ? state.percent : undefined,
    progressLabel: `Converting to ${label}`,
    text: failed ? `To ${label}` : `To ${label} • ${conversionStatusText(state)}`,
    actions,
  }
}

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
 * One file of the workspace: uploads it, offers its targets and shows its conversion. A restored
 * conversion (`file` is `null`) only shows its state and download.
 */
export function WorkspaceRow({ item }: { item: WorkspaceItem }) {
  const { key, file, conversion } = item
  const { setUploaded, setTarget, remove, retry } = useWorkspace()
  const rows = useAppContext().formats.data?.formats
  const { state: uploadState, upload, abort } = useUpload()
  const live = useConversion(conversion?.id ?? null)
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
  const state = conversionStateOf(conversion, live.state)
  const locked = state !== undefined && state.status !== 'failed' && state.status !== 'cancelled'
  const picked =
    item.target !== null && targetsOf(source, rows).some(({ format }) => format === item.target)
      ? item.target
      : null
  const announcement = useAnnouncement(item.name, conversion?.target, state, rows, live.cancelError)

  const shownUpload: UploadState = item.uploaded
    ? { status: 'ready', ...item.uploaded }
    : uploadState
  const { text, ...shown } =
    conversion && state
      ? conversionView(conversion.target, rows, state, {
          cancel: live.cancel,
          cancelError: live.cancelError,
          retry: file ? () => retry(key) : undefined,
        })
      : uploadView(
          item.name,
          shownUpload,
          detectedLabel(item.name, item.uploaded?.format, rows),
          retryUpload,
        )

  const onRemove = () => {
    if (state?.status === 'queued' || state?.status === 'running') {
      live.cancel()
    }
    remove(key)
  }

  const announcer = (
    <p className="sr-only" aria-live="polite">
      {announcement}
    </p>
  )

  if (!file) {
    return (
      <FileUploadPreviewItem
        role="listitem"
        name={item.name}
        getDescription={() => text ?? ''}
        {...shown}
      >
        {announcer}
      </FileUploadPreviewItem>
    )
  }

  return (
    <FileUploadPreviewItem
      role="listitem"
      file={file}
      getDescription={({ type, size }) => [type, size, text].filter(Boolean).join(' • ')}
      onRemove={onRemove}
      {...shown}
    >
      {shownUpload.status === 'error' ? null : (
        <TargetCards
          fileName={item.name}
          source={source}
          value={locked ? (conversion?.target ?? null) : picked}
          locked={locked}
          onValueChange={(target) => setTarget(key, target)}
        />
      )}
      {announcer}
    </FileUploadPreviewItem>
  )
}
