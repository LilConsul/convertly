import { ArrowRight } from 'lucide-react'
import { useMemo } from 'react'
import { Badge } from '@/components/ui/badge'
import { Skeleton } from '@/components/ui/skeleton'
import { useAppContext } from '@/lib/api/AppContext'
import { isFileFormat, labelOfFileFormat } from '@/lib/fileFormats'
import { groupBy } from '@/lib/utils'

/** Every conversion the API supports, from `/api/v1/formats`. */
export function FormatList() {
  const { data, isPending, isLoadingError } = useAppContext().formats
  const targetsBySource = useMemo(
    () =>
      groupBy(
        data ?? [],
        ({ source }) => source,
        ({ target }) => target,
      ),
    [data],
  )

  if (isPending) {
    return (
      <div className="grid gap-3" aria-busy="true">
        <Skeleton className="h-7 w-2/3" />
        <Skeleton className="h-7 w-1/2" />
        <Skeleton className="h-7 w-3/5" />
      </div>
    )
  }

  if (isLoadingError) {
    return <p className="text-muted-foreground">Couldn’t load the supported formats.</p>
  }

  if (data.length === 0) {
    return <p className="text-muted-foreground">No conversions are available yet.</p>
  }

  return (
    <ul className="divide-border divide-y">
      {Object.entries(targetsBySource).map(([source, targets = []]) => {
        const sourceLabel = isFileFormat(source) ? labelOfFileFormat(source) : source
        return (
          <li key={source} className="grid grid-cols-[3.5rem_1rem_1fr] items-center gap-x-3 py-3">
            <span className="font-mono text-sm">{sourceLabel}</span>
            <ArrowRight aria-label="converts to" className="text-brand size-4" />
            <span className="flex flex-wrap gap-1.5">
              {targets.map((target) => {
                const label = isFileFormat(target) ? labelOfFileFormat(target) : target
                return (
                  <Badge key={target} variant="outline" className="font-mono">
                    {label}
                  </Badge>
                )
              })}
            </span>
          </li>
        )
      })}
    </ul>
  )
}
