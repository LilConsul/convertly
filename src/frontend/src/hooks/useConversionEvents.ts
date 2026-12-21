import { type QueryClient, queryOptions, skipToken, useQueryClient } from '@tanstack/react-query'
import { useEffect } from 'react'
import { useAppContext } from '@/lib/api/AppContext'
import type { components, paths } from '@/lib/api/schema'
import { refreshUsage } from '@/lib/api/usage'
import {
  conversionQuery,
  stateOfConversion,
  stateOfDone,
  stateOfProgress,
} from '@/lib/converter/conversionState'
import type { ConversionState } from '@/lib/converter/types'

type SnapshotOut = components['schemas']['SnapshotOut']
type ProgressEventOut = components['schemas']['ProgressEventOut']
type DoneEventOut = components['schemas']['DoneEventOut']

const EVENTS_PATH = '/api/v1/events' satisfies keyof paths

/** The session's conversions from the stream's last `snapshot`, the newest 100. */
export const snapshotQuery = queryOptions<SnapshotOut['items']>({
  queryKey: ['events', 'snapshot'],
  queryFn: skipToken,
})

/** Whether the stream is up; `closed` after an error the browser does not reconnect from. */
export const streamStatusQuery = queryOptions<'open' | 'closed'>({
  queryKey: ['events', 'stream'],
  queryFn: skipToken,
})

// The browser gives up on a stream answered with an error (nginx's 502 while the API is down).
const FIRST_REOPEN_MS = 1000
const MAX_REOPEN_MS = 30_000

/** Writes what `source` reports into the cache. */
function follow(source: EventSource, queryClient: QueryClient) {
  const setState = (id: string, state: ConversionState) =>
    queryClient.setQueryData(conversionQuery(id).queryKey, state)
  // The data follows the API schema, trusted like `openapi-fetch` trusts a response body.
  source.addEventListener('snapshot', (event: MessageEvent<string>) => {
    const snapshot: SnapshotOut = JSON.parse(event.data)
    queryClient.setQueryData(snapshotQuery.queryKey, snapshot.items)
    for (const conversion of snapshot.items) {
      setState(conversion.id, stateOfConversion(conversion))
    }
    // After a reopen, `done` events sent while the stream was closed are lost.
    void refreshUsage(queryClient)
  })
  source.addEventListener('progress', (event: MessageEvent<string>) => {
    const progress: ProgressEventOut = JSON.parse(event.data)
    // A progress event carries no `cancel_requested`, so a requested cancel holds until `done`.
    queryClient.setQueryData<ConversionState>(
      conversionQuery(progress.conversion_id).queryKey,
      (previous) => (previous?.status === 'cancelling' ? previous : stateOfProgress(progress)),
    )
  })
  source.addEventListener('done', (event: MessageEvent<string>) => {
    const done: DoneEventOut = JSON.parse(event.data)
    setState(done.conversion_id, stateOfDone(done))
    // A result adds to the session's storage and the ended conversion frees a slot.
    void refreshUsage(queryClient)
  })
}

/**
 * Follows the session's conversions on one `EventSource` while the workspace is mounted, and
 * keeps each one's state in the cache for `useConversion`. The stream waits for the session,
 * because `/events` would create a second one, and reopens when the session is renewed. When it
 * closes for good, `useConversion` polls until a reopen, tried after 1 s and twice as long each
 * time up to 30 s, connects again.
 */
export function useConversionEvents() {
  const queryClient = useQueryClient()
  const { session } = useAppContext()
  const hasSession = session.isSuccess

  // biome-ignore lint/correctness/useExhaustiveDependencies: a new `dataUpdatedAt` is a renewed session, whose stream must replace the old one.
  useEffect(() => {
    if (!hasSession) {
      return
    }
    const setStatus = (status: 'open' | 'closed') =>
      queryClient.setQueryData(streamStatusQuery.queryKey, status)
    let source: EventSource
    let reopen: ReturnType<typeof setTimeout> | undefined
    let delay = FIRST_REOPEN_MS
    const connect = () => {
      source = new EventSource(EVENTS_PATH)
      source.addEventListener('open', () => {
        delay = FIRST_REOPEN_MS
        setStatus('open')
      })
      source.addEventListener('error', () => {
        if (source.readyState === EventSource.CLOSED) {
          setStatus('closed')
          reopen = setTimeout(connect, delay)
          delay = Math.min(delay * 2, MAX_REOPEN_MS)
        }
      })
      follow(source, queryClient)
    }
    connect()
    return () => {
      clearTimeout(reopen)
      source.close()
    }
  }, [queryClient, hasSession, session.dataUpdatedAt])
}
