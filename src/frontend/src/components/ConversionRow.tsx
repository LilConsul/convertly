import type { ReactNode } from 'react'
import { Button, buttonVariants } from '@/components/ui/button'
import { Progress } from '@/components/ui/progress'
import { useAnnouncement } from '@/hooks/useAnnouncement'
import { useConversion } from '@/hooks/useConversion'
import { useFileInfo } from '@/hooks/useFileInfo'
import { useNow } from '@/hooks/useNow'
import type { WorkspaceConversion } from '@/hooks/useWorkspace'
import { useAppContext } from '@/lib/api/AppContext'
import { isCancellable } from '@/lib/converter/conversionState'
import { conversionStatusText, fileDetailsText, targetLabel } from '@/lib/converter/describe'
import type { ConversionState } from '@/lib/converter/types'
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
  return live ?? { status: 'queued', position: null }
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

/**
 * One format of a file: its state, a progress bar while it runs, and the one action that state
 * allows (Cancel, Download, Retry or Convert again). `onRetry` is `undefined` for a restored conversion, whose
 * file this tab cannot send again.
 */
export function ConversionRow({
  name,
  conversion,
  onRetry,
}: {
  /** The file's name, for the announcement. */
  name: string
  conversion: WorkspaceConversion
  onRetry: (() => void) | undefined
}) {
  const rows = useAppContext().formats.data?.formats
  const live = useConversion(conversion.id)
  const tracked = stateOfWorkspaceConversion(conversion, live.state)
  const info = useFileInfo(tracked.status === 'done' ? tracked.resultFileId : null)
  const now = useNow(info ? [Date.parse(info.expires_at)] : [])
  const state = stateWithExpiry(tracked, info, now)
  const announcement = useAnnouncement(name, conversion.target, state, rows, live.cancelError)
  const label = targetLabel(conversion.target, rows)
  const cancellable = isCancellable(state)
  // The conversion goes on after a refused cancel, so its state and Cancel stay.
  const refused = cancellable && live.cancelError !== null

  let action: ReactNode = null
  if (cancellable) {
    action = <RowButton onClick={live.cancel}>Cancel</RowButton>
  } else if (state.status === 'done') {
    action = (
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
  } else if ((state.status === 'failed' || state.status === 'cancelled') && onRetry) {
    action = <RowButton onClick={onRetry}>Retry</RowButton>
  } else if (state.status === 'expired' && onRetry) {
    action = <RowButton onClick={onRetry}>Convert again</RowButton>
  }
  const details =
    state.status === 'done' && info ? ` • ${fileDetailsText(info, new Date(now))}` : ''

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
      {action}
      <span className="sr-only" aria-live="polite">
        {announcement}
      </span>
    </li>
  )
}
