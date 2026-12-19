import type { components } from '@/lib/api/schema'
import { extensionOf } from '@/lib/fileFormats'

type FormatRow = components['schemas']['FormatRow']

/** The format a file name's extension names; `undefined` when no format or several list it. */
export function sourceFormatOf(fileName: string, rows: FormatRow[] | undefined) {
  const extension = extensionOf(fileName)
  const matches = rows?.filter((row) => row.extensions.includes(extension)) ?? []
  return matches.length === 1 ? matches[0]?.format : undefined
}

/** The targets `format` converts to right now. */
export function targetsOf(format: string | undefined, rows: FormatRow[] | undefined) {
  const row = rows?.find((candidate) => candidate.format === format)
  return (
    row?.targets
      .filter((target) => target.available)
      .map((target) => ({ format: target.format, label: target.label })) ?? []
  )
}

/** The `picked` targets `source` converts to right now, in pick order. */
export function convertibleTargets(
  picked: string[],
  source: string | undefined,
  rows: FormatRow[] | undefined,
) {
  const available = new Set(targetsOf(source, rows).map(({ format }) => format))
  return picked.filter((target) => available.has(target))
}
