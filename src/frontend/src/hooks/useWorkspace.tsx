import { type QueryClient, useMutation, useQueries, useQueryClient } from '@tanstack/react-query'
import {
  createContext,
  type ReactNode,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
} from 'react'
import { useConversionEvents } from '@/hooks/useConversionEvents'
import { useNow } from '@/hooks/useNow'
import { useRestoredConversions } from '@/hooks/useRestoredConversions'
import { useAppContext } from '@/lib/api/AppContext'
import { hasErrorCode, messageOf, messagesByField } from '@/lib/api/errors'
import { refreshUsage } from '@/lib/api/usage'
import { cancelConversion } from '@/lib/converter/cancelConversion'
import { conversionOptions } from '@/lib/converter/conversionOptions'
import {
  conversionQuery,
  isCancellable,
  isFinished,
  stateOfConversion,
} from '@/lib/converter/conversionState'
import { deleteFile } from '@/lib/converter/deleteFile'
import { startConversion } from '@/lib/converter/startConversion'
import { convertibleTargets } from '@/lib/converter/targets'
import type { UploadResult } from '@/lib/converter/types'
import type { OptionValues } from '@/lib/options'
import { hasPassed } from '@/lib/time'
import { pickEntries } from '@/lib/utils'

/** One started format of a file; `id` is `null` until the server accepts it. */
export type WorkspaceConversion = {
  key: string
  target: string
  id: string | null
  /** Not sent yet: the session has `max_active_conversions` queued or running. */
  waiting: boolean
  error: string | null
  /** What its start sends, and a retry sends again. */
  options: OptionValues
  /** The API's messages by option name when it refused the start with `invalid_options`, else `null`. */
  optionErrors: Readonly<Record<string, string>> | null
}

export type WorkspaceItem = {
  key: string
  name: string
  /** `null` for restored conversions: their file is not in this tab. */
  file: File | null
  uploaded: UploadResult | null
  /** The API answered a start `404 not_found`: the upload is gone before its `expiresAt`. */
  sourceGone: boolean
  /** The source file of restored conversions, which groups them; `null` for a file of this tab. */
  restoredFileId: string | null
  /** Why the last `remove` could not delete the item's files; the item stays until one can. */
  deleteError: string | null
  /** A `remove` is still cancelling and deleting; nothing may start from the file meanwhile. */
  deleting: boolean
  /** Formats picked and not started yet, in pick order. */
  targets: string[]
  /** The options set for each picked format, until it starts. */
  targetOptions: Readonly<Record<string, OptionValues>>
  /** Started formats, in start order. */
  conversions: WorkspaceConversion[]
}

export type Workspace = {
  items: WorkspaceItem[]
  /** (file, format) pairs `convert()` would start now. */
  convertible: number
  add(files: File[]): void
  /**
   * Cancels the item's queued or running conversions, deletes its upload and results on the server
   * unless another item holds them, then drops it; a refused delete keeps it with `deleteError`.
   */
  remove(key: string): void
  setUploaded(key: string, result: UploadResult): void
  setTargets(key: string, targets: string[]): void
  setTargetOptions(key: string, target: string, values: OptionValues): void
  /** Changes the options a failed conversion's retry sends. */
  setConversionOptions(key: string, conversionKey: string, values: OptionValues): void
  /** Queues every picked format the uploaded file's detected format can still produce; each starts once a slot frees. */
  convert(): void
  /** Queues one conversion of the item again with the same target and options. */
  retry(key: string, conversionKey: string): void
}

const WorkspaceContext = createContext<Workspace | null>(null)

/** The item's upload while conversions can still start from it, else `null`. */
export function liveUpload(item: WorkspaceItem, now: number): UploadResult | null {
  if (!item.uploaded || item.sourceGone || hasPassed(item.uploaded.expiresAt, now)) {
    return null
  }
  return item.uploaded
}

// Longer than a worker takes to stop; past it the delete is tried anyway and may be refused.
const CANCEL_WAIT_MS = 10_000

