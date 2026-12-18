import { useMutation } from '@tanstack/react-query'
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
import { messageOf } from '@/lib/api/errors'
import { startConversion } from '@/lib/converter/startConversion'
import { targetsOf } from '@/lib/converter/targets'
import type { UploadResult } from '@/lib/converter/types'

export type WorkspaceItem = {
  key: string
  name: string
  /** `null` for a restored conversion: its file is not in this tab. */
  file: File | null
  uploaded: UploadResult | null
  target: string | null
  /** The file's one conversion; `id` is `null` until the server accepts it. */
  conversion: { target: string; id: string | null; error: string | null } | null
}

export type Workspace = {
  items: WorkspaceItem[]
  /** Items `convert()` would start now. */
  convertible: number
  add(files: File[]): void
  remove(key: string): void
  setUploaded(key: string, result: UploadResult): void
  setTarget(key: string, target: string | null): void
  /** Starts every uploaded item whose target its detected format can still produce. */
  convert(): void
  /** Starts the item's conversion again with the same target. */
  retry(key: string): void
}

const WorkspaceContext = createContext<Workspace | null>(null)

function change(
  items: WorkspaceItem[],
  key: string,
  edit: (item: WorkspaceItem) => WorkspaceItem,
): WorkspaceItem[] {
  return items.some((item) => item.key === key)
    ? items.map((item) => (item.key === key ? edit(item) : item))
    : items
}

/** Holds the files being converted and the actions on them; read it with `useWorkspace`. */
export function WorkspaceProvider({ children }: { children: ReactNode }) {
  const rows = useAppContext().formats.data?.formats
  const [items, setItems] = useState<WorkspaceItem[]>([])
  const counter = useRef(0)
  // Every conversion id an item has held, so a removed or retried one is not restored again.
  const seen = useRef(new Set<string>())
  const restored = useRestoredConversions()
  useConversionEvents()

  const nextKey = useCallback(() => {
    counter.current += 1
    return `file-${counter.current}`
  }, [])

  const add = useCallback(
    (files: File[]) => {
      const added = files.map(
        (file): WorkspaceItem => ({
          key: nextKey(),
          name: file.name,
          file,
          uploaded: null,
          target: null,
          conversion: null,
        }),
      )
      setItems((current) => [...current, ...added])
    },
    [nextKey],
  )

  const remove = useCallback((key: string) => {
    setItems((current) => current.filter((item) => item.key !== key))
  }, [])

  // Keeps its identity across renders: a row's upload effect depends on it.
  const setUploaded = useCallback((key: string, result: UploadResult) => {
    setItems((current) => change(current, key, (item) => ({ ...item, uploaded: result })))
  }, [])

  const setTarget = useCallback((key: string, target: string | null) => {
    setItems((current) => change(current, key, (item) => ({ ...item, target })))
  }, [])

  // A retry reuses the variables, so every attempt of one start sends the same idempotency key.
  const { mutateAsync: submit } = useMutation({
    mutationFn: (input: Parameters<typeof startConversion>[0]) => startConversion(input),
  })

  const start = useCallback(
    (key: string, fileId: string, target: string) => {
      setItems((current) =>
        change(current, key, (item) => ({
          ...item,
          target: null,
          conversion: { target, id: null, error: null },
        })),
      )
      submit({ fileId, target, idempotencyKey: crypto.randomUUID() })
        .then((id) => {
          seen.current.add(id)
          setItems((current) =>
            change(
              // The restored list can show the conversion before this promise resolves.
              current.filter((item) => item.file !== null || item.conversion?.id !== id),
              key,
              (item) =>
                item.conversion ? { ...item, conversion: { ...item.conversion, id } } : item,
            ),
          )
        })
        .catch((error: unknown) => {
          setItems((current) =>
            change(current, key, (item) =>
              item.conversion
                ? { ...item, conversion: { ...item.conversion, error: messageOf(error) } }
                : item,
            ),
          )
        })
    },
    [submit],
  )

  const convertible = useMemo(
    () =>
      items.flatMap((item) =>
        item.uploaded &&
        item.target !== null &&
        targetsOf(item.uploaded.format, rows).some(({ format }) => format === item.target)
          ? [{ key: item.key, fileId: item.uploaded.fileId, target: item.target }]
          : [],
      ),
    [items, rows],
  )

  const convert = useCallback(() => {
    for (const { key, fileId, target } of convertible) {
      start(key, fileId, target)
    }
  }, [convertible, start])

  const retry = useCallback(
    (key: string) => {
      const item = items.find((candidate) => candidate.key === key)
      if (item?.uploaded && item.conversion) {
        start(key, item.uploaded.fileId, item.conversion.target)
      }
    },
    [items, start],
  )

  useEffect(() => {
    const added = restored
      .filter((entry) => !seen.current.has(entry.conversionId))
      .map((entry): WorkspaceItem => {
        seen.current.add(entry.conversionId)
        return {
          key: nextKey(),
          name: entry.name,
          file: null,
          uploaded: null,
          target: null,
          conversion: { target: entry.target, id: entry.conversionId, error: null },
        }
      })
    if (added.length > 0) {
      setItems((current) => [...current, ...added])
    }
  }, [restored, nextKey])

  const workspace = useMemo(
    (): Workspace => ({
      items,
      convertible: convertible.length,
      add,
      remove,
      setUploaded,
      setTarget,
      convert,
      retry,
    }),
    [items, convertible, add, remove, setUploaded, setTarget, convert, retry],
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
