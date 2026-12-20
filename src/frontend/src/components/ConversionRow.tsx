import type { ReactNode } from 'react'
import { FormatOptions } from '@/components/FormatOptions'
import { Button, buttonVariants } from '@/components/ui/button'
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

export function RowButton({ onClick, children }: { onClick: () => void; children: ReactNode }) {
  return (
    <Button size="sm" variant="outline" className="pointer-coarse:min-h-11" onClick={onClick}>
      {children}
    </Button>
  )
}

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
 * One format of a file: its state, a progress bar while it runs, and the one action that state
 * allows. `onRetry` and `onOptionsChange` are `undefined` for a restored conversion, whose file
 * this tab cannot send again. A start refused for its options shows them open, so they can be fixed
 * before Retry.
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

  const start = estimatedStartText(state, new Date(now))
  const details =
    state.status === 'done' && info
      ? ` • ${fileDetailsText(info, new Date(now))}`
      : start
        ? ` • ${start}`
        : ''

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