/** Resolves once every conversion in `ids` is finished in the cache, or after `CANCEL_WAIT_MS`. */
function whenFinished(ids: string[], queryClient: QueryClient) {
  const allFinished = () =>
    ids.every((id) => isFinished(queryClient.getQueryData(conversionQuery(id).queryKey)))
  return new Promise<void>((resolve) => {
    const done = () => {
      clearTimeout(timeout)
      unsubscribe()
      resolve()
    }
    const timeout = setTimeout(done, CANCEL_WAIT_MS)
    // The stream or `useConversion`'s poll writes the final state while the row stays mounted.
    const unsubscribe = queryClient.getQueryCache().subscribe(() => {
      if (allFinished()) {
        done()
      }
    })
    if (allFinished()) {
      done()
    }
  })
}

/**
 * Stops each queued or running conversion and resolves once all have ended: the API frees a file
 * in the same step that finishes the last conversion using it, so the delete that follows succeeds.
 */
async function cancelUnfinished(conversions: WorkspaceConversion[], queryClient: QueryClient) {
  const ids = conversions.flatMap(({ id }) =>
    id !== null && isCancellable(queryClient.getQueryData(conversionQuery(id).queryKey))
      ? [id]
      : [],
  )
  // The item is on its way out, so a refused cancel has nobody to tell.
  await Promise.allSettled(
    ids.map(async (id) =>
      queryClient.setQueryData(
        conversionQuery(id).queryKey,
        stateOfConversion(await cancelConversion(id)),
      ),
    ),
  )
  await whenFinished(ids, queryClient)
}

/** The item's files on the server: its source and the result of each done conversion. */
function fileIdsOf(item: WorkspaceItem, queryClient: QueryClient): string[] {
  const source = item.uploaded?.fileId ?? item.restoredFileId
  const results = item.conversions.flatMap(({ id }) => {
    const state = id === null ? undefined : queryClient.getQueryData(conversionQuery(id).queryKey)
    return state?.status === 'done' ? [state.resultFileId] : []
  })
  return source === null ? results : [source, ...results]
}

/** The item without what it has not started yet: its picks and its formats waiting for a slot. */
const withoutUnstarted = (item: WorkspaceItem): WorkspaceItem => ({
  ...item,
  targets: [],
  targetOptions: {},
  conversions: item.conversions.filter(({ waiting }) => !waiting),
})

/** Deletes the files in parallel; the first failure's message, or `null` once all are gone. */
async function deleteFiles(ids: string[]): Promise<string | null> {
  const outcomes = await Promise.allSettled(ids.map(deleteFile))
  const failure = outcomes.find((outcome) => outcome.status === 'rejected')
  return failure ? messageOf(failure.reason) : null
}

function changeItem(
  items: WorkspaceItem[],
  key: string,
  edit: (item: WorkspaceItem) => WorkspaceItem,
): WorkspaceItem[] {
  return items.some((item) => item.key === key)
    ? items.map((item) => (item.key === key ? edit(item) : item))
    : items
}

function changeConversion(
  items: WorkspaceItem[],
  key: string,
  conversionKey: string,
  edit: (conversion: WorkspaceConversion) => WorkspaceConversion,
): WorkspaceItem[] {
  return changeItem(items, key, (item) => ({
    ...item,
    conversions: item.conversions.map((conversion) =>
      conversion.key === conversionKey ? edit(conversion) : conversion,
    ),
  }))
}

/**
 * The items after the API refused a start with `error`. Over the active limit, or with the source
 * file gone (`not_found`, which also marks the item `sourceGone`), the conversion waits to be sent
 * again; any other refusal is its error.
 */
function withRefusedStart(
  items: WorkspaceItem[],
  key: string,
  conversionKey: string,
  error: unknown,
): WorkspaceItem[] {
  if (hasErrorCode(error, 'not_found')) {
    const marked = changeItem(items, key, (item) => ({ ...item, sourceGone: true }))
    return changeConversion(marked, key, conversionKey, (started) => ({
      ...started,
      waiting: true,
    }))
  }
  if (hasErrorCode(error, 'active_conversions_limit')) {
    return changeConversion(items, key, conversionKey, (started) => ({ ...started, waiting: true }))
  }
  const optionErrors = hasErrorCode(error, 'invalid_options')
    ? messagesByField(error, 'invalid_options', 'options.')
    : null
  // Each field's message shows under it, so the status only points there instead of repeating one.
  const message =
    optionErrors && Object.keys(optionErrors).length > 0
      ? 'Check the options below.'
      : messageOf(error)
  return changeConversion(items, key, conversionKey, (started) => ({
    ...started,
    error: message,
    optionErrors,
  }))
}

