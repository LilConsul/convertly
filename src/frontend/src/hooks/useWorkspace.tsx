import { useMutation, useQueries, useQueryClient } from '@tanstack/react-query'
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
import { useRestoredConversions } from '@/hooks/useRestoredConversions'
import { useAppContext } from '@/lib/api/AppContext'
import { hasErrorCode, messageOf } from '@/lib/api/errors'
import { cancelConversion } from '@/lib/converter/cancelConversion'
import { conversionQuery, isCancellable, isFinished } from '@/lib/converter/conversionState'
import { startConversion } from '@/lib/converter/startConversion'
import { convertibleTargets } from '@/lib/converter/targets'
import type { UploadResult } from '@/lib/converter/types'

/** One started format of a file; `id` is `null` until the server accepts it. */
export type WorkspaceConversion = {
  key: string
  target: string
  id: string | null
  /** Not sent yet: the session has `max_active_conversions` queued or running. */
  waiting: boolean
  error: string | null
}

export type WorkspaceItem = {
  key: string
  name: string
  /** `null` for restored conversions: their file is not in this tab. */
  file: File | null
  uploaded: UploadResult | null
  /** The source file of restored conversions, which groups them; `null` for a file of this tab. */
  restoredFileId: string | null
  /** Formats picked and not started yet, in pick order. */
  targets: string[]
  /** Started formats, in start order. */
  conversions: WorkspaceConversion[]
}

export type Workspace = {
  items: WorkspaceItem[]
  /** (file, format) pairs `convert()` would start now. */
  convertible: number
  add(files: File[]): void
  /** Cancels the item's queued or running conversions, then drops it. */
  remove(key: string): void
  setUploaded(key: string, result: UploadResult): void
  setTargets(key: string, targets: string[]): void
  /** Queues every picked format the uploaded file's detected format can still produce; each starts once a slot frees. */
  convert(): void
  /** Queues one conversion of the item again with the same target. */
  retry(key: string, conversionKey: string): void
}

const WorkspaceContext = createContext<Workspace | null>(null)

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
            restoredFileId: entry.fileId,
            targets: [],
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
    (target: string, id: string | null = null): WorkspaceConversion => {
      conversionCounter.current += 1
      return {
        key: `conversion-${conversionCounter.current}`,
        target,
        id,
        waiting: id === null,
        error: null,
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
          restoredFileId: null,
          targets: [],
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
      for (const { id } of item?.conversions ?? []) {
        const state =
          id === null ? undefined : queryClient.getQueryData(conversionQuery(id).queryKey)
        if (id !== null && isCancellable(state)) {
          // The row is gone, so a refused cancel has nobody to tell.
          cancelConversion(id).catch(() => undefined)
        }
      }
      setItems((current) => current.filter((candidate) => candidate.key !== key))
    },
    [queryClient],
  )

  // Keeps its identity across renders: a row's upload effect depends on it.
  const setUploaded = useCallback((key: string, result: UploadResult) => {
    setItems((current) => changeItem(current, key, (item) => ({ ...item, uploaded: result })))
  }, [])

  const setTargets = useCallback((key: string, targets: string[]) => {
    setItems((current) => changeItem(current, key, (item) => ({ ...item, targets })))
  }, [])

  // A retry reuses the variables, so every attempt of one start sends the same idempotency key.
  const { mutateAsync: submit } = useMutation({
    mutationFn: (input: Parameters<typeof startConversion>[0]) => startConversion(input),
  })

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
      submit({ fileId, target: conversion.target, idempotencyKey: crypto.randomUUID() })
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
        })
        .catch((error: unknown) => {
          const full = hasErrorCode(error, 'active_conversions_limit')
          if (full) {
            // The refused start itself was counted as active.
            setCeiling(activeRef.current - 1)
          }
          setItems((current) =>
            changeConversion(current, key, conversion.key, (started) =>
              full ? { ...started, waiting: true } : { ...started, error: messageOf(error) },
            ),
          )
        })
    },
    [submit],
  )

  const convertible = useMemo(
    () =>
      items.flatMap((item) => {
        if (!item.uploaded) {
          return []
        }
        const targets = convertibleTargets(item.targets, item.uploaded.format, rows)
        return targets.length > 0 ? [{ key: item.key, fileId: item.uploaded.fileId, targets }] : []
      }),
    [items, rows],
  )

  // New and retried conversions wait here; the effect below sends them as slots free.
  const convert = useCallback(() => {
    for (const { key, targets } of convertible) {
      const added = targets.map((target) => nextConversion(target))
      setItems((current) =>
        changeItem(current, key, (item) => ({
          ...item,
          targets: [],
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
      })),
    )
  }, [])

  useEffect(() => {
    const free = Math.min(maxActive, ceiling ?? Number.POSITIVE_INFINITY) - active
    const next = items
      .flatMap(({ key, uploaded, conversions }) =>
        uploaded
          ? conversions
              .filter(({ waiting }) => waiting)
              .map((conversion) => ({ key, fileId: uploaded.fileId, conversion }))
          : [],
      )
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
  }, [items, active, maxActive, ceiling, start])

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
      conversion: nextConversion(entry.target, entry.conversionId),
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
      convert,
      retry,
    }),
    [items, convertible, add, remove, setUploaded, setTargets, convert, retry],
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
