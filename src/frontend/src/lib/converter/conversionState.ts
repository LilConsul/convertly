import { queryOptions, skipToken } from '@tanstack/react-query'
import { api } from '@/lib/api/client'
import { messageOf, statusOf } from '@/lib/api/errors'
import type { components } from '@/lib/api/schema'
import type { ConversionState } from './types'

type ConversionOut = components['schemas']['ConversionOut']
type DoneEventOut = components['schemas']['DoneEventOut']
type ProgressEventOut = components['schemas']['ProgressEventOut']

// The `Retry-After` the API sends when it queues a conversion or requests its cancel.
const POLL_INTERVAL_MS = 1000

/** Whether the conversion ended: done, failed or cancelled. */
export const isFinished = (state: ConversionState | undefined) =>
  state?.status === 'done' ||
  state?.status === 'failed' ||
  state?.status === 'cancelled' ||
  state?.status === 'expired'

/** Whether the API takes a cancel for the conversion now: it is queued or running. */
export const isCancellable = (state: ConversionState | undefined) =>
  state?.status === 'queued' || state?.status === 'running'

/**
 * Whether `error` ends the conversion for this tab: a 4xx other than 429 answers the same however
 * often it is asked (the conversion is gone, or the session that owned it). 429, 5xx and network
 * failures may pass.
 */
export function endsConversion(error: unknown) {
  const status = statusOf(error)
  return status !== undefined && status >= 400 && status < 500 && status !== 429
}

/** The state of a conversion the API answered `error` for. */
export const stateOfError = (error: unknown): ConversionState => ({
  status: 'failed',
  message: messageOf(error),
})

async function fetchState(id: string) {
  const { data, error } = await api.GET('/api/v1/conversions/{conversion_id}', {
    params: { path: { conversion_id: id } },
  })
  if (error && endsConversion(error)) {
    return stateOfError(error)
  }
  if (error) {
    throw error
  }
  return stateOfConversion(data)
}

/**
 * A conversion's `ConversionState` in the cache. It is not an `$api` query: `useConversionEvents`
 * writes it from the event stream, where one event is enough to build it. Only while `polling`,
 * once the stream has closed for good, is it fetched, every second until the conversion finished;
 * a final error counts as failed, any other is asked again.
 */
export const conversionQuery = (id: string | null, polling = false) =>
  queryOptions<ConversionState>({
    queryKey: ['conversion', id],
    queryFn: polling && id !== null ? () => fetchState(id) : skipToken,
    refetchInterval: (query) => (isFinished(query.state.data) ? false : POLL_INTERVAL_MS),
  })

/** The state of an unfinished conversion. */
export function stateOfProgress({
  stage,
  percent,
  queue_position,
  estimated_start,
}: Pick<
  ProgressEventOut,
  'stage' | 'percent' | 'queue_position' | 'estimated_start'
>): ConversionState {
  return stage === 'queued'
    ? { status: 'queued', position: queue_position, estimatedStart: estimated_start ?? null }
    : { status: 'running', percent }
}

/** The state of a finished conversion. */
export function stateOfDone({
  status,
  result,
  errors,
}: Pick<DoneEventOut, 'status' | 'result' | 'errors'>): ConversionState {
  if (status === 'cancelled') {
    return { status: 'cancelled' }
  }
  if (status === 'succeeded' && result) {
    return { status: 'done', resultFileId: result.file_id }
  }
  if (status === 'succeeded') {
    return { status: 'failed', message: 'The conversion finished without a result.' }
  }
  return { status: 'failed', message: errors[0]?.message ?? 'The conversion failed.' }
}

const FINISHED: ReadonlySet<ConversionOut['status']> = new Set(['succeeded', 'failed', 'cancelled'])

export function stateOfConversion(conversion: ConversionOut): ConversionState {
  if (FINISHED.has(conversion.status)) {
    return stateOfDone(conversion)
  }
  if (conversion.cancel_requested) {
    return { status: 'cancelling' }
  }
  return stateOfProgress({
    ...conversion.progress,
    queue_position: conversion.queue.position,
    estimated_start: conversion.queue.estimated_start,
  })
}