/** Drops conversion `id` from restored items, and a restored item left without any. */
function withoutRestored(items: WorkspaceItem[], id: string): WorkspaceItem[] {
  return items.flatMap((item) => {
    if (item.restoredFileId === null || !item.conversions.some((c) => c.id === id)) {
      return [item]
    }
    const conversions = item.conversions.filter((conversion) => conversion.id !== id)
    return conversions.length > 0 ? [{ ...item, conversions }] : []
  })
}

type RestoredEntry = ReturnType<typeof useRestoredConversions>[number]

/** Adds each restored conversion to the restored item of its file, or to a new one. */
function withRestored(
  items: WorkspaceItem[],
  restored: { entry: RestoredEntry; conversion: WorkspaceConversion }[],
  nextKey: () => string,
): WorkspaceItem[] {
  let next = items
  for (const { entry, conversion } of restored) {
    const owner = next.find((item) => item.restoredFileId === entry.fileId)
    next = owner
      ? changeItem(next, owner.key, (item) => ({
          ...item,
          conversions: [...item.conversions, conversion],
        }))
      : [
          ...next,
          {
            key: nextKey(),
            name: entry.name,
            file: null,
            uploaded: null,
            sourceGone: false,
            deleteError: null,
            deleting: false,
            restoredFileId: entry.fileId,
            targets: [],
            targetOptions: {},
            conversions: [conversion],
          },
        ]
  }
  return next
}

/**
 * How many of the items' conversions count against `max_active_conversions`: queued or running,
 * and also a start in flight or one whose state has not arrived yet.
 */
function useActiveCount(items: WorkspaceItem[]) {
  const ids = items.flatMap((item) => item.conversions.flatMap(({ id }) => (id ? [id] : [])))
  const states = useQueries({
    queries: ids.map((id) => conversionQuery(id)),
    combine: (results) => new Map(ids.map((id, index) => [id, results[index]?.data])),
  })
  return items
    .flatMap((item) => item.conversions)
    .filter((conversion) => {
      if (conversion.waiting || conversion.error !== null) {
        return false
      }
      return !isFinished(conversion.id === null ? undefined : states.get(conversion.id))
    }).length
}

