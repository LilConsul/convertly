import { FormatOptions } from '@/components/FormatOptions'
import { RowButton } from '@/components/RowButton'
import { ShareResult } from '@/components/ShareResult'
import { buttonVariants } from '@/components/ui/button'
import { Progress } from '@/components/ui/progress'
import { useAnnouncement } from '@/hooks/useAnnouncement'
import { useConversion } from '@/hooks/useConversion'
import { useFileInfo } from '@/hooks/useFileInfo'
import { useNow } from '@/hooks/useNow'
import type { WorkspaceConversion } from '@/hooks/useWorkspace'
import { useAppContext } from '@/lib/api/AppContext'
import { isCancellable } from '@/lib/converter/conversionState'
import {
  conversionStatusText,
  estimatedStartText,
  fileDetailsText,
  targetLabel,
} from '@/lib/converter/describe'
import type { ConversionState } from '@/lib/converter/types'
import type { OptionValues } from '@/lib/options'
import { hasPassed } from '@/lib/time'
import { cn } from '@/lib/utils'

/** A conversion as its row shows it; the live state only exists once the server has an id. */
export function stateOfWorkspaceConversion(
  conversion: WorkspaceConversion,
  live: ConversionState | undefined,
): ConversionState {
  if (conversion.error !== null) {
    return { status: 'failed', message: conversion.error }
  }
  if (conversion.waiting) {
    return { status: 'waiting' }
  }
  if (conversion.id === null) {
    return { status: 'submitting' }
  }
  return live ?? { status: 'queued', position: null, estimatedStart: null }
}

/** `state`, or `expired` for a result the API no longer has (`info` `null`) or that has expired. */
function stateWithExpiry(
  state: ConversionState,
  info: { expires_at: string } | null | undefined,
  now: number,
): ConversionState {
  const gone = info === null || (info !== undefined && hasPassed(info.expires_at, now))
  return state.status === 'done' && gone ? { status: 'expired' } : state
}

/** What the row adds after the status: a result's size and expiry, or a queued start's estimate. */
function detailsText(
  state: ConversionState,
  info: Parameters<typeof fileDetailsText>[0] | null | undefined,
  now: number,
) {
  if (state.status === 'done' && info) {
    return ` • ${fileDetailsText(info, new Date(now))}`
  }
  const start = estimatedStartText(state, new Date(now))
  return start ? ` • ${start}` : ''
}

/** The one action `state` allows: Cancel, Download, Retry or Convert again; nothing for none. */
function ConversionAction({
  state,
  label,
  onCancel,
  onRetry,
}: {
  state: ConversionState
  /** The format's label, which names the download. */
  label: string
  onCancel: () => void
  onRetry: (() => void) | undefined
}) {
  if (isCancellable(state)) {
    return <RowButton onClick={onCancel}>Cancel</RowButton>
  }
  if (state.status === 'done') {
    return (
      <a
        className={cn(
          buttonVariants({ size: 'sm', variant: 'outline' }),
          'pointer-coarse:min-h-11',
        )}
        href={`/api/v1/files/${state.resultFileId}/content`}
        download
        aria-label={`Download ${label}`}
      >
        Download
      </a>
    )
  }
  if (!onRetry) {
    return null
  }
  if (state.status === 'failed' || state.status === 'cancelled') {
    return <RowButton onClick={onRetry}>Retry</RowButton>
  }
  return state.status === 'expired' ? <RowButton onClick={onRetry}>Convert again</RowButton> : null
}

/**
 * One format of a file: its state, a progress bar while it runs, the one action that state allows,
 * and Share once it is done. `onRetry` and `onOptionsChange` are `undefined` for a restored
 * conversion, whose file this tab cannot send again. A start refused for its options shows them
 * open, so they can be fixed before Retry.
 */
export function ConversionRow({
  name,
  source,
  conversion,
  onRetry,
  onOptionsChange,
}: {
  /** The file's name, for the announcement. */
  name: string
  /** The file's format, which with the target picks the options. */
  source: string | undefined
  conversion: WorkspaceConversion
  onRetry: (() => void) | undefined
  onOptionsChange: ((values: OptionValues) => void) | undefined
}) {
  const rows = useAppContext().formats.data?.formats
  const live = useConversion(conversion.id)
  const tracked = stateOfWorkspaceConversion(conversion, live.state)
  const info = useFileInfo(tracked.status === 'done' ? tracked.resultFileId : null)
  const now = useNow([
    ...(info ? [Date.parse(info.expires_at)] : []),
    ...(tracked.status === 'queued' && tracked.estimatedStart !== null
      ? [Date.parse(tracked.estimatedStart)]
      : []),
  ])
  const state = stateWithExpiry(tracked, info, now)
  const announcement = useAnnouncement(name, conversion.target, state, rows, live.cancelError)
  const label = targetLabel(conversion.target, rows)
  // The conversion goes on after a refused cancel, so its state and Cancel stay.
  const refused = isCancellable(state) && live.cancelError !== null

  const details = detailsText(state, info, now)

  return (
    <li className="flex flex-wrap items-center gap-x-3 gap-y-1 text-sm">
      <span className="min-w-0 flex-1">
        {label} •{' '}
        <span className={cn(state.status === 'failed' && 'text-destructive')}>
          {conversionStatusText(state)}
          {details}
        </span>
        {refused ? (
          <span className="text-destructive"> • Couldn't cancel: {live.cancelError}</span>
        ) : null}
      </span>
      {state.status === 'running' ? (
        <Progress
          value={state.percent}
          aria-label={`Converting ${name} to ${label}`}
          className="w-24"
        />
      ) : null}
      <ConversionAction state={state} label={label} onCancel={live.cancel} onRetry={onRetry} />
      {state.status === 'done' && conversion.id !== null ? (
        <ShareResult conversionId={conversion.id} label={label} />
      ) : null}
      <span className="sr-only" aria-live="polite">
        {announcement}
      </span>
      {state.status === 'failed' && conversion.optionErrors !== null && onOptionsChange ? (
        <div className="basis-full">
          <FormatOptions
            source={source}
            target={conversion.target}
            values={conversion.options}
            errors={conversion.optionErrors}
            defaultOpen
            onChange={onOptionsChange}
          />
        </div>
      ) : null}
    </li>
  )
}
