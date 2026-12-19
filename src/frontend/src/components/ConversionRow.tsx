import type { ReactNode } from 'react'
import { Button, buttonVariants } from '@/components/ui/button'
import { Progress } from '@/components/ui/progress'
import { useAnnouncement } from '@/hooks/useAnnouncement'
import { useConversion } from '@/hooks/useConversion'
import type { WorkspaceConversion } from '@/hooks/useWorkspace'
import { useAppContext } from '@/lib/api/AppContext'
import { isCancellable } from '@/lib/converter/conversionState'
import { conversionStatusText, targetLabel } from '@/lib/converter/describe'
import type { ConversionState } from '@/lib/converter/types'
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

/**
 * One format of a file: its state, a progress bar while it runs, and the one action that state
 * allows (Cancel, Download or Retry). `onRetry` is `undefined` for a restored conversion, whose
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
  const state = stateOfWorkspaceConversion(conversion, live.state)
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
  }

  return (
    <li className="flex flex-wrap items-center gap-x-3 gap-y-1 text-sm">
      <span className="min-w-0 flex-1">
        {label} •{' '}
        <span className={cn(state.status === 'failed' && 'text-destructive')}>
          {conversionStatusText(state)}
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