/** Holds the files being converted and the actions on them; read it with `useWorkspace`. */
export function WorkspaceProvider({ children }: { children: ReactNode }) {
  const { formats, limits } = useAppContext()
  const rows = formats.data?.formats
  const maxActive = limits.data?.max_active_conversions ?? Number.POSITIVE_INFINITY
  const queryClient = useQueryClient()
  const [items, setItems] = useState<WorkspaceItem[]>([])
  // Lets `remove` read the items without changing identity with them.
  const latest = useRef(items)
  useEffect(() => {
    latest.current = items
  }, [items])
  const counter = useRef(0)
  const conversionCounter = useRef(0)
  // Every conversion id an item has held, so a removed or retried one is not restored again.
  const seen = useRef(new Set<string>())
  const restored = useRestoredConversions()
  useConversionEvents()

  const nextKey = useCallback(() => {
    counter.current += 1
    return `file-${counter.current}`
  }, [])

  const nextConversion = useCallback(
    (
      target: string,
      { id = null, options = {} }: { id?: string | null; options?: OptionValues } = {},
    ): WorkspaceConversion => {
      conversionCounter.current += 1
      return {
        key: `conversion-${conversionCounter.current}`,
        target,
        id,
        waiting: id === null,
        error: null,
        options,
        optionErrors: null,
      }
    },
    [],
  )

  const add = useCallback(
    (files: File[]) => {
      const added = files.map(
        (file): WorkspaceItem => ({
          key: nextKey(),
          name: file.name,
          file,
          uploaded: null,
          sourceGone: false,
          deleteError: null,
          deleting: false,
          restoredFileId: null,
          targets: [],
          targetOptions: {},
          conversions: [],
        }),
      )
      setItems((current) => [...current, ...added])
    },
    [nextKey],
  )

  const remove = useCallback(
    (key: string) => {
      const item = latest.current.find((candidate) => candidate.key === key)
      if (!item) {
        return
      }
      const held = new Set(
        latest.current
          .filter((other) => other.key !== key)
          .flatMap((other) => fileIdsOf(other, queryClient)),
      )
      const ids = fileIdsOf(item, queryClient).filter((id) => !held.has(id))
      const drop = () => setItems((current) => current.filter((other) => other.key !== key))
      const cancelled = cancelUnfinished(item.conversions, queryClient)
      if (ids.length === 0) {
        drop()
        return
      }
      // The deletes wait for the cancels, and the slots those free must not start this item's formats.
      setItems((current) =>
        changeItem(current, key, (other) => ({
          ...withoutUnstarted(other),
          deleteError: null,
          deleting: true,
        })),
      )
      // Neither step rejects: a refused cancel is dropped and a refused delete becomes `deleteError`.
      void cancelled
        .then(() => deleteFiles(ids))
        .then((failure) => {
          // Even a refused delete may have removed some of the files.
          void refreshUsage(queryClient)
          if (failure === null) {
            drop()
            return
          }
          setItems((current) =>
            changeItem(current, key, (other) => ({
              ...other,
              deleteError: failure,
              deleting: false,
            })),
          )
        })
    },
    [queryClient],
  )

  // Keeps its identity across renders: a row's upload effect depends on it.
  const setUploaded = useCallback(
    (key: string, result: UploadResult) => {
      setItems((current) =>
        changeItem(current, key, (item) => ({ ...item, uploaded: result, sourceGone: false })),
      )
      void refreshUsage(queryClient)
    },
    [queryClient],
  )

  const setTargets = useCallback((key: string, targets: string[]) => {
    setItems((current) =>
      changeItem(current, key, (item) => ({
        ...item,
        targets,
        targetOptions: pickEntries(item.targetOptions, targets),
      })),
    )
  }, [])

  const setTargetOptions = useCallback((key: string, target: string, values: OptionValues) => {
    setItems((current) =>
      changeItem(current, key, (item) => ({
        ...item,
        targetOptions: { ...item.targetOptions, [target]: values },
      })),
    )
  }, [])

  const setConversionOptions = useCallback(
    (key: string, conversionKey: string, values: OptionValues) => {
      setItems((current) =>
        changeConversion(current, key, conversionKey, (conversion) => ({
          ...conversion,
          options: values,
        })),
      )
    },
    [],
  )

  // A retry reuses the variables, so every attempt of one start sends the same idempotency key.
  const { mutateAsync: submit } = useMutation({
    mutationFn: (input: Parameters<typeof startConversion>[0]) => startConversion(input),
  })

  const now = useNow(
    items.flatMap((item) => (item.uploaded ? [Date.parse(item.uploaded.expiresAt)] : [])),
  )
  const active = useActiveCount(items)
  // Lets a refused start read the count it was refused at.
  const activeRef = useRef(active)
  useEffect(() => {
    activeRef.current = active
  }, [active])
  // The server's count when it refused a start, e.g. with another tab's conversions in it; it
  // holds the rest back until one of ours finishes.
  const [ceiling, setCeiling] = useState<number | null>(null)
  if (ceiling !== null && active < ceiling) {
    setCeiling(null)
  }

  // Sends the conversion's start; it must already be marked not waiting.
  const start = useCallback(
    (key: string, fileId: string, conversion: WorkspaceConversion) => {
      submit({
        fileId,
        target: conversion.target,
        options: conversion.options,
        idempotencyKey: crypto.randomUUID(),
      })
        .then((id) => {
          seen.current.add(id)
          setItems((current) =>
            changeConversion(
              // The restored list can show the conversion before this promise resolves.
              withoutRestored(current, id),
              key,
              conversion.key,
              (started) => ({ ...started, id }),
            ),
          )
          void refreshUsage(queryClient)
        })
        .catch((error: unknown) => {
          if (hasErrorCode(error, 'active_conversions_limit')) {
            // The refused start itself was counted as active.
            setCeiling(activeRef.current - 1)
          }
          setItems((current) => withRefusedStart(current, key, conversion.key, error))
        })
    },
    [submit, queryClient],
  )

  const convertible = useMemo(
    () =>
      items.flatMap((item) => {
        const uploaded = item.deleting ? null : liveUpload(item, now)
        if (!uploaded) {
          return []
        }
        const targets = convertibleTargets(item.targets, uploaded.format, rows).map((target) => {
          // Values set while the format was guessed from the name may belong to another converter.
          const names = conversionOptions(uploaded.format, target, formats.data).map(
            ({ name }) => name,
          )
          return { target, options: pickEntries(item.targetOptions[target] ?? {}, names) }
        })
        return targets.length > 0 ? [{ key: item.key, fileId: uploaded.fileId, targets }] : []
      }),
    [items, rows, formats.data, now],
  )

  // New and retried conversions wait here; the effect below sends them as slots free.
  const convert = useCallback(() => {
    for (const { key, targets } of convertible) {
      const added = targets.map(({ target, options }) => nextConversion(target, { options }))
      setItems((current) =>
        changeItem(current, key, (item) => ({
          ...item,
          targets: [],
          targetOptions: {},
          conversions: [...item.conversions, ...added],
        })),
      )
    }
  }, [convertible, nextConversion])

  const retry = useCallback((key: string, conversionKey: string) => {
    setItems((current) =>
      changeConversion(current, key, conversionKey, (conversion) => ({
        ...conversion,
        id: null,
        waiting: true,
        error: null,
        optionErrors: null,
      })),
    )
  }, [])

  useEffect(() => {
    const free = Math.min(maxActive, ceiling ?? Number.POSITIVE_INFINITY) - active
    const next = items
      .flatMap((item) => {
        const uploaded = item.deleting ? null : liveUpload(item, now)
        return uploaded
          ? item.conversions
              .filter(({ waiting }) => waiting)
              .map((conversion) => ({ key: item.key, fileId: uploaded.fileId, conversion }))
          : []
      })
      .slice(0, Math.max(free, 0))
    if (next.length === 0) {
      return
    }
    const sent = new Set(next.map(({ conversion }) => conversion.key))
    setItems((current) =>
      current.map((item) => ({
        ...item,
        conversions: item.conversions.map((conversion) =>
          sent.has(conversion.key) ? { ...conversion, waiting: false } : conversion,
        ),
      })),
    )
    for (const { key, fileId, conversion } of next) {
      start(key, fileId, { ...conversion, waiting: false })
    }
  }, [items, active, maxActive, ceiling, start, now])

  useEffect(() => {
    const added = restored.filter((entry) => !seen.current.has(entry.conversionId))
    if (added.length === 0) {
      return
    }
    for (const entry of added) {
      seen.current.add(entry.conversionId)
    }
    const conversions = added.map((entry) => ({
      entry,
      conversion: nextConversion(entry.target, { id: entry.conversionId }),
    }))
    setItems((current) => withRestored(current, conversions, nextKey))
  }, [restored, nextKey, nextConversion])

  const workspace = useMemo(
    (): Workspace => ({
      items,
      convertible: convertible.reduce((count, { targets }) => count + targets.length, 0),
      add,
      remove,
      setUploaded,
      setTargets,
      setTargetOptions,
      setConversionOptions,
      convert,
      retry,
    }),
    [
      items,
      convertible,
      add,
      remove,
      setUploaded,
      setTargets,
      setTargetOptions,
      setConversionOptions,
      convert,
      retry,
    ],
  )

  return <WorkspaceContext value={workspace}>{children}</WorkspaceContext>
}

/** The workspace's items and actions; throws outside `WorkspaceProvider`. */
export function useWorkspace() {
  const value = useContext(WorkspaceContext)
  if (value === null) {
    throw new Error('useWorkspace must be used inside WorkspaceProvider')
  }
  return value
}
